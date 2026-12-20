"""pydantic-ai 网关适配层：统一 ``LLMProvider`` + 轮次换 Key + ``fallback_models`` 降级 + 思考多轮兼容。

本模块是 ``pydantic-ai`` 后端对接 Admin ``LLMProvider`` 的唯一入口：
- 思考能力、档位与请求字段全部来自 :mod:`apps.core.llm.gateway_profile`（单一真相）；
- 候选链顺序：**主模型 + 轮次 Key → 同平台其他健康 Key（429/5xx 自愈） → ``fallback_models`` 备用模型**；
- 遇到 401/429/502/503 时向 :mod:`apps.core.llm.key_health` 记账，让全站其它进程立即避开故障 Key；
  候选成功一次即清除该 Key 的冷却（冷却只增不减会让健康 Key 白等 TTL）；
- 每次上游尝试（含降级与重试）都记进本轮 :class:`GatewayAttemptLedger`：单步尝试次数有上限，
  超出即失败而不再继续重放；模型名/成本按**真正被上游接受的那个候选**归因；
- 每个候选的请求都带**总超时**（``request_timeout``，env 可配默认 300s）：pydantic-ai 在整条请求
  （含流读取）外面卡 deadline，超时抛可降级的 ``ModelRequestTimeout``，不再只靠 ``httpx.Timeout`` 分段计时；
- 为推理模型配置 ``OpenAIModelProfile(openai_chat_thinking_field="reasoning_content",
  openai_chat_send_back_thinking_parts="field", openai_chat_thinking_requires_field_on_tool_calls=True)``，
  确保 Kimi / DeepSeek / vLLM 在开启思考 + 多轮 tool call 时正确回传思考链而不报 400。
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.llm.provider_endpoint import KEYLESS_API_KEY, api_key_is_placeholder

from .base import BackendError, BackendErrorKind, RunContext
from .gateway_cache import GatewaySettings, get_gateway_settings, resolve_gateway_target

logger = logging.getLogger(__name__)

#: 单轮 LLM 请求默认超时（秒）。
DEFAULT_LLM_TIMEOUT_SECONDS = 300.0

#: 单次上游请求**总超时**（秒）的环境变量。一个旋钮喂两处：
#: ``GatewayPlan.timeout_seconds``（调用方建 ``httpx`` 客户端的分段超时）与候选模型的
#: ``request_timeout``（pydantic-ai 卡的整条请求 deadline，超时抛 ``ModelRequestTimeout``）。
UPSTREAM_TIMEOUT_ENV = "FACHUAN_PYDANTIC_AI_UPSTREAM_TIMEOUT"

#: 单步（一次模型请求 + 它的降级/重试链）允许的上游尝试次数上限。
ATTEMPT_LIMIT_ENV = "FACHUAN_PYDANTIC_AI_MAX_STEP_ATTEMPTS"
DEFAULT_MAX_STEP_ATTEMPTS = 8

#: 主模型同平台最多尝试几把备用健康 Key（防大池里无限循环）。
MAX_ALTERNATE_KEYS = 2

#: 最多追加几个 ``LLMProvider.fallback_models`` 备用模型。
MAX_FALLBACK_MODELS = 2


def upstream_timeout_seconds() -> float:
    """单次上游请求的总超时（秒，默认 :data:`DEFAULT_LLM_TIMEOUT_SECONDS`）。

    配错不静默：非法值 / 非正数一律 ``logger.warning`` 后回落默认（与
    ``pydantic_ai_control.queue_timeout_seconds`` 等同一风格）。静默取默认会让运维
    以为「已经改过」，而超时行为其实一直没变。
    """
    raw = os.environ.get(UPSTREAM_TIMEOUT_ENV, "").strip()
    if not raw:
        return DEFAULT_LLM_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning(
            "上游总超时配置无法解析（%s=%r），使用默认 %gs", UPSTREAM_TIMEOUT_ENV, raw, DEFAULT_LLM_TIMEOUT_SECONDS
        )
        return DEFAULT_LLM_TIMEOUT_SECONDS
    if value <= 0:
        logger.warning(
            "上游总超时必须为正数（%s=%r），使用默认 %gs", UPSTREAM_TIMEOUT_ENV, raw, DEFAULT_LLM_TIMEOUT_SECONDS
        )
        return DEFAULT_LLM_TIMEOUT_SECONDS
    return value


def max_step_attempts() -> int:
    """单步允许的上游尝试次数（含 ``fallback`` 与 ``retry``，默认 8）。

    **0 / 负数不当作「关掉上限」**：这个上限防的正是「一条 SSE 变成配额放大器」，
    一个能关掉的闸门在事故当天一定会被配成关掉的。非法值 warning 后回落默认。
    """
    raw = os.environ.get(ATTEMPT_LIMIT_ENV, "").strip()
    if not raw:
        return DEFAULT_MAX_STEP_ATTEMPTS
    try:
        value = int(raw)
    except ValueError:
        logger.warning(
            "上游尝试上限配置无法解析（%s=%r），使用默认 %d", ATTEMPT_LIMIT_ENV, raw, DEFAULT_MAX_STEP_ATTEMPTS
        )
        return DEFAULT_MAX_STEP_ATTEMPTS
    if value <= 0:
        logger.warning(
            "上游尝试上限必须为正整数（%s=%r），使用默认 %d", ATTEMPT_LIMIT_ENV, raw, DEFAULT_MAX_STEP_ATTEMPTS
        )
        return DEFAULT_MAX_STEP_ATTEMPTS
    return value


@dataclass(frozen=True)
class ModelCandidate:
    """网关候选点：一个 ``(protocol, model, api_key, thinking_wire)`` 组合。"""

    provider_name: str
    base_url: str
    api_key: str = field(repr=False)
    model: str
    thinking_wire: dict[str, Any]
    thinking_enabled: bool
    supports_thinking: bool
    protocol: str = "openai"


@dataclass
class GatewayAttemptLedger:
    """本轮上游尝试账本：单步限额（F4）+ 真正服务候选的归因（F6）+ 失败可观测。

    一个 :class:`GatewayPlan` 带一个实例（= 一次 run 一个），**不做模块级全局计数**：全局计数会让
    并发会话互相吃掉对方的额度，也回答不了「这一轮到底由哪个候选服务」。

    「单步」的口径：从上一次**成功打开上游**到下一次成功之间的所有尝试（``fallback`` 与
    ``retry`` 都算）。归零点就是这一步结束的那一刻，所以 ``attempts_in_step`` 天然等于
    「这一步已经重放了几次」。
    """

    #: 单步允许的尝试次数（默认 8，env 可配，见 :func:`max_step_attempts`）。
    limit: int = field(default_factory=max_step_attempts)
    #: 自上次成功服务以来的尝试次数（= 当前这一步已重放几次）。
    attempts_in_step: int = 0
    #: 本轮累计尝试次数（观测用）。
    total_attempts: int = 0
    #: 本轮失败尝试次数（观测用）。
    failed_attempts: int = 0
    #: 最近一次**真的被上游接受**的候选——模型名与成本按它归因（F6）。
    served: ModelCandidate | None = None
    #: 最近一次失败的 ``类型: 摘要``（观测用；不含 Key）。
    last_error: str = ""

    def begin_attempt(self, candidate: ModelCandidate) -> None:
        """记一次上游尝试；达到单步上限就直接失败，不再继续降级重放。

        ``attempts_in_step`` 计的是**真正发出去的请求**：超限那一次在发之前就被拦下，
        不计数，否则账本会把一次没发出去的尝试也说成「试过了」。
        """
        if self.attempts_in_step >= self.limit:
            logger.warning(
                "pydantic-ai 单步上游尝试达到上限 provider=%s model=%s limit=%d",
                candidate.provider_name,
                candidate.model,
                self.limit,
            )
            raise BackendError(
                BackendErrorKind.UNAVAILABLE,
                f"上游模型连续失败（单步尝试已达 {self.limit} 次），已停止继续降级重放；请稍后重试",
            )
        self.total_attempts += 1
        self.attempts_in_step += 1

    def note_failure(self, candidate: ModelCandidate | None, error: BaseException) -> None:
        """记一次失败的候选尝试（只做观测与计数，不改变降级判定）。"""
        if isinstance(error, BackendError):
            # 预算耗尽是网关自己拦下的（请求根本没发），不能算成候选的失败。
            return
        self.failed_attempts += 1
        self.last_error = f"{type(error).__name__}: {error}"[:200]
        logger.info(
            "pydantic-ai 候选尝试失败 provider=%s model=%s attempt=%d/%d err=%s",
            getattr(candidate, "provider_name", ""),
            getattr(candidate, "model", ""),
            self.attempts_in_step,
            self.limit,
            type(error).__name__,
        )

    def note_served(self, candidate: ModelCandidate) -> None:
        """记「这个候选真的服务了本轮」：归零单步计数，并把模型名/成本归因切到它。"""
        if self.attempts_in_step > 1:
            logger.info(
                "pydantic-ai 降级/重试后由候选服务 provider=%s model=%s attempt=%d",
                candidate.provider_name,
                candidate.model,
                self.attempts_in_step,
            )
        self.served = candidate
        self.attempts_in_step = 0

    def reported_model(self, fallback_model: str) -> str:
        """模型名/成本归因：有候选真的服务过就报它，否则退回传入的模型名（主候选）。"""
        return self.served.model if self.served is not None else fallback_model


@dataclass(frozen=True)
class GatewayPlan:
    """本轮完整网关计划：主候选 + 备选降级链（同平台备用 Key + ``fallback_models``）。"""

    primary: ModelCandidate
    fallbacks: tuple[ModelCandidate, ...]
    provider_name: str
    timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS
    via_broker: bool = False
    #: 本轮尝试账本：``build_model_and_fallback`` 会把它挂到每个候选模型上，运行期回填。
    #: ``compare=False``——它是运行期状态，不该参与两个计划的相等性判断。
    ledger: GatewayAttemptLedger = field(default_factory=GatewayAttemptLedger, compare=False)

    def reported_model(self) -> str:
        """本轮真实服务候选的模型名（未降级时即主模型）——模型名/成本归因的唯一真值源。"""
        return self.ledger.reported_model(self.primary.model)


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


def _clear_cooling(provider_name: str, api_key: str) -> None:
    """该 Key 刚在上游成功一次，清掉它的冷却。

    F2：``mark_cooling`` 只增不减时，一把健康 Key 会白等整个 TTL（401 是 600s）；而「成功一次
    即可清除」正是 ``key_health.clear_cooling`` 的契约。与 :func:`_record_failure` 同一
    fail-open 口径：缓存不可用不影响本轮请求。
    """
    if not provider_name or not api_key:
        return
    try:
        from apps.core.llm.key_health import clear_cooling

        clear_cooling(provider_name, api_key)
    except _KEY_HEALTH_ERRORS:
        logger.debug("key_health 清除冷却跳过 provider=%s", provider_name)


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


def _next_chain_key(healthy_alts: list[str], used_keys: set[str], primary_key: str) -> str:
    """降级模型优先用**链上还没用过**的健康 Key；全用过（单 Key 部署）才回落到第一把备 Key。

    回落顺序刻意不是主 Key：走到降级模型时主 Key 刚刚失败过（429/5xx），拿它重放
    正是 F1 要防的那个“全部 fallback 打同一把”。
    """
    for key in healthy_alts:
        if key not in used_keys:
            return key
    return healthy_alts[0] if healthy_alts else primary_key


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
        # F1：备用 Key 必须**互不相同、且不是本轮已经用过的那把**。``LLMProvider.api_keys``
        # 允许同一把 Key 按模型范围写多行（``key|model1`` / ``key|model2``），去重前同一
        # Key 会在列表里出现好几次——429 风暴下整条降级链就压成「同一把 Key 反复重放」，
        # 既浪费配额，又让真正的备用 Key 一次都没被试过。
        healthy_alts = []
        for key in settings.api_keys:
            if not key or key == resolved.api_key or key in cooling or key in healthy_alts:
                continue
            healthy_alts.append(key)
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
    used_keys = {resolved.api_key, *(candidate.api_key for candidate in fallbacks)}
    for fb_model in settings.fallback_models[:MAX_FALLBACK_MODELS]:
        if fb_model == resolved.model:
            continue
        fb_key = resolved.api_key if resolved.via_broker else _next_chain_key(healthy_alts, used_keys, resolved.api_key)
        used_keys.add(fb_key)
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

    # 3) 同一候选列表内 ``(model, api_key)`` 去重：主候选本身也占一个位。重复候选等于
    # 白送一次计费重放（而且 ``ModelFallback`` 会把它当成“另一个候选”真发出去）。
    seen: set[tuple[str, str]] = {(primary.model, primary.api_key)}
    unique_fallbacks: list[ModelCandidate] = []
    for candidate in fallbacks:
        identity = (candidate.model, candidate.api_key)
        if identity in seen:
            continue
        seen.add(identity)
        unique_fallbacks.append(candidate)

    return GatewayPlan(
        primary=primary,
        fallbacks=tuple(unique_fallbacks),
        provider_name=settings.name,
        timeout_seconds=upstream_timeout_seconds(),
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
    from .pydantic_ai_work import route_model

    return await resolve_gateway_plan_for_model(route_model(ctx), api_key=ctx.api_key)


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
    from openai import AsyncOpenAI, omit
    from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
    from pydantic_ai.profiles.openai import OpenAIModelProfile
    from pydantic_ai.providers.openai import OpenAIProvider

    # 本机/内网免鉴权平台：SDK 要求构造期非空 Key，请求期靠 settings 的 extra_headers
    # 显式省略 Authorization（构造期 default_headers 的 omit 过不了 SDK 校验）。
    effective_key = KEYLESS_API_KEY if api_key_is_placeholder(candidate.api_key) else candidate.api_key
    openai_client = AsyncOpenAI(
        base_url=candidate.base_url,
        api_key=effective_key,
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
    # F5 总超时：``httpx.Timeout`` 只管单次传输（建连/读一次），慢速滴流与 SDK 自己的多次重试
    # 都能绕过它；``request_timeout`` 是 pydantic-ai 给整条请求（含流读取）卡的 deadline，
    # 超时抛 ``ModelRequestTimeout``（``should_fallback_error`` 认它 → 会降级到下一个候选）。
    settings = OpenAIChatModelSettings(max_retries=0, request_timeout=upstream_timeout_seconds())
    if api_key_is_placeholder(candidate.api_key):
        # 占位 Key 必须靠请求级 extra_headers 把 Authorization 省略掉：openai SDK 的
        # _validate_headers 只认这次请求的 custom_headers，构造期默认头不认。
        settings["extra_headers"] = cast("dict[str, str]", {"Authorization": omit})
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
    from anthropic import AsyncAnthropic, omit
    from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
    from pydantic_ai.providers.anthropic import AnthropicProvider

    from .claude_agent_backend import anthropic_base_url

    anthropic_kwargs: dict[str, Any] = {}
    if api_key_is_placeholder(candidate.api_key):
        # Anthropic SDK 即使 api_key="" 也会发空的 Authorization；显式 omit 两个鉴权头。
        anthropic_kwargs["default_headers"] = {"X-Api-Key": omit, "Authorization": omit}
    anthropic_client = AsyncAnthropic(
        base_url=anthropic_base_url(candidate.base_url),
        api_key="" if api_key_is_placeholder(candidate.api_key) else candidate.api_key,
        max_retries=0,
        http_client=http_client,
        **anthropic_kwargs,
    )
    settings = AnthropicModelSettings(
        max_retries=0,
        # F5：与 OpenAI 通道同口径的整条请求总超时（见 ``build_openai_model`` 的注释）。
        request_timeout=upstream_timeout_seconds(),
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


def _candidate_of(model: Any) -> ModelCandidate | None:
    """沿 ``WrapperModel.wrapped`` 链找回候选（pydantic-ai 可能在候选外再包一层）。"""
    for _ in range(8):
        if model is None:
            return None
        candidate = getattr(model, "gateway_candidate", None)
        if isinstance(candidate, ModelCandidate):
            return candidate
        model = getattr(model, "wrapped", None)
    return None


def _health_key(plan: GatewayPlan, candidate: ModelCandidate) -> str:
    """这把候选 Key 能不能进 ``key_health`` 记账/清冷却。

    Broker 令牌不记：Broker 内部已独立维护上游 Key 冷却，拿令牌去记账只会把 Broker 自己
    误冷却。空串 = 不记。
    """
    if plan.via_broker or api_key_is_placeholder(candidate.api_key):
        return ""
    return candidate.api_key


def build_model_and_fallback(plan: GatewayPlan, *, http_client: Any) -> tuple[Any, Any | None, list[Any]]:
    """按 ``GatewayPlan`` 构造 ``(primary_model, ModelFallback | None, clients_to_close)``。

    主候选与每个降级候选都套一层 :class:`_CandidateModel`：尝试计数（F4）、成功清冷却（F2）、
    记录真正服务的候选（F6）全发生在**模型入口**——``retry``（``RetryOnModelErrors``）与
    ``fallback``（``ModelFallback``）都是「再调一次模型」，在旁边记账永远数不到它们。
    """
    from pydantic_ai.capabilities import ModelFallback
    from pydantic_ai.models.wrapper import WrapperModel

    class _CandidateModel(WrapperModel):
        """一个候选模型 + 本轮账本：计次、成功清冷却、归因实际服务的候选。

        ``WrapperModel`` 逐项转发 ``settings`` / ``_start_request_deadline`` / ``model_id``，
        所以总超时（F5）与 ``ModelFallback`` 的粘性降级都不受这层影响。不是 dataclass：
        自动生成的 ``__repr__`` 会把 ``ModelCandidate.api_key`` 明文打出来。
        """

        def __init__(
            self,
            candidate: ModelCandidate,
            wrapped: Any,
            *,
            ledger: GatewayAttemptLedger,
            health_key: str,
        ) -> None:
            super().__init__(wrapped)
            self.gateway_candidate = candidate
            self.ledger = ledger
            self.health_key = health_key

        def _note_served(self) -> None:
            """上游已接受这次请求：归零单步计数、按这个候选归因、清它的冷却。"""
            self.ledger.note_served(self.gateway_candidate)
            _clear_cooling(self.gateway_candidate.provider_name, self.health_key)

        async def request(
            self,
            messages: list[Any],
            model_settings: Any,
            model_request_parameters: Any,
        ) -> Any:
            self.ledger.begin_attempt(self.gateway_candidate)
            response = await self.wrapped.request(messages, model_settings, model_request_parameters)
            self._note_served()
            return response

        @asynccontextmanager
        async def request_stream(
            self,
            messages: list[Any],
            model_settings: Any,
            model_request_parameters: Any,
            run_context: Any | None = None,
        ) -> AsyncGenerator[Any]:
            # 这一层在流「打开」时（而不是消费完时）算成功：429/401/5xx 在打开阶段就抛，
            # 于是失败候选会被计数；而打开成功即可证明这把 Key 没被限流/鉴权失败。
            # 只有流完整消费完才算成功：200 后 SSE 内报错时不能归零计数/清冷却
            self.ledger.begin_attempt(self.gateway_candidate)
            async with self.wrapped.request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as stream:
                yield stream
                self._note_served()

    clients: list[Any] = []
    ledger = plan.ledger
    primary_model, primary_client = build_model(plan.primary, http_client=http_client)
    clients.append(primary_client)
    primary_model = _CandidateModel(
        plan.primary,
        primary_model,
        ledger=ledger,
        health_key=_health_key(plan, plan.primary),
    )

    if not plan.fallbacks:
        return primary_model, None, clients

    fallback_models: list[Any] = []
    for candidate in plan.fallbacks:
        fb_model, fb_client = build_model(candidate, http_client=http_client)
        fallback_models.append(
            _CandidateModel(
                candidate,
                fb_model,
                ledger=ledger,
                health_key=_health_key(plan, candidate),
            )
        )
        clients.append(fb_client)

    @dataclass(init=False)
    class _KeyHealthModelFallback(ModelFallback[Any]):
        """按实际失败的候选给故障 Key 记账，并把每次尝试写进本轮账本。"""

        _provider_name: str
        _ledger: GatewayAttemptLedger

        def __init__(
            self,
            *models: Any,
            provider_name: str,
            ledger: GatewayAttemptLedger,
        ) -> None:
            # 传给父类的 fallback_on 不带 api_key（纯谓词，零副作用）；真实记账在
            # on_model_request_error 里按当前失败的 ctx.model 精确归因。
            super().__init__(
                *models,
                fallback_on=should_fallback_error,
                sticky=True,
            )
            self._provider_name = provider_name
            self._ledger = ledger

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
            failed_candidate = _candidate_of(failed_model)
            failed_key = _health_key(plan, failed_candidate) if failed_candidate is not None else ""
            self._ledger.note_failure(failed_candidate, error)
            will_fallback = should_fallback_error(
                error,
                provider_name=self._provider_name,
                api_key=failed_key,
            )
            if will_fallback:
                logger.info(
                    "pydantic-ai 候选模型请求失败，尝试切换下一候选 provider=%s model=%s err=%s",
                    self._provider_name,
                    getattr(failed_candidate, "model", "") or getattr(failed_model, "model_name", ""),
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
        ledger=ledger,
    )
    return primary_model, fallback_cap, clients
