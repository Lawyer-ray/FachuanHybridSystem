"""OpenAI-compatible LLM backend."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import AsyncIterator, Iterator
from typing import TYPE_CHECKING, Any, NoReturn, cast
from urllib.parse import urlsplit

import httpx2 as httpx
import openai

from apps.core.http.model_egress import model_origin_allowed
from apps.core.llm import gateway_profile
from apps.core.llm.config import LLMConfig
from apps.core.llm.exceptions import (
    LLMAPIError,
    LLMAuthenticationError,
    LLMBackendUnavailableError,
    LLMError,
    LLMNetworkError,
    LLMTimeoutError,
)
from apps.core.llm.key_pool import KeyPool as _KeyPool
from apps.core.llm.key_pool import (
    SlotLease,
    cooldown_hint,
    is_key_fault,
    is_rate_limited,
    rate_limit_wait_seconds,
    shared_pool,
)
from apps.core.llm.provider_endpoint import KEYLESS_API_KEY, api_key_is_placeholder, is_local_or_private_url

from .base import BackendConfig, ILLMBackend, LLMResponse, LLMStreamChunk, LLMUsage, OpenAIProviderConfig

logger = logging.getLogger("apps.core.llm.backends.openai_compatible")

_LOG_CONTENT_PREVIEW_LIMIT = 80


def _content_preview(content: str, limit: int = _LOG_CONTENT_PREVIEW_LIMIT) -> str:
    """响应内容日志预览：截断，避免把全量（可能含敏感法律文书）内容写进日志。"""
    if len(content) <= limit:
        return content
    return f"{content[:limit]}…(共{len(content)}字)"


def _usage_tokens(response: Any) -> int:
    """从响应里取 total_tokens（供 tpm 统计）；取不到返回 0，绝不因此报错。

    S45-01（2026-11-23 二轮审计）：调用点传进来的是本仓的 **`LLMResponse`**
    （`apps/core/llm/backends/base.py:37` 有 `total_tokens` 字段），它**没有** `.usage`；
    原实现只读 `.usage` → 恒返回 0 → `KeyPool.release(tokens=0)` → 滑窗永不记 token，
    tpm 限流实际上一直是瞎的。这里两条路径都认：先读 `LLMResponse.total_tokens`，
    再退到 SDK 风格的 `usage.total_tokens`。
    """
    direct = getattr(response, "total_tokens", None)
    try:
        direct_value = int(direct or 0)
    except (TypeError, ValueError):
        direct_value = 0
    if direct_value > 0:
        return direct_value

    usage = getattr(response, "usage", None)
    if usage is None:
        return 0
    total = getattr(usage, "total_tokens", None)
    if total is None and isinstance(usage, dict):
        total = usage.get("total_tokens")
    try:
        return max(0, int(total or 0))
    except (TypeError, ValueError):
        return 0


def _pick_provider(providers: list[OpenAIProviderConfig], model: str) -> OpenAIProviderConfig | None:
    """按模型名匹配平台；显式模型无任何平台声明时 fail-closed 返回 ``None``。

    只有未指定模型（空串/None）才取优先级最高的启用平台作为默认平台选择；
    显式传入的模型必须出现在某个启用平台的 ``all_models`` 中，否则不再静默
    回退到最高优先级平台（可能把案件内容发往另一家/外部网关）。
    """
    enabled = [p for p in providers if p.enabled]
    if not enabled:
        return None
    used = (model or "").strip()
    if not used:
        return min(enabled, key=lambda p: (p.priority, p.name))
    for p in enabled:
        if used in p.all_models:
            return p
    logger.warning(
        "模型未被任何平台声明支持，拒绝路由（fail-closed）",
        extra={"model": used},
    )
    return None


def _pick_embedding_provider(providers: list[OpenAIProviderConfig], model: str) -> OpenAIProviderConfig | None:
    """按向量模型名匹配平台；未指定时优先选择配置了 ``embedding_model`` 的启用平台。"""
    enabled = [p for p in providers if p.enabled]
    if not enabled:
        return None
    used = (model or "").strip()
    if used:
        for p in enabled:
            if used in p.all_models or (p.embedding_model or "").strip() == used:
                return p
        logger.warning(
            "向量模型未被任何平台声明支持，拒绝路由（fail-closed）",
            extra={"model": used},
        )
        return None
    with_embedding = [p for p in enabled if (p.embedding_model or "").strip()]
    if with_embedding:
        return min(with_embedding, key=lambda p: (p.priority, p.name))
    return min(enabled, key=lambda p: (p.priority, p.name))


def _raise_model_not_declared(model: str) -> NoReturn:
    """显式模型没有任何启用平台声明：fail-closed，不静默换平台。"""
    logger.warning(
        "模型未被任何 AI 平台声明，拒绝路由（fail-closed）",
        extra={"model": model},
    )
    raise LLMBackendUnavailableError(
        message=f"模型 {model} 未被任何启用的 AI 平台声明，已拒绝路由",
        errors={"detail": "model not declared by any enabled LLMProvider", "model": model},
    )


def _validate_model_base_url(base_url: str) -> None:
    """拒绝向非本机/内网主机使用明文 HTTP 发送模型请求（防密钥与案件内容明文外发）。"""
    url = (base_url or "").strip()
    if not url:
        return
    parts = urlsplit(url)
    if parts.scheme == "http" and not is_local_or_private_url(url):
        logger.warning(
            "拒绝向公网 AI 平台使用明文 HTTP 发送请求",
            extra={"base_url": url},
        )
        raise LLMAPIError(
            message="禁止向非本机/内网 AI 平台使用明文 HTTP，请改用 https://",
            code="LLM_INSECURE_BASE_URL",
            status_code=400,
            errors={"detail": "plain http to public model endpoint rejected"},
        )


def _plan_fallbacks(
    providers: list[OpenAIProviderConfig],
    primary_model: str,
    candidates: list[str],
) -> list[tuple[str, OpenAIProviderConfig | None]]:
    """为降级候选解析实际目标平台（同平台回退优先，绝不静默跨到未声明平台）。

    - 候选出现在某启用平台的 ``all_models`` → 走该平台（显式声明目标平台才允许跨平台）；
    - 候选没有任何平台声明、但列在主平台的 ``fallback_models`` → 固定走主平台（同平台回退）；
    - 其余候选跳过。
    """
    if not candidates:
        return []
    primary = _pick_provider(providers, primary_model)
    primary_fallbacks: set[str] = set()
    if primary is not None:
        primary_fallbacks = {
            name
            for name in gateway_profile.fallback_chain(primary_model, primary.fallback_models)
            if name != primary_model
        }
    plan: list[tuple[str, OpenAIProviderConfig | None]] = []
    for candidate in candidates:
        target = _pick_provider(providers, candidate)
        if primary is not None and candidate in primary.all_models:
            # 同平台内回退优先：主平台自己声明了该模型，不跨平台
            plan.append((candidate, primary))
            continue
        if target is not None and candidate in target.all_models:
            # 跨平台仅在目标平台显式声明该模型时允许
            plan.append((candidate, target))
            continue
        if primary is not None and candidate in primary_fallbacks:
            # 未在任何平台声明但列在主平台 fallback_models：只留在主平台
            plan.append((candidate, primary))
            continue
        logger.warning("降级候选模型未被任何平台声明，跳过", extra={"model": candidate})
    return plan


async def _arelease_slot(pool: _KeyPool, lease: SlotLease, **kwargs: Any) -> None:
    """异步路径归还租约：池子有协程版 ``arelease_slot`` 就 ``await``，否则退回同步 ``release_slot``。

    生产实现 :class:`~apps.core.llm.key_pool.KeyPool` 两者都有，走协程版——同步版会在事件循环里
    做一次 Redis ``ZREM`` 往返，把同时段在飞的其他请求（含各条 SSE）一起卡住。退回同步的分支
    只为**单测替身**保留（假池常常只实现同步 ``release_slot``）；这里不用 ``except AttributeError``
    兜底：那会把协程版内部的真实属性错误一并吞掉。
    """
    async_release = getattr(pool, "arelease_slot", None)
    if inspect.iscoroutinefunction(async_release):
        await async_release(lease, **kwargs)
        return
    pool.release_slot(lease, **kwargs)


class OpenAICompatibleBackend:
    """Generic backend for OpenAI-compatible providers (Moonshot/Kimi/DeepSeek etc.).

    支持多平台（LLMProvider）路由：按模型名匹配平台，匹配失败时使用优先级最高的平台；
    同一平台多 Key 轮询 + 每 Key 并发上限 + 失败切换。
    """

    BACKEND_NAME = "openai_compatible"

    def __init__(self, config: BackendConfig | None = None) -> None:
        self._config = config
        self._api_key: str | None = None
        self._base_url: str | None = None
        self._default_model: str | None = None
        self._timeout: int | None = None
        # 客户端缓存：sync 按 (api_key, base_url, timeout) 复用；
        # async 按 (事件循环, api_key, base_url, timeout) 复用
        self._sync_clients: dict[tuple[str, str, float], openai.OpenAI] = {}
        self._async_clients: dict[tuple[int, str, str, float], openai.AsyncOpenAI] = {}

    # ── 配置属性 ─────────────────────────────────────────────────────────────

    @property
    def api_key(self) -> str:
        if self._api_key is None:
            if self._config and self._config.api_key:
                self._api_key = self._config.api_key
            else:
                self._api_key = LLMConfig.get_openai_compatible_api_key()
        return self._api_key

    @property
    def base_url(self) -> str:
        if self._base_url is None:
            if self._config and self._config.base_url:
                self._base_url = self._config.base_url
            else:
                self._base_url = LLMConfig.get_openai_compatible_base_url()
        return self._base_url

    @property
    def default_model(self) -> str:
        if self._default_model is None:
            if self._config and self._config.default_model:
                self._default_model = self._config.default_model
            else:
                self._default_model = LLMConfig.get_openai_compatible_model()
        return self._default_model

    @property
    def timeout(self) -> int:
        if self._timeout is None:
            if self._config and self._config.timeout:
                self._timeout = self._config.timeout
            else:
                self._timeout = LLMConfig.get_openai_compatible_timeout()
        return self._timeout

    # ── 平台路由 ─────────────────────────────────────────────────────────────

    def _providers_from_config(self) -> list[OpenAIProviderConfig]:
        if self._config and self._config.providers:
            return list(self._config.providers)
        return []

    def _all_providers(self) -> list[OpenAIProviderConfig]:
        providers = self._providers_from_config()
        if not providers:
            from apps.core.services.llm_provider_service import LLMProviderService

            providers = LLMProviderService.get_providers()
        return providers

    async def _aall_providers(self) -> list[OpenAIProviderConfig]:
        providers = self._providers_from_config()
        if not providers:
            from apps.core.services.llm_provider_service import LLMProviderService

            providers = await LLMProviderService.aget_providers()
        return providers

    def _resolve_provider(self, model: str | None) -> OpenAIProviderConfig | None:
        used = (model or "").strip()
        providers = self._all_providers()
        provider = _pick_provider(providers, used)
        if provider is None and used and any(p.enabled for p in providers):
            _raise_model_not_declared(used)
        return provider

    async def _aresolve_provider(self, model: str | None) -> OpenAIProviderConfig | None:
        used = (model or "").strip()
        providers = await self._aall_providers()
        provider = _pick_provider(providers, used)
        if provider is None and used and any(p.enabled for p in providers):
            _raise_model_not_declared(used)
        return provider

    def _resolve_embedding_provider(self, model: str) -> OpenAIProviderConfig | None:
        providers = self._providers_from_config()
        if not providers:
            from apps.core.services.llm_provider_service import LLMProviderService

            providers = LLMProviderService.get_providers()
        return _pick_embedding_provider(providers, model)

    async def _aresolve_embedding_provider(self, model: str) -> OpenAIProviderConfig | None:
        providers = self._providers_from_config()
        if not providers:
            from apps.core.services.llm_provider_service import LLMProviderService

            providers = await LLMProviderService.aget_providers()
        return _pick_embedding_provider(providers, model)

    def _endpoint_for(self, provider: OpenAIProviderConfig | None) -> tuple[str, str]:
        """返回 (base_url, api_key)；平台未配置 Key（本地 vLLM 等）时返回空 Key。"""
        if provider is not None:
            return provider.base_url, ""
        return self.base_url, self.api_key

    async def _aendpoint_for(self, provider: OpenAIProviderConfig | None) -> tuple[str, str]:
        """:meth:`_endpoint_for` 的异步孪生：无平台配置时走异步配置读取，避免事件循环里同步 ORM。"""
        if provider is not None:
            return provider.base_url, ""
        if self._config and self._config.base_url:
            base_url = self._config.base_url
        else:
            base_url = await LLMConfig.get_openai_compatible_base_url_async()
        if self._config and self._config.api_key:
            api_key = self._config.api_key
        else:
            api_key = await LLMConfig.get_openai_compatible_api_key_async()
        return base_url, api_key

    def _key_pool(self, provider: OpenAIProviderConfig) -> _KeyPool:
        """取该平台的 Key 池。

        池是**进程级**的（按配置内容寻址），与 Agent 路径共用同一个实例，
        否则两条路径各自记账，「每 Key 并发上限」会被放大成两倍。
        """
        return shared_pool(
            provider.name,
            provider.api_keys,
            provider.concurrency_per_key,
            provider.key_model_scopes,
            rpm_limit=provider.rpm_limit,
            tpm_limit=provider.tpm_limit,
        )

    @staticmethod
    def _raise_no_key_for_model(provider: OpenAIProviderConfig, model: str) -> NoReturn:
        """平台内没有任何 Key 被授权访问该模型：快速失败，避免逐个撞 403。"""
        logger.warning(
            "OpenAI-compatible 平台内无 Key 被授权访问该模型",
            extra={"provider": provider.name, "model": model},
        )
        raise LLMAPIError(
            message=f"平台「{provider.name}」没有任何 API Key 被授权访问模型 {model}",
            errors={"detail": "no api key authorized for model", "provider": provider.name, "model": model},
        )

    def _single_key_rate_limit_wait(
        self,
        pool: _KeyPool,
        model: str,
        last_error: Exception | None,
        last_idx: int | None,
    ) -> float | None:
        """单 Key 平台遇 429：该等多久再试一次；``None`` = 不等（交给 :meth:`_raise_keys_exhausted`）。

        业务口径：限流只重试、多 Key 时换 Key 轮询，不换模型。只有一把 Key 时没得换，
        就按网关的 ``retry-after`` 等**一次**再试（上限见
        :data:`apps.core.llm.key_pool.RATE_LIMIT_WAIT_MAX_SECONDS`）。这把 Key 已被池判进
        冷却时不等——再试也拿不到它（``acquire`` 会跳过冷却中的 Key）。
        """
        if last_idx is None or pool.candidate_count(model) != 1:
            return None
        if pool.is_cooling(last_idx, model):
            return None
        return rate_limit_wait_seconds(last_error)

    def _raise_keys_exhausted(
        self,
        provider: OpenAIProviderConfig,
        pool: _KeyPool,
        model: str,
        last_error: Exception | None,
        timeout: float,
        base_url: str,
    ) -> NoReturn:
        """本模型上的 Key 都试过 / 都在冷却：限流时报可读的 429，其余照旧。

        限流（最后一次失败是 429，或一次都没发出去、而候选 Key 全因 429 冷却）报
        ``status_code=429`` 的 :class:`LLMAPIError`——``gateway_profile.is_retryable``
        对它返回 ``False``，降级链不会因此换模型（业务口径：限流只换 Key 不换模型）。
        旧实现在「全部冷却、一次没发」时抛**无状态码**的错误，被当成可重试，
        悄悄换成了另一个模型。
        """
        if is_rate_limited(last_error) or (last_error is None and pool.rate_limited(model)):
            logger.warning(
                "OpenAI-compatible 平台 Key 均被限流",
                extra={"provider": provider.name, "model": model, "key_count": len(pool.keys)},
            )
            raise LLMAPIError(
                message=f"平台「{provider.name}」的 API Key 均被限流（429），请稍后重试",
                code="LLM_RATE_LIMITED",
                status_code=429,
                errors={"detail": "all api keys rate limited", "provider": provider.name, "model": model},
            ) from last_error
        self._raise_no_key_available(last_error, timeout, base_url)

    def _raise_no_key_available(self, last_error: Exception | None, timeout: float, base_url: str) -> NoReturn:
        if last_error is None:
            raise LLMAPIError(
                message="LLM 调用失败：该平台全部 API Key 均不可用",
                errors={"detail": "no available key"},
            )
        if isinstance(last_error, LLMError):
            raise last_error
        self._raise_mapped_error(last_error, timeout, base_url)

    # ── 工具方法 ─────────────────────────────────────────────────────────────

    def _normalize_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized: list[dict[str, str]] = []
        for msg in messages:
            role = msg.get("role", "user")
            if role not in {"system", "user", "assistant"}:
                role = "user"
            normalized.append({"role": role, "content": msg.get("content", "")})
        return normalized

    def _extract_usage(self, usage: Any) -> LLMUsage:
        if usage is None:
            return LLMUsage()
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(getattr(usage, "total_tokens", prompt_tokens + completion_tokens) or 0)
        return LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    def _extract_content(self, response: Any) -> str:
        choices = getattr(response, "choices", None) or []
        if not choices:
            return ""
        message = getattr(choices[0], "message", None)
        if message is None:
            return ""
        content = getattr(message, "content", "") or ""
        # 部分推理模型（如 MiMo、DeepSeek R1）将输出放在 reasoning_content 字段
        if not content:
            reasoning = getattr(message, "reasoning_content", "") or ""
            if reasoning:
                return str(reasoning)
        if isinstance(content, str):
            return content
        return str(content)

    def _resolve_embedding_model(self, model: str | None = None) -> str:
        """解析向量模型；未配置返回空字符串（表示不启用向量能力）。"""
        if model and model.strip():
            return model.strip()
        if self._config and self._config.embedding_model and self._config.embedding_model.strip():
            return self._config.embedding_model.strip()
        return LLMConfig.get_openai_compatible_embedding_model().strip()

    async def _aresolve_embedding_model(self, model: str | None = None) -> str:
        """:meth:`_resolve_embedding_model` 的异步孪生（事件循环内不触发同步 ORM 配置读取）。"""
        if model and model.strip():
            return model.strip()
        if self._config and self._config.embedding_model and self._config.embedding_model.strip():
            return self._config.embedding_model.strip()
        return (await LLMConfig.get_openai_compatible_embedding_model_async()).strip()

    @staticmethod
    def _raise_embedding_not_configured() -> NoReturn:
        raise LLMAPIError(
            message="未配置向量模型，无法进行向量化",
            errors={"detail": "embedding model not configured"},
        )

    def _build_payload(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int | None,
        *,
        stream: bool = False,
        provider: OpenAIProviderConfig | None = None,
        enable_thinking: bool | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._normalize_messages(messages),
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        extra = self._build_extra_body(model, provider, enable_thinking=enable_thinking)
        if extra:
            payload["extra_body"] = extra
        return payload

    def _build_response(self, response: Any, used_model: str, start_time: float) -> LLMResponse:
        duration_ms = (time.time() - start_time) * 1000
        usage = self._extract_usage(getattr(response, "usage", None))
        content = self._extract_content(response)
        # 响应内容可能包含敏感法律文书，只记截断预览且降为 debug
        logger.debug(
            "OpenAICompatible.chat 响应: model=%s, content=%s, choices=%s, usage=%s",
            used_model,
            _content_preview(content),
            len(getattr(response, "choices", None) or []),
            usage,
        )
        return LLMResponse(
            content=content,
            model=used_model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            duration_ms=duration_ms,
            backend=self.BACKEND_NAME,
        )

    # ── 客户端构建（缓存复用，避免每次调用重建连接池） ───────────────────────

    @staticmethod
    def _ssl_verify() -> bool:
        # SSL 验证可通过环境变量 LLM_SSL_VERIFY=false 关闭（仅用于特殊 CDN/代理环境）
        #
        # 安全审计（2026Q4 M-3）：LLM 请求头携带 Authorization: Bearer <API Key>，
        # 关闭校验等于允许 MITM 截获 Key 与案件 prompt。原实现在任何环境都尊重
        # 该开关；现改为非 DEBUG 环境忽略它（与 PERM_OPEN_ACCESS 生产禁止同款
        # fail-closed 口径），DEBUG 下仍可关闭以便本地抓包排障。
        import os

        from django.conf import settings

        if os.environ.get("LLM_SSL_VERIFY", "true").lower() in ("false", "0", "no"):
            if not getattr(settings, "DEBUG", False):
                logger.warning(
                    "llm_ssl_verify_disabled_ignored_in_production",
                    extra={"hint": "非 DEBUG 环境忽略 LLM_SSL_VERIFY=false，TLS 校验保持开启"},
                )
                return True
            return False
        return True

    @staticmethod
    def _keyless_request_kwargs(api_key: str) -> dict[str, Any]:
        """免鉴权平台（空 Key / 占位 Key）的请求参数：显式省略 Authorization 头。

        为什么不能只把空密钥传给 SDK：``openai`` SDK 在无密钥时会抛
        ``Missing credentials``（构造期）与 ``Could not resolve authentication method``
        （请求期）。构造期给一个非空占位值绕过校验，请求期再用 ``omit`` 把
        ``Authorization`` 头整个移除——本机/内网的 Ollama、llama.cpp、vLLM
        不需要鉴权，也不该收到伪造的 Bearer。
        """
        if api_key_is_placeholder(api_key):
            return {"extra_headers": {"Authorization": openai.omit}}
        return {}

    def _build_sync_client(self, api_key: str, base_url: str, timeout_seconds: float) -> openai.OpenAI:
        timeout_val = float(timeout_seconds)
        _validate_model_base_url(base_url)
        if not model_origin_allowed(base_url):
            raise LLMAPIError(message="当前部署未批准此模型服务地址")
        cache_key = (api_key, base_url, timeout_val)
        cached = self._sync_clients.get(cache_key)
        if cached is not None:
            return cached
        transport = httpx.HTTPTransport(verify=self._ssl_verify())
        # 显式连接池：与 Broker 入口 512/256 对齐，避免直连路径在第 101 条连接起排队
        # （httpx 默认 max_connections=100 / keepalive=20）
        http_client = httpx.Client(
            transport=transport,
            timeout=timeout_val,
            limits=httpx.Limits(max_connections=512, max_keepalive_connections=256),
        )
        # 免鉴权平台：SDK 构造期必须看到非空 Key（否则抛 Missing credentials），
        # 请求期用 ``openai.omit`` 把 Authorization 头整个去掉（见 _keyless_request_kwargs）。
        # 不能写进 default_headers：SDK 的 _validate_headers 只认每次请求的
        # custom_headers 里的 omit，构造期 default_headers 被合并后仍看不到 omit。
        effective_key = KEYLESS_API_KEY if api_key_is_placeholder(api_key) else api_key
        client = openai.OpenAI(
            api_key=effective_key,
            base_url=base_url,
            timeout=timeout_val,
            http_client=http_client,
            # max_retries=0：把重试权收回到本层。
            # SDK 默认 2 次且遵守 retry-after——网关实测 429 带 retry-after: 60，
            # 于是一次 create() 会在**同一把已限流的 Key 上**睡 60/180 秒
            # （key_scheduler 记录的 60.96/130.20/241.02 秒全是 60 的整数倍）。
            # 那段时间里 KeyPool 的冷却与换 Key 根本没机会执行。
            max_retries=0,
        )
        # 只保留同 base_url 的客户端（同一平台多 Key 轮询共享连接池，切换平台才重建）
        stale_clients = [v for k, v in self._sync_clients.items() if k[1] != base_url]
        self._sync_clients = {k: v for k, v in self._sync_clients.items() if k[1] == base_url}
        for stale in stale_clients:
            try:
                stale.close()
            except (OSError, RuntimeError, ValueError):
                logger.debug("关闭被替换的同步 LLM 客户端失败", exc_info=True)
        self._sync_clients[cache_key] = client
        return client

    async def _build_async_client(self, api_key: str, base_url: str, timeout_seconds: float) -> openai.AsyncOpenAI:
        timeout_val = float(timeout_seconds)
        loop_id = id(asyncio.get_running_loop())
        _validate_model_base_url(base_url)
        if not model_origin_allowed(base_url):
            raise LLMAPIError(message="当前部署未批准此模型服务地址")
        cache_key = (loop_id, api_key, base_url, timeout_val)
        cached = self._async_clients.get(cache_key)
        if cached is not None:
            return cached
        transport = httpx.AsyncHTTPTransport(verify=self._ssl_verify())
        http_async_client = httpx.AsyncClient(
            transport=transport,
            timeout=timeout_val,
            limits=httpx.Limits(max_connections=512, max_keepalive_connections=256),
        )
        effective_key = KEYLESS_API_KEY if api_key_is_placeholder(api_key) else api_key
        client = openai.AsyncOpenAI(
            api_key=effective_key,
            base_url=base_url,
            timeout=timeout_val,
            http_client=http_async_client,
            # 同上：重试由 KeyPool 的「换下一把 Key」承担，SDK 内建重试只会
            # 在同一把 Key 上干等 retry-after。
            max_retries=0,
        )
        # 只保留当前事件循环、且同 base_url 的客户端；旧循环已结束，其连接随循环销毁
        stale_clients = [v for k, v in self._async_clients.items() if not (k[0] == loop_id and k[2] == base_url)]
        self._async_clients = {k: v for k, v in self._async_clients.items() if k[0] == loop_id and k[2] == base_url}
        for stale in stale_clients:
            try:
                close_result = stale.close()
                if inspect.isawaitable(close_result):
                    await close_result
            except (OSError, RuntimeError, ValueError):
                logger.debug("关闭被替换的异步 LLM 客户端失败", exc_info=True)
        self._async_clients[cache_key] = client
        return client

    def close_clients(self) -> None:
        """关闭缓存的同步客户端（进程退出或测试清理时调用）。"""
        for client in self._sync_clients.values():
            try:
                client.close()
            except Exception:
                logger.debug("关闭同步 LLM 客户端失败", exc_info=True)
        self._sync_clients.clear()

    async def aclose_clients(self) -> None:
        """关闭缓存中的全部异步客户端（旧事件循环的客户端不保证可关闭，尽力而为）。"""
        for client in self._async_clients.values():
            try:
                await client.close()
            except Exception:
                logger.debug("关闭异步 LLM 客户端失败", exc_info=True)
        self._async_clients.clear()

    # ── 错误映射 ─────────────────────────────────────────────────────────────

    def _raise_mapped_error(self, error: Exception, timeout_seconds: float, base_url: str) -> NoReturn:
        provider_name = "OpenAI-compatible"
        if isinstance(error, LLMError):
            # 已经映射过（``_chat_sync_once`` 等内层已调过本方法）：原样抛。再映射一次会掉进
            # 最后那条兜底，丢掉 ``status_code``——400 变成「无状态码」，被 ``is_retryable``
            # 当成可重试，降级链就会拿同一个坏请求去打每个备选模型。
            raise error
        if isinstance(error, openai.AuthenticationError):
            logger.warning("%s 认证失败", provider_name, extra={"error": str(error)})
            raise LLMAuthenticationError(
                message=f"{provider_name} API Key 无效或缺失",
                errors={"detail": str(error)},
            ) from error
        if isinstance(error, (openai.APITimeoutError, httpx.TimeoutException)):
            logger.warning("%s 请求超时", provider_name, extra={"timeout": timeout_seconds, "error": str(error)})
            raise LLMTimeoutError(
                message="LLM 请求超时",
                timeout_seconds=timeout_seconds,
                errors={"detail": str(error)},
            ) from error
        if isinstance(error, (openai.APIConnectionError, httpx.ConnectError)):
            logger.warning(
                "%s 网络连接失败: base_url=%s, %.200s",
                provider_name,
                base_url,
                error,
                extra={"base_url": base_url, "error": str(error)},
            )
            raise LLMNetworkError(message="LLM 网络连接失败", errors={"detail": str(error)}) from error
        if isinstance(error, (openai.APIError, openai.APIStatusError)):
            status_code = getattr(error, "status_code", None)
            logger.warning(
                "%s API 错误: status=%s, %.200s",
                provider_name,
                status_code,
                error,
                extra={"status_code": status_code, "error": str(error)},
            )
            raise LLMAPIError(
                message=f"LLM API 调用错误: {error!s}",
                status_code=status_code,
                errors={"detail": str(error)},
            ) from error
        logger.warning("%s 调用异常", provider_name, extra={"error": str(error), "error_type": type(error).__name__})
        raise LLMAPIError(message=f"LLM API 调用错误: {error!s}", errors={"detail": str(error)}) from error

    # ── thinking 模式控制 ────────────────────────────────────────────────────

    def _build_extra_body(
        self,
        model: str | None = None,
        provider: OpenAIProviderConfig | None = None,
        *,
        enable_thinking: bool | None = None,
    ) -> dict[str, Any] | None:
        """推理模型的思考模式字段（口径唯一来源：:mod:`apps.core.llm.gateway_profile`）。

        实测三态（内部 LiteLLM 网关 / ``kimi-2.6``）决定了「关闭也必须显式下发」：

        - ``thinking=false`` → 直接作答，``completion_tokens_details.reasoning_tokens=0``
        - **不下发开关** → 同上，依旧不思考（← 关键：省略开关并不等于开启）
        - ``thinking=true``  → ``reasoning_content`` 有内容，``reasoning_tokens>0``

        且 ``thinking`` 只管「要不要想」，「想多深」靠配套的 ``reasoning_effort``：
        只发前者等于永远停在默认深度。

        历史教训：本方法曾自持一份**窄匹配**能力表（``{"kimi26", ...}``），于是
        ``kimi-k2`` 在服务通道一个字段都不发、在 Agent 通道却是 ``thinking=true`` +
        ``reasoning_effort=max``——同一模型两个入口思考与否相反且没有任何报错。现在
        模型能力表与档位映射都只在 :mod:`apps.core.llm.gateway_profile`，本文件不再持有。

        非推理模型返回 ``None``：不下发任何开关，避免污染请求体（部分后端会把未知
        ``chat_template_kwargs`` 当 400 处理）。
        """
        adaptive_thinking = bool(provider is not None and provider.enable_thinking)
        # 单次调用可以**只关不开**：`enable_thinking=False` 用于「结构化抽取」这类
        # 不需要思考的任务。真机症状：kimi-2.6 开着思考审合同，3 分钟全花在
        # 输出「We need answer JSON only…」这类过程文字上，JSON 一个字符都没写出来——
        # 结构化输出型调用必须能关掉它，否则一份合同审查永远拿不到结论。
        # 反之（平台关、单次开）不允许：那等于绕过平台的总开关。
        if enable_thinking is False:
            adaptive_thinking = False
        directives = gateway_profile.resolve_thinking(
            model or (self._config.default_model if self._config else ""),
            enable_thinking=adaptive_thinking,
        )
        return gateway_profile.wire_fields(directives) or None

    # ── API 方法 ─────────────────────────────────────────────────────────────

    def _fallback_attempts_for(self, model: str | None) -> list[tuple[str, OpenAIProviderConfig | None]]:
        """该模型降级候选及其目标平台（只保留允许的候选）。

        规则（V2-new-7 fail-closed）：候选若被某启用平台在 ``all_models`` 里显式声明，
        允许路由到该平台；若没有任何平台声明但列在主平台的 ``fallback_models`` 里，
        只允许留在**主平台**（同平台回退），不静默跨平台。
        """
        used = (model or self.default_model or "").strip()
        provider = self._resolve_provider(used)
        if provider is None:
            return []
        chain = gateway_profile.fallback_chain(used, provider.fallback_models)
        candidates = [name for name in chain if name != used]
        return _plan_fallbacks(self._all_providers(), used, candidates)

    async def _afallback_attempts_for(self, model: str | None) -> list[tuple[str, OpenAIProviderConfig | None]]:
        used = (model or (self._config.default_model if self._config else "") or "").strip()
        if not used:
            used = (await LLMConfig.get_openai_compatible_model_async()).strip()
        provider = await self._aresolve_provider(used)
        if provider is None:
            return []
        chain = gateway_profile.fallback_chain(used, provider.fallback_models)
        candidates = [name for name in chain if name != used]
        return _plan_fallbacks(await self._aall_providers(), used, candidates)

    def _fallback_models_for(self, model: str | None) -> list[str]:
        """该模型降级时可换的候选（已按 fail-closed 规则过滤平台声明）。"""
        return [name for name, _provider in self._fallback_attempts_for(model)]

    async def _afallback_models_for(self, model: str | None) -> list[str]:
        """:meth:`_fallback_models_for` 的异步孪生：走 ``_aresolve_provider``，不在事件循环里同步读 ORM。"""
        return [name for name, _provider in await self._afallback_attempts_for(model)]

    def chat(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """同步对话；主模型失败时按 ``fallback_models`` 顺序换模型重试。

        降级**只发生在非流式路径**：流式一旦吐出 token 就无法回退（已流出的内容作废），
        宁可让调用方看到错误。
        """
        try:
            return self._chat_primary(messages, model, temperature, max_tokens, **kwargs)
        except gateway_profile.RETRYABLE_EXCEPTIONS as error:
            # 粗筛之后再问一次“换模型能改变结果吗”（判定只在 ``is_retryable`` 一处）：
            # LLMAPIError 把 4xx 与 5xx 装在同一个类型里，400/422 换模型必然同样失败；
            # 429 只换 Key 不换模型；所有后端都不可用时再降级等于把整链重打一遍。
            if not gateway_profile.is_retryable(error):
                raise
            attempts = self._fallback_attempts_for(model)
            if not attempts:
                raise
            last_error: Exception | None = None
            for candidate, target_provider in attempts:
                logger.warning(
                    "主模型失败，按 fallback_models 重试: %s → %s（原因 %s）",
                    model or self.default_model,
                    candidate,
                    type(error).__name__,
                )
                try:
                    return self._chat_primary(
                        messages,
                        candidate,
                        temperature,
                        max_tokens,
                        provider_override=target_provider,
                        **dict(kwargs),
                    )
                except gateway_profile.RETRYABLE_EXCEPTIONS as candidate_error:
                    # 备选模型也按同一判定：不可重试（400 / 429 / 鉴权）立即抛，不把整条链打完。
                    if not gateway_profile.is_retryable(candidate_error):
                        raise
                    # RETRYABLE_EXCEPTIONS 都是 Exception 子类，但 `except <tuple>` 把捕获变量
                    # 推成 BaseException；显式收窄，避免 last_error 的声明类型被穿透。
                    last_error = cast("Exception", candidate_error)
                    continue
            # 链走完仍无结果：抛**最后一个**候选的真实错误。原来的裸 `raise` 到这里已经没有
            # 活动异常，会变成 `RuntimeError: No active exception to re-raise`，把 5xx/超时的
            # 原始原因整条丢掉（CodeQL py/mixed-returns 也报在这一行）。
            if last_error is not None:
                raise last_error
            raise RuntimeError("fallback 链为空：未尝试任何候选模型")

    def _chat_primary(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        used_model = model or self.default_model
        provider_override = kwargs.pop("provider_override", None)
        provider = provider_override or self._resolve_provider(used_model)
        request_timeout = float(kwargs.pop("timeout_seconds", provider.timeout if provider else self.timeout))
        # 单次调用级的思考开关（None = 沿用平台配置）
        thinking_override = kwargs.pop("enable_thinking", None)
        payload = self._build_payload(
            used_model, messages, temperature, max_tokens, provider=provider, enable_thinking=thinking_override
        )

        base_url, api_key = self._endpoint_for(provider)
        if provider is None or not provider.api_keys:
            return self._chat_sync_once(api_key, base_url, request_timeout, payload, used_model)

        pool = self._key_pool(provider)
        if not pool.has_key_for(used_model):
            self._raise_no_key_for_model(provider, used_model)
        lease_ttl = max(120.0, request_timeout + 15.0)
        last_error: Exception | None = None
        waited = False
        while True:
            last_idx: int | None = None
            for _ in range(pool.attempt_budget(used_model)):
                lease = pool.acquire_slot(used_model, lease_ttl=lease_ttl)
                if lease is None:
                    break
                last_idx = lease.index
                try:
                    result = self._chat_sync_once(lease.key, provider.base_url, request_timeout, payload, used_model)
                    pool.release_slot(lease, success=True, model=used_model, tokens=_usage_tokens(result))
                    return result
                except Exception as error:
                    pool.release_slot(
                        lease,
                        success=False,
                        model=used_model,
                        error=error,
                        cooldown_seconds=cooldown_hint(error),
                    )
                    if not is_key_fault(error):
                        # 与 Key 无关的失败：换 Key 重放同一个坏请求只会把整池连坐冷却
                        self._raise_mapped_error(error, request_timeout, provider.base_url)
                    last_error = error
                    logger.warning(
                        "OpenAI-compatible Key 调用失败，切换下一个 Key: provider=%s, %s: %.200s",
                        provider.name,
                        type(error).__name__,
                        error,
                        extra={"provider": provider.name, "error_type": type(error).__name__},
                    )
            wait = None if waited else self._single_key_rate_limit_wait(pool, used_model, last_error, last_idx)
            if wait is None:
                break
            waited = True
            logger.warning(
                "OpenAI-compatible 单 Key 被限流，等待 %.1fs 后重试一次: provider=%s",
                wait,
                provider.name,
                extra={"provider": provider.name, "wait_seconds": wait},
            )
            time.sleep(wait)
        self._raise_keys_exhausted(provider, pool, used_model, last_error, request_timeout, provider.base_url)

    def _chat_sync_once(
        self,
        api_key: str,
        base_url: str,
        timeout: float,
        payload: dict[str, Any],
        used_model: str,
    ) -> LLMResponse:
        start_time = time.time()
        client = self._build_sync_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
        try:
            response = client.chat.completions.create(**payload, **self._keyless_request_kwargs(api_key))
        except Exception as error:
            self._raise_mapped_error(error, timeout, base_url)
        return self._build_response(response, used_model, start_time)

    async def _chat_async_once(
        self,
        api_key: str,
        base_url: str,
        timeout: float,
        payload: dict[str, Any],
        used_model: str,
    ) -> LLMResponse:
        start_time = time.time()
        client = await self._build_async_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
        try:
            response = await client.chat.completions.create(**payload, **self._keyless_request_kwargs(api_key))
        except Exception as error:
            self._raise_mapped_error(error, timeout, base_url)
        return self._build_response(response, used_model, start_time)

    async def achat(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """异步对话；降级语义与 :meth:`chat` 完全一致（非流式才降级，可重试判定同一套）。"""
        try:
            return await self._achat_primary(messages, model, temperature, max_tokens, **kwargs)
        except gateway_profile.RETRYABLE_EXCEPTIONS as error:
            if not gateway_profile.is_retryable(error):
                raise
            attempts = await self._afallback_attempts_for(model)
            if not attempts:
                raise
            last_error: Exception | None = None
            for candidate, target_provider in attempts:
                logger.warning(
                    "主模型失败，按 fallback_models 重试: %s → %s（原因 %s）",
                    model or (self._config.default_model if self._config else "") or "default",
                    candidate,
                    type(error).__name__,
                )
                try:
                    return await self._achat_primary(
                        messages,
                        candidate,
                        temperature,
                        max_tokens,
                        provider_override=target_provider,
                        **dict(kwargs),
                    )
                except gateway_profile.RETRYABLE_EXCEPTIONS as candidate_error:
                    if not gateway_profile.is_retryable(candidate_error):
                        raise
                    # RETRYABLE_EXCEPTIONS 都是 Exception 子类，但 `except <tuple>` 把捕获变量
                    # 推成 BaseException；显式收窄，避免 last_error 的声明类型被穿透。
                    last_error = cast("Exception", candidate_error)
                    continue
            # 同 `chat()`：链走完必须抛最后一个候选的真实错误，而不是裸 `raise`
            # （那会变成 `RuntimeError: No active exception to re-raise`）。
            if last_error is not None:
                raise last_error
            raise RuntimeError("fallback 链为空：未尝试任何候选模型")

    async def _achat_primary(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        used_model = model or (
            self._config.default_model if self._config else await LLMConfig.get_openai_compatible_model_async()
        )
        provider_override = kwargs.pop("provider_override", None)
        provider = provider_override or await self._aresolve_provider(used_model)
        if provider is not None:
            default_timeout = float(provider.timeout)
        elif self._config and self._config.timeout:
            default_timeout = float(self._config.timeout)
        else:
            default_timeout = await LLMConfig.get_openai_compatible_timeout_async()
        request_timeout = float(kwargs.pop("timeout_seconds", default_timeout))
        thinking_override = kwargs.pop("enable_thinking", None)
        payload = self._build_payload(
            used_model, messages, temperature, max_tokens, provider=provider, enable_thinking=thinking_override
        )

        base_url, api_key = await self._aendpoint_for(provider)
        if provider is None or not provider.api_keys:
            return await self._chat_async_once(api_key, base_url, request_timeout, payload, used_model)

        pool = self._key_pool(provider)
        if not pool.has_key_for(used_model):
            self._raise_no_key_for_model(provider, used_model)
        lease_ttl = max(120.0, request_timeout + 15.0)
        last_error: Exception | None = None
        waited = False
        while True:
            last_idx: int | None = None
            for _ in range(pool.attempt_budget(used_model)):
                lease = await pool.aacquire_slot(used_model, lease_ttl=lease_ttl)
                if lease is None:
                    break
                last_idx = lease.index
                try:
                    result = await self._chat_async_once(
                        lease.key, provider.base_url, request_timeout, payload, used_model
                    )
                    await _arelease_slot(pool, lease, success=True, model=used_model, tokens=_usage_tokens(result))
                    return result
                except Exception as error:
                    await _arelease_slot(
                        pool,
                        lease,
                        success=False,
                        model=used_model,
                        error=error,
                        cooldown_seconds=cooldown_hint(error),
                    )
                    if not is_key_fault(error):
                        # 与 Key 无关的失败：换 Key 重放同一个坏请求只会把整池连坐冷却
                        self._raise_mapped_error(error, request_timeout, provider.base_url)
                    last_error = error
                    logger.warning(
                        "OpenAI-compatible Key 调用失败，切换下一个 Key: provider=%s, %s: %.200s",
                        provider.name,
                        type(error).__name__,
                        error,
                        extra={"provider": provider.name, "error_type": type(error).__name__},
                    )
            wait = None if waited else self._single_key_rate_limit_wait(pool, used_model, last_error, last_idx)
            if wait is None:
                break
            waited = True
            logger.warning(
                "OpenAI-compatible 单 Key 被限流，等待 %.1fs 后重试一次: provider=%s",
                wait,
                provider.name,
                extra={"provider": provider.name, "wait_seconds": wait},
            )
            await asyncio.sleep(wait)
        self._raise_keys_exhausted(provider, pool, used_model, last_error, request_timeout, provider.base_url)

    def _create_sync_stream(self, api_key: str, base_url: str, timeout: float, payload: dict[str, Any]) -> Any:
        client = self._build_sync_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
        try:
            return client.chat.completions.create(**payload, **self._keyless_request_kwargs(api_key))
        except Exception as error:
            self._raise_mapped_error(error, timeout, base_url)

    async def _create_async_stream(self, api_key: str, base_url: str, timeout: float, payload: dict[str, Any]) -> Any:
        client = await self._build_async_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
        try:
            return await client.chat.completions.create(**payload, **self._keyless_request_kwargs(api_key))
        except Exception as error:
            self._raise_mapped_error(error, timeout, base_url)

    @staticmethod
    def _delta_text(delta: Any) -> str:
        """从流式 delta 取文本增量。

        优先 ``content``；为空时回退 ``reasoning_content``——开启思考模式的推理模型
        只把增量放在后者，不兼容读取会让流式调用表现为「空回复」。
        """
        if delta is None:
            return ""
        content = getattr(delta, "content", "") or ""
        if not content:
            content = getattr(delta, "reasoning_content", "") or ""
        return content if isinstance(content, str) else ""

    def _iter_stream(self, stream: Any, used_model: str) -> Iterator[LLMStreamChunk]:
        for chunk in stream:
            choices = getattr(chunk, "choices", None) or []
            if choices:
                delta = getattr(choices[0], "delta", None)
                content = self._delta_text(delta)
                if content:
                    yield LLMStreamChunk(content=content, model=used_model, backend=self.BACKEND_NAME)
            usage = getattr(chunk, "usage", None)
            if usage is not None:
                yield LLMStreamChunk(usage=self._extract_usage(usage), model=used_model, backend=self.BACKEND_NAME)

    async def _aiter_stream(self, stream: Any, used_model: str) -> AsyncIterator[LLMStreamChunk]:
        async for chunk in stream:
            choices = getattr(chunk, "choices", None) or []
            if choices:
                delta = getattr(choices[0], "delta", None)
                content = self._delta_text(delta)
                if content:
                    yield LLMStreamChunk(content=content, model=used_model, backend=self.BACKEND_NAME)
            usage = getattr(chunk, "usage", None)
            if usage is not None:
                yield LLMStreamChunk(usage=self._extract_usage(usage), model=used_model, backend=self.BACKEND_NAME)

    def stream(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> Iterator[LLMStreamChunk]:
        used_model = model or self.default_model
        provider = self._resolve_provider(used_model)
        request_timeout = float(kwargs.pop("timeout_seconds", provider.timeout if provider else self.timeout))
        thinking_override = kwargs.pop("enable_thinking", None)
        payload = self._build_payload(
            used_model,
            messages,
            temperature,
            max_tokens,
            stream=True,
            provider=provider,
            enable_thinking=thinking_override,
        )

        base_url, api_key = self._endpoint_for(provider)
        if provider is None or not provider.api_keys:
            stream_obj = self._create_sync_stream(api_key, base_url, request_timeout, payload)
            try:
                yield from self._iter_stream(stream_obj, used_model)
            except Exception as error:
                self._raise_mapped_error(error, request_timeout, base_url)
            return

        pool = self._key_pool(provider)
        if not pool.has_key_for(used_model):
            self._raise_no_key_for_model(provider, used_model)
        lease_ttl = max(120.0, request_timeout + 15.0)
        last_error: Exception | None = None
        for _ in range(pool.attempt_budget(used_model)):
            lease = pool.acquire_slot(used_model, lease_ttl=lease_ttl)
            if lease is None:
                break
            try:
                stream_obj = self._create_sync_stream(lease.key, provider.base_url, request_timeout, payload)
            except Exception as error:
                pool.release_slot(
                    lease,
                    success=False,
                    model=used_model,
                    error=error,
                    cooldown_seconds=cooldown_hint(error),
                )
                if not is_key_fault(error):
                    self._raise_mapped_error(error, request_timeout, provider.base_url)
                last_error = error
                continue
            ok = False
            stream_error: Exception | None = None
            try:
                yield from self._iter_stream(stream_obj, used_model)
                ok = True
            except (GeneratorExit, asyncio.CancelledError):
                # 客户端断开（SSE 中断/任务取消）不是 Key 故障，按成功释放，避免健康 Key 进入冷却
                ok = True
                raise
            except Exception as error:
                stream_error = error
                self._raise_mapped_error(error, request_timeout, provider.base_url)
            finally:
                pool.release_slot(
                    lease,
                    success=ok,
                    model=used_model,
                    error=None if ok else stream_error,
                    cooldown_seconds=None if ok else cooldown_hint(stream_error),
                )
            return
        self._raise_keys_exhausted(provider, pool, used_model, last_error, request_timeout, provider.base_url)

    async def astream(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[LLMStreamChunk]:
        used_model = model or (
            self._config.default_model if self._config else await LLMConfig.get_openai_compatible_model_async()
        )
        provider = await self._aresolve_provider(used_model)
        if provider is not None:
            default_timeout = float(provider.timeout)
        elif self._config and self._config.timeout:
            default_timeout = float(self._config.timeout)
        else:
            default_timeout = await LLMConfig.get_openai_compatible_timeout_async()
        request_timeout = float(kwargs.pop("timeout_seconds", default_timeout))
        thinking_override = kwargs.pop("enable_thinking", None)
        payload = self._build_payload(
            used_model,
            messages,
            temperature,
            max_tokens,
            stream=True,
            provider=provider,
            enable_thinking=thinking_override,
        )

        base_url, api_key = await self._aendpoint_for(provider)
        if provider is None or not provider.api_keys:
            stream_obj = await self._create_async_stream(api_key, base_url, request_timeout, payload)
            try:
                async for chunk in self._aiter_stream(stream_obj, used_model):
                    yield chunk
            except Exception as error:
                self._raise_mapped_error(error, request_timeout, base_url)
            return

        pool = self._key_pool(provider)
        if not pool.has_key_for(used_model):
            self._raise_no_key_for_model(provider, used_model)
        lease_ttl = max(120.0, request_timeout + 15.0)
        last_error: Exception | None = None
        for _ in range(pool.attempt_budget(used_model)):
            lease = await pool.aacquire_slot(used_model, lease_ttl=lease_ttl)
            if lease is None:
                break
            try:
                stream_obj = await self._create_async_stream(lease.key, provider.base_url, request_timeout, payload)
            except Exception as error:
                await _arelease_slot(
                    pool,
                    lease,
                    success=False,
                    model=used_model,
                    error=error,
                    cooldown_seconds=cooldown_hint(error),
                )
                if not is_key_fault(error):
                    self._raise_mapped_error(error, request_timeout, provider.base_url)
                last_error = error
                continue
            ok = False
            stream_error: Exception | None = None
            try:
                async for chunk in self._aiter_stream(stream_obj, used_model):
                    yield chunk
                ok = True
            except (GeneratorExit, asyncio.CancelledError):
                # 客户端断开（SSE 中断/任务取消）不是 Key 故障，按成功释放，避免健康 Key 进入冷却
                ok = True
                raise
            except Exception as error:
                stream_error = error
                self._raise_mapped_error(error, request_timeout, provider.base_url)
            finally:
                await _arelease_slot(
                    pool,
                    lease,
                    success=ok,
                    model=used_model,
                    error=None if ok else stream_error,
                    cooldown_seconds=None if ok else cooldown_hint(stream_error),
                )
            return
        self._raise_keys_exhausted(provider, pool, used_model, last_error, request_timeout, provider.base_url)

    # ── 接口方法 ─────────────────────────────────────────────────────────────

    def get_default_model(self) -> str:
        return self.default_model

    def get_default_embedding_model(self) -> str:
        return self._resolve_embedding_model()

    def embed_texts(
        self,
        texts: list[str],
        model: str | None = None,
        **kwargs: Any,
    ) -> list[list[float]]:
        if not texts:
            return []
        requested_model = self._resolve_embedding_model(model)
        provider = self._resolve_embedding_provider(requested_model)
        if provider is not None:
            base_url = provider.base_url
            used_model = requested_model or (provider.embedding_model or "").strip()
            default_timeout = float(provider.timeout)
        else:
            if requested_model and any(p.enabled for p in self._all_providers()):
                _raise_model_not_declared(requested_model)
            base_url = self.base_url
            used_model = requested_model
            default_timeout = float(self.timeout)
        if not used_model:
            self._raise_embedding_not_configured()
        request_timeout = float(kwargs.pop("timeout_seconds", default_timeout))

        def _embed_once(api_key: str) -> list[list[float]]:
            client = self._build_sync_client(api_key=api_key, base_url=base_url, timeout_seconds=request_timeout)
            try:
                response = client.embeddings.create(
                    model=used_model, input=texts, **self._keyless_request_kwargs(api_key)
                )
            except Exception as error:
                self._raise_mapped_error(error, request_timeout, base_url)
            vectors: list[list[float]] = []
            for item in getattr(response, "data", None) or []:
                vectors.append([float(v) for v in (getattr(item, "embedding", None) or [])])
            return vectors

        if provider is not None and provider.api_keys:
            pool = self._key_pool(provider)
            if not pool.has_key_for(used_model):
                self._raise_no_key_for_model(provider, used_model)
            lease_ttl = max(120.0, request_timeout + 15.0)
            last_error: Exception | None = None
            for _ in range(pool.attempt_budget(used_model)):
                lease = pool.acquire_slot(used_model, lease_ttl=lease_ttl)
                if lease is None:
                    break
                try:
                    result = _embed_once(lease.key)
                    pool.release_slot(lease, success=True, model=used_model)
                    return result
                except Exception as error:
                    pool.release_slot(
                        lease,
                        success=False,
                        model=used_model,
                        error=error,
                        cooldown_seconds=cooldown_hint(error),
                    )
                    if not is_key_fault(error):
                        # 与 Key 无关的失败（参数错 / 上下文超长 / 内容审核 / 解析失败）：
                        # 换 Key 重放同一个坏请求只会把整池连坐冷却（实测一次 400
                        # 能把 10 把 Key 全冻 30 秒），直接抛出原始错误。
                        self._raise_mapped_error(error, request_timeout, base_url)
                    last_error = error
            self._raise_keys_exhausted(provider, pool, used_model, last_error, request_timeout, base_url)
        return _embed_once("")

    async def aembed_texts(
        self,
        texts: list[str],
        model: str | None = None,
        **kwargs: Any,
    ) -> list[list[float]]:
        """异步向量化文本列表。"""
        if not texts:
            return []
        requested_model = await self._aresolve_embedding_model(model)
        provider = await self._aresolve_embedding_provider(requested_model)
        if provider is not None:
            base_url = provider.base_url
            used_model = requested_model or (provider.embedding_model or "").strip()
            default_timeout = float(provider.timeout)
        else:
            if requested_model and any(p.enabled for p in await self._aall_providers()):
                _raise_model_not_declared(requested_model)
            base_url, _ = await self._aendpoint_for(None)
            used_model = requested_model
            if self._config and self._config.timeout:
                default_timeout = float(self._config.timeout)
            else:
                default_timeout = await LLMConfig.get_openai_compatible_timeout_async()
        if not used_model:
            self._raise_embedding_not_configured()
        request_timeout = float(kwargs.pop("timeout_seconds", default_timeout))

        async def _aembed_once(api_key: str) -> list[list[float]]:
            client = await self._build_async_client(api_key=api_key, base_url=base_url, timeout_seconds=request_timeout)
            try:
                response = await client.embeddings.create(
                    model=used_model, input=texts, **self._keyless_request_kwargs(api_key)
                )
            except Exception as error:
                self._raise_mapped_error(error, request_timeout, base_url)
            vectors: list[list[float]] = []
            for item in getattr(response, "data", None) or []:
                vectors.append([float(v) for v in (getattr(item, "embedding", None) or [])])
            return vectors

        if provider is not None and provider.api_keys:
            pool = self._key_pool(provider)
            if not pool.has_key_for(used_model):
                self._raise_no_key_for_model(provider, used_model)
            lease_ttl = max(120.0, request_timeout + 15.0)
            last_error: Exception | None = None
            for _ in range(pool.attempt_budget(used_model)):
                lease = await pool.aacquire_slot(used_model, lease_ttl=lease_ttl)
                if lease is None:
                    break
                try:
                    result = await _aembed_once(lease.key)
                    await _arelease_slot(pool, lease, success=True, model=used_model)
                    return result
                except Exception as error:
                    await _arelease_slot(
                        pool,
                        lease,
                        success=False,
                        model=used_model,
                        error=error,
                        cooldown_seconds=cooldown_hint(error),
                    )
                    if not is_key_fault(error):
                        # 与 Key 无关的失败（参数错 / 上下文超长 / 内容审核 / 解析失败）：
                        # 换 Key 重放同一个坏请求只会把整池连坐冷却（实测一次 400
                        # 能把 10 把 Key 全冻 30 秒），直接抛出原始错误。
                        self._raise_mapped_error(error, request_timeout, base_url)
                    last_error = error
            self._raise_keys_exhausted(provider, pool, used_model, last_error, request_timeout, base_url)
        return await _aembed_once("")

    def is_available(self) -> bool:
        if self._config and not self._config.enabled:
            logger.debug("OpenAI-compatible 后端不可用:已在配置中禁用")
            return False
        providers = self._providers_from_config()
        if not providers:
            try:
                from apps.core.services.llm_provider_service import LLMProviderService

                providers = LLMProviderService.get_providers()
            except Exception:
                providers = []
        if any(p.enabled and p.base_url for p in providers):
            return True
        api_key = self.api_key
        if not api_key:
            logger.debug("OpenAI-compatible 后端不可用:API Key 未配置")
            return False
        model = self.default_model
        if not model:
            logger.debug("OpenAI-compatible 后端不可用:默认模型未配置")
            return False
        return True


if TYPE_CHECKING:
    _backend: ILLMBackend = OpenAICompatibleBackend()  # type: ignore[assignment]
