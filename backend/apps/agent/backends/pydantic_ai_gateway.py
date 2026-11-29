"""pydantic-ai 网关适配层：统一 ``LLMProvider`` + 轮次换 Key + ``fallback_models`` 降级 + 思考多轮兼容。

本模块是 ``pydantic-ai`` 后端对接 Admin ``LLMProvider`` 的唯一入口：
- 思考能力、档位与请求字段全部来自 :mod:`apps.core.llm.gateway_profile`（单一真相）；
- 候选链顺序：**主模型 + 轮次 Key → 同平台其他健康 Key（429/5xx 自愈） → ``fallback_models`` 备用模型**；
- 遇到 401/429/502/503 时向 :mod:`apps.core.llm.key_health` 记账，让全站其它进程立即避开故障 Key；
- 为推理模型配置 ``OpenAIModelProfile(openai_chat_thinking_field="reasoning_content",
  openai_chat_send_back_thinking_parts="field", openai_chat_thinking_requires_field_on_tool_calls=True)``，
  确保 Kimi / DeepSeek / vLLM 在开启思考 + 多轮 tool call 时正确回传思考链而不报 400。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError

from apps.core.infrastructure.cache import CACHE_ERRORS

from .base import BackendError, BackendErrorKind, RunContext
from .gateway_cache import GatewaySettings, get_gateway_settings, resolve_gateway_target

logger = logging.getLogger(__name__)

#: 单轮 LLM 请求默认超时（秒）。
DEFAULT_LLM_TIMEOUT_SECONDS = 300.0

#: 主模型同平台最多尝试几把备用健康 Key（防大池里无限循环）。
MAX_ALTERNATE_KEYS = 2

#: 最多追加几个 ``LLMProvider.fallback_models`` 备用模型。
MAX_FALLBACK_MODELS = 2


@dataclass(frozen=True)
class ModelCandidate:
    """网关候选点：一个 ``(protocol, model, api_key, thinking_wire)`` 组合。"""

    provider_name: str
    base_url: str
    api_key: str
    model: str
    thinking_wire: dict[str, Any]
    thinking_enabled: bool
    supports_thinking: bool
    protocol: str = "openai"


@dataclass(frozen=True)
class GatewayPlan:
    """本轮完整网关计划：主候选 + 备选降级链（同平台备用 Key + ``fallback_models``）。"""

    primary: ModelCandidate
    fallbacks: tuple[ModelCandidate, ...]
    provider_name: str
    timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS
    via_broker: bool = False


def is_anthropic_model(model: str) -> bool:
    """该模型名是否走 Anthropic Messages 原生协议（复用 ``claude_agent_backend`` 唯一标记）。"""
    from .claude_agent_backend import ANTHROPIC_MODEL_MARKER

    return ANTHROPIC_MODEL_MARKER in (model or "").lower()


def _protocol_for_model(model: str) -> str:
    return "anthropic" if is_anthropic_model(model) else "openai"


def thinking_extra(settings: Any, model: str) -> tuple[dict[str, Any], bool, bool]:
    """按唯一权威 ``gateway_profile`` 计算 ``(wire_fields, enabled, supported)``。"""
    from apps.core.llm.gateway_profile import resolve_thinking, wire_fields

    if settings is None:
        return {}, False, False
    directives = resolve_thinking(model, enable_thinking=bool(getattr(settings, "enable_thinking", False)))
    return wire_fields(directives), directives.enabled, directives.supported


def _cooling_keys(provider_name: str, api_keys: tuple[str, ...]) -> set[str]:
    if not provider_name or not api_keys:
        return set()
    try:
        from apps.core.llm.key_health import cooling_map

        return set(cooling_map(provider_name, list(api_keys)))
    except CACHE_ERRORS:
        return set()


#: 访问跨进程 ``key_health`` 时允许降级吞掉的异常集合（避免 mypy 不接受 ``*tuple`` 解包）。
_KEY_HEALTH_ERRORS: tuple[type[BaseException], ...] = (ImportError, AttributeError) + CACHE_ERRORS


def _cooling_seconds(status_code: int) -> float:
    """按 HTTP 状态码映射冷却时长（对齐 ``key_health.py`` 红线三：有界 TTL，永不永久拉黑）。"""
    if status_code == 401:
        return 600.0
    if status_code == 429:
        return 60.0
    return 30.0


def _record_failure(provider_name: str, api_key: str, status_code: int) -> None:
    """把 401/429/5xx 故障记进跨进程 ``key_health``，避免下一轮继续踩雷。"""
    if not provider_name or not api_key:
        return
    try:
        from apps.core.llm.key_health import mark_cooling

        mark_cooling(
            provider_name,
            api_key,
            seconds=_cooling_seconds(status_code),
            reason=f"pydantic-ai http {status_code}",
        )
    except _KEY_HEALTH_ERRORS:
        logger.debug("key_health 记账跳过 provider=%s status=%s", provider_name, status_code)


def non_thinking_candidate(candidate: ModelCandidate) -> ModelCandidate:
    """派生一个显式关闭思考模式的候选（供上下文压缩摘要使用，防 vLLM/Kimi 默认开启思考）。"""
    from apps.core.llm.gateway_profile import resolve_thinking, wire_fields

    directives = resolve_thinking(candidate.model, enable_thinking=False)
    return ModelCandidate(
        provider_name=candidate.provider_name,
        base_url=candidate.base_url,
        api_key=candidate.api_key,
        model=candidate.model,
        thinking_wire=wire_fields(directives),
        thinking_enabled=False,
        supports_thinking=directives.supported,
        protocol=candidate.protocol,
    )


def build_gateway_plan(settings: GatewaySettings, *, model_hint: str | None, api_key: str | None) -> GatewayPlan | None:
    """纯函数：根据 ``GatewaySettings`` 构建「主候选 + 备用 Key + ``fallback_models``」计划。

    当经由中央 Key Broker 代理（``resolved.via_broker=True``）时，不把上游明文
    ``settings.api_keys`` 塞进打向 Broker 的备选链（由 Broker 的 Redis 租约池负责换 Key），
    仅保留 ``fallback_models`` 降级链（沿用 Broker 地址与令牌）。
    """
    resolved = resolve_gateway_target(settings, model_hint, api_key=api_key)
    if resolved is None:
        return None

    wire, enabled, supported = thinking_extra(settings, resolved.model)
    primary = ModelCandidate(
        provider_name=settings.name,
        base_url=resolved.base_url,
        api_key=resolved.api_key,
        model=resolved.model,
        thinking_wire=wire,
        thinking_enabled=enabled,
        supports_thinking=supported,
        protocol=_protocol_for_model(resolved.model),
    )

    fallbacks: list[ModelCandidate] = []
    if resolved.via_broker:
        healthy_alts: list[str] = []
    else:
        cooling = _cooling_keys(settings.name, settings.api_keys)
        healthy_alts = [k for k in settings.api_keys if k != resolved.api_key and k not in cooling]
        # 1) 同模型换健康 Key（应对单 Key 429 / 瞬时限流）
        for alt_key in healthy_alts[:MAX_ALTERNATE_KEYS]:
            fallbacks.append(
                ModelCandidate(
                    provider_name=settings.name,
                    base_url=resolved.base_url,
                    api_key=alt_key,
                    model=resolved.model,
                    thinking_wire=wire,
                    thinking_enabled=enabled,
                    supports_thinking=supported,
                    protocol=primary.protocol,
                )
            )

    # 2) Admin 配置的降级模型链（``LLMProvider.fallback_models``）
    fb_key = resolved.api_key if resolved.via_broker else (healthy_alts[0] if healthy_alts else resolved.api_key)
    for fb_model in settings.fallback_models[:MAX_FALLBACK_MODELS]:
        if fb_model == resolved.model:
            continue
        fb_wire, fb_enabled, fb_supported = thinking_extra(settings, fb_model)
        fallbacks.append(
            ModelCandidate(
                provider_name=settings.name,
                base_url=resolved.base_url,
                api_key=fb_key,
                model=fb_model,
                thinking_wire=fb_wire,
                thinking_enabled=fb_enabled,
                supports_thinking=fb_supported,
                protocol=_protocol_for_model(fb_model),
            )
        )

    return GatewayPlan(
        primary=primary,
        fallbacks=tuple(fallbacks),
        provider_name=settings.name,
        via_broker=resolved.via_broker,
    )


async def resolve_gateway_plan_for_model(model_hint: str | None, *, api_key: str | None = None) -> GatewayPlan:
    """按 ``(model_hint, api_key)`` 异步解析完整网关计划（供对话与手动压缩共用）。"""
    try:
        settings = await sync_to_async(get_gateway_settings, thread_sensitive=True)(model_hint)
    except (DatabaseError, ImproperlyConfigured, RuntimeError) as exc:
        raise BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE) from exc
    if settings is None:
        raise BackendError(
            BackendErrorKind.UNAVAILABLE,
            "未配置可用的 AI 平台（base_url / api_key / 模型），pydantic-ai 无法启动；请联系管理员",
        )
    plan = build_gateway_plan(settings, model_hint=model_hint, api_key=api_key)
    if plan is None:
        raise BackendError(
            BackendErrorKind.UNAVAILABLE,
            "未配置可用的 AI 平台（base_url / api_key / 模型），pydantic-ai 无法启动；请联系管理员",
        )
    return plan


async def resolve_gateway_plan(ctx: RunContext) -> GatewayPlan:
    """异步解析本轮完整网关计划（读缓存/ORM 经 ``sync_to_async``）。"""
    return await resolve_gateway_plan_for_model(ctx.model, api_key=ctx.api_key)


def should_fallback_error(exc: Exception, *, provider_name: str = "", api_key: str = "") -> bool:
    """判定该异常是否值得切换到下一个候选 Key / 降级模型。

    严格遵循 ``gateway_profile`` 教训：400 / 超窗 / 模型不存在等客户端错**绝不**重试降级，
    避免无效计费；401 / 429 / 5xx / 连接断链 / 读超时（含 Pydantic AI v2 翻译后的
    ``ModelConnectionError`` / ``ModelTimeoutError`` / ``ModelRateLimitError`` /
    ``ModelUnavailableError`` / ``ModelServerError`` / ``ModelEmptyResponseError``）才切换，
    并按对应状态码向 ``key_health`` 记账。
    """
    from pydantic_ai.exceptions import (
        ModelAuthenticationError,
        ModelConnectionError,
        ModelContextWindowExceededError,
        ModelEmptyResponseError,
        ModelNotFoundError,
        ModelRateLimitError,
        ModelRequestRejectedError,
        ModelRequestTimeout,
        ModelSchemaTooComplexError,
        ModelServerError,
        ModelUnavailableError,
    )

    status_code = getattr(exc, "status_code", None)

    def _maybe_record(code: int) -> None:
        if provider_name and api_key:
            _record_failure(provider_name, api_key, code)

    if isinstance(exc, (ModelContextWindowExceededError, ModelNotFoundError, ModelSchemaTooComplexError)):
        return False
    if isinstance(exc, ModelAuthenticationError):
        # SDK 把 401 与 403 都归入 ModelAuthenticationError。两者的处理**必须区分冷却时长，
        # 但不能区分「是否轮转」**：
        # - 401 = 凭证失效 → 冷却 600s（`_cooling_seconds`）并换 Key；
        # - 403 = 这把 Key 在该网关上没有这个模型的权限（律所网关按 Key 授权，见
        #   `apps/core/llm/key_pool.py` 的 `COOLABLE_STATUS` 定案）→ **也要轮转**，
        #   否则一把无权限的 Key 永远留在轮转里，每次都 403、永远不换，用户彻底没答案；
        #   冷却走 `_cooling_seconds` 的默认 30s，不会把健康 Key 按 600s 误冷却。
        if isinstance(status_code, int):
            if status_code in (401, 403):
                _maybe_record(status_code)
                return True
            return False
        msg_lower = str(exc).lower()
        if "403" in msg_lower or "forbidden" in msg_lower or "permission" in msg_lower or "accessdenied" in msg_lower:
            # 拿不到状态码时按 403 处理：轮转 + 30s 冷却（不是 600s，也不留在轮转里）
            _maybe_record(403)
            return True
        if (
            "401" in msg_lower
            or "unauthorized" in msg_lower
            or "unauthenticated" in msg_lower
            or "invalid api key" in msg_lower
            or "invalid_api_key" in msg_lower
        ):
            _maybe_record(401)
            return True
        return False
    if isinstance(exc, ModelRequestRejectedError):
        return False
    if isinstance(exc, ModelRateLimitError):
        _maybe_record(429)
        return True
    if isinstance(exc, (ModelUnavailableError, ModelServerError)):
        code = status_code if isinstance(status_code, int) else 503
        _maybe_record(code)
        return True
    if isinstance(exc, (ModelConnectionError, ModelRequestTimeout, ModelEmptyResponseError)):
        return True

    if isinstance(status_code, int):
        if status_code in (401, 429, 500, 502, 503, 504):
            _maybe_record(status_code)
            return True
        # 400 / 403 / 404 / 422 等客户端参数错绝不盲目降级重放
        return False

    cls_name = type(exc).__name__
    if cls_name in (
        "APIConnectionError",
        "APITimeoutError",
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "InternalServerError",
    ):
        return True
    if cls_name == "RateLimitError":
        _maybe_record(429)
        return True
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    return False


def build_openai_model(candidate: ModelCandidate, *, http_client: Any) -> tuple[Any, Any]:
    """为单个 OpenAI 兼容候选构造 ``(OpenAIChatModel, AsyncOpenAI)``，带思考多轮回传配置与 ``extra_body``。"""
    from openai import AsyncOpenAI
    from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
    from pydantic_ai.profiles.openai import OpenAIModelProfile
    from pydantic_ai.providers.openai import OpenAIProvider

    openai_client = AsyncOpenAI(
        base_url=candidate.base_url,
        api_key=candidate.api_key,
        max_retries=0,
        http_client=http_client,
    )
    # Kimi / DeepSeek / vLLM 开启思考 + 连续调用工具时，要求历史 assistant tool_call 消息
    # 原样带回 ``reasoning_content``，否则网关报 400；``OpenAIModelProfile`` 原生支持该协议。
    profile = OpenAIModelProfile(
        openai_chat_thinking_field="reasoning_content",
        openai_chat_send_back_thinking_parts="field" if candidate.thinking_enabled else False,
        openai_chat_thinking_requires_field_on_tool_calls=candidate.thinking_enabled,
    )
    settings = OpenAIChatModelSettings(max_retries=0)
    if candidate.thinking_wire:
        settings["extra_body"] = dict(candidate.thinking_wire)

    model = OpenAIChatModel(
        candidate.model,
        provider=OpenAIProvider(openai_client=openai_client),
        profile=profile,
        settings=settings,
    )
    return model, openai_client


def build_anthropic_model(candidate: ModelCandidate, *, http_client: Any) -> tuple[Any, Any]:
    """为单个 Anthropic Messages 候选构造原生 ``(AnthropicModel, AsyncAnthropic)``。

    复用 ``claude_agent_backend.anthropic_base_url`` 去掉尾部 ``/v1``（SDK 自己拼
    ``/v1/messages``），并开启原生 Prompt Caching（指令 + 工具定义 + 对话消息）。
    """
    from anthropic import AsyncAnthropic
    from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
    from pydantic_ai.providers.anthropic import AnthropicProvider

    from .claude_agent_backend import anthropic_base_url

    anthropic_client = AsyncAnthropic(
        base_url=anthropic_base_url(candidate.base_url),
        api_key=candidate.api_key,
        max_retries=0,
        http_client=http_client,
    )
    settings = AnthropicModelSettings(
        max_retries=0,
        anthropic_cache_instructions=True,
        anthropic_cache_tool_definitions=True,
        anthropic_cache_messages=True,
    )
    if candidate.supports_thinking and candidate.thinking_enabled:
        # Anthropic 协议硬约束：开启 thinking 时 max_tokens 必须严格大于 budget_tokens，
        # 否则默认 4096 <= 8192 在严格校验的 Anthropic 端点上直接返 400；关闭思考时
        # 直接不传 thinking 字段，兼容各类新旧代理网关。
        settings["anthropic_thinking"] = {"type": "enabled", "budget_tokens": 8192}
        settings["max_tokens"] = 16384

    model = AnthropicModel(
        candidate.model,
        provider=AnthropicProvider(anthropic_client=anthropic_client),
        settings=settings,
    )
    return model, anthropic_client


def build_model(candidate: ModelCandidate, *, http_client: Any) -> tuple[Any, Any]:
    """按候选协议分发至原生 ``AnthropicModel`` 或 ``OpenAIChatModel``。"""
    if candidate.protocol == "anthropic":
        return build_anthropic_model(candidate, http_client=http_client)
    return build_openai_model(candidate, http_client=http_client)


def build_model_and_fallback(plan: GatewayPlan, *, http_client: Any) -> tuple[Any, Any | None, list[Any]]:
    """按 ``GatewayPlan`` 构造 ``(primary_model, ModelFallback | None, clients_to_close)``。"""
    from pydantic_ai.capabilities import ModelFallback

    clients: list[Any] = []
    primary_model, primary_client = build_model(plan.primary, http_client=http_client)
    clients.append(primary_client)

    if not plan.fallbacks:
        return primary_model, None, clients

    # 按实际失败的候选模型对象精确归因 API Key，避免候选 Key 的 429 误扣到主 Key 头上；
    # Broker 模式下不向 key_health 记账 broker token（Broker 内部已独立维护上游 Key 冷却）。
    key_by_model_id: dict[int, str] = {
        id(primary_model): "" if plan.via_broker else plan.primary.api_key,
    }
    fallback_models: list[Any] = []
    for candidate in plan.fallbacks:
        fb_model, fb_client = build_model(candidate, http_client=http_client)
        fallback_models.append(fb_model)
        key_by_model_id[id(fb_model)] = "" if plan.via_broker else candidate.api_key
        clients.append(fb_client)

    @dataclass(init=False)
    class _KeyHealthModelFallback(ModelFallback[Any]):
        """按 ``ctx.model`` 精确给故障候选的 Key 记账，同时保持 ``for_run`` 浅拷贝兼容。"""

        _provider_name: str
        _key_by_model_id: dict[int, str]

        def __init__(
            self,
            *models: Any,
            provider_name: str,
            key_map: dict[int, str],
        ) -> None:
            # 传给父类的 fallback_on 不带 api_key（纯谓词，零副作用）；真实记账在
            # on_model_request_error 里按当前失败的 ctx.model 精确归因。
            super().__init__(
                *models,
                fallback_on=lambda exc: should_fallback_error(exc),
                sticky=True,
            )
            self._provider_name = provider_name
            self._key_by_model_id = key_map

        async def on_model_request_error(
            self,
            ctx: Any,
            *,
            request_context: Any,
            error: Exception,
        ) -> Any:
            # 注意：ModelFallback 下 ctx.model 仍是步骤初始主模型，真正刚失败的候选在
            # request_context.model（或 self._attempted_models[-1]）。
            failed_model = getattr(request_context, "model", None)
            if failed_model is None and self._attempted_models:
                failed_model = self._attempted_models[-1]
            if failed_model is None:
                failed_model = getattr(ctx, "model", None)
            failed_key = self._key_by_model_id.get(id(failed_model), "")
            will_fallback = should_fallback_error(
                error,
                provider_name=self._provider_name,
                api_key=failed_key,
            )
            if will_fallback:
                logger.info(
                    "pydantic-ai 候选模型请求失败，尝试切换下一候选 provider=%s model=%s err=%s",
                    self._provider_name,
                    getattr(failed_model, "model_name", ""),
                    type(error).__name__,
                )
            return await super().on_model_request_error(
                ctx,
                request_context=request_context,
                error=error,
            )

    fallback_cap = _KeyHealthModelFallback(
        *fallback_models,
        provider_name=plan.provider_name,
        key_map=key_by_model_id,
    )
    return primary_model, fallback_cap, clients
