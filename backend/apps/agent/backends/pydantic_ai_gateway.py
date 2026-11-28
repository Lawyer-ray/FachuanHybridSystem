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
    """网关候选点：一个 ``(model, api_key, thinking_wire)`` 组合。"""

    provider_name: str
    base_url: str
    api_key: str
    model: str
    thinking_wire: dict[str, Any]
    thinking_enabled: bool
    supports_thinking: bool


@dataclass(frozen=True)
class GatewayPlan:
    """本轮完整网关计划：主候选 + 备选降级链（同平台备用 Key + ``fallback_models``）。"""

    primary: ModelCandidate
    fallbacks: tuple[ModelCandidate, ...]
    provider_name: str
    timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS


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
    )


def build_gateway_plan(settings: GatewaySettings, *, model_hint: str | None, api_key: str | None) -> GatewayPlan | None:
    """纯函数：根据 ``GatewaySettings`` 构建「主候选 + 备用 Key + ``fallback_models``」计划。"""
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
    )

    cooling = _cooling_keys(settings.name, settings.api_keys)
    healthy_alts = [k for k in settings.api_keys if k != resolved.api_key and k not in cooling]

    fallbacks: list[ModelCandidate] = []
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
            )
        )

    # 2) Admin 配置的降级模型链（``LLMProvider.fallback_models``）
    fb_key = healthy_alts[0] if healthy_alts else resolved.api_key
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
            )
        )

    return GatewayPlan(
        primary=primary,
        fallbacks=tuple(fallbacks),
        provider_name=settings.name,
    )


async def resolve_gateway_plan(ctx: RunContext) -> GatewayPlan:
    """异步解析本轮完整网关计划（读缓存/ORM 经 ``sync_to_async``）。"""
    try:
        settings = await sync_to_async(get_gateway_settings, thread_sensitive=True)(ctx.model)
    except (DatabaseError, ImproperlyConfigured, RuntimeError) as exc:
        raise BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE) from exc
    if settings is None:
        raise BackendError(
            BackendErrorKind.UNAVAILABLE,
            "未配置可用的 AI 平台（base_url / api_key / 模型），pydantic-ai 无法启动；请联系管理员",
        )
    plan = build_gateway_plan(settings, model_hint=ctx.model, api_key=ctx.api_key)
    if plan is None:
        raise BackendError(
            BackendErrorKind.UNAVAILABLE,
            "未配置可用的 AI 平台（base_url / api_key / 模型），pydantic-ai 无法启动；请联系管理员",
        )
    return plan


def should_fallback_error(exc: Exception, *, provider_name: str = "", api_key: str = "") -> bool:
    """判定该异常是否值得切换到下一个候选 Key / 降级模型。

    严格遵循 ``gateway_profile`` 教训：400（参数错 / 上下文超窗）**绝不**重试降级，
    避免 4 倍无效计费；429 / 502 / 503 / 504 / 连接超时才切换，并顺手给 ``key_health`` 记账。
    """
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        if status_code in (401, 429, 500, 502, 503, 504):
            _record_failure(provider_name, api_key, status_code)
            return True
        # 400 / 403 / 404 / 422 等客户端参数错绝不盲目降级重放
        return False

    cls_name = type(exc).__name__
    if cls_name in ("APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout", "ReadTimeout"):
        return True
    if cls_name == "RateLimitError":
        _record_failure(provider_name, api_key, 429)
        return True
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    return False


def build_openai_model(candidate: ModelCandidate, *, http_client: Any) -> tuple[Any, Any]:
    """为单个候选构造 ``(OpenAIChatModel, AsyncOpenAI)``，带思考多轮回传配置与 ``extra_body``。"""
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


def build_model_and_fallback(plan: GatewayPlan, *, http_client: Any) -> tuple[Any, Any | None, list[Any]]:
    """按 ``GatewayPlan`` 构造 ``(primary_model, ModelFallback | None, clients_to_close)``。"""
    from pydantic_ai.capabilities import ModelFallback

    clients: list[Any] = []
    primary_model, primary_client = build_openai_model(plan.primary, http_client=http_client)
    clients.append(primary_client)

    if not plan.fallbacks:
        return primary_model, None, clients

    fallback_models: list[Any] = []
    for candidate in plan.fallbacks:
        fb_model, fb_client = build_openai_model(candidate, http_client=http_client)
        fallback_models.append(fb_model)
        clients.append(fb_client)

    fallback_cap = ModelFallback(
        *fallback_models,
        fallback_on=lambda exc: should_fallback_error(
            exc,
            provider_name=plan.provider_name,
            api_key=plan.primary.api_key,
        ),
        sticky=True,
    )
    return primary_model, fallback_cap, clients
