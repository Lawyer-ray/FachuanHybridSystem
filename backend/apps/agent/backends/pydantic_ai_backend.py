"""pydantic-ai 后端：全满血 Pydantic AI v2 原生运行时（``AgentBackend``）。

由四个职责清晰的支撑模块装配而成：

1. **网关层**（:mod:`pydantic_ai_gateway`）：统一读取 Admin ``LLMProvider``，
   按唯一权威 :mod:`apps.core.llm.gateway_profile` 下发思考开关与 ``reasoning_content``
   多轮回传配置；经 ``ModelFallback`` 支持单轮内 429/5xx 自动换健康 Key 与
   ``fallback_models`` 降级（并给 ``key_health`` 记账）；``httpx2.AsyncClient(trust_env=False)``
   直连内网网关绕过宿主机代理。
2. **MCP 工具层**（:mod:`pydantic_ai_mcp`）：按 ``(url, sha256(token), session_id, tier)``
   分桶热连接池（绝不跨律师/跨会话共享）；默认 ``full`` 档 + 「高频直连（复用
   ``mcp_server/tool_tiers.py``）+ 长尾按需 ``ToolSearch``」混合工具面；四道出参守卫
   （剥内部调试字段 / 不可见字符警告 / PII 敏感号码脱敏 / 超长安全截断）。
3. **历史与压缩层**（:mod:`pydantic_ai_history`）：进程内结构化 ``ModelMessage`` 热缓存
   + 冷启动 DB 回填（保 prompt cache 前缀稳定与原生工具边界）；中文法律域自动上下文压缩
   （保案号/主体/金额/期限/法条锚点，发 ``compaction`` 事件并上报水位）。
4. **运行中控制面**（:mod:`pydantic_ai_control`）：``LiveBackendHandle`` 接通运行中
   插话（``steer``）、追问队列（``follow_up``）、真中止（``abort``）与实时统计，
   并带并发执行位限流与排队播报。

**不接管**（留在编排层 ``services/chat/stream.py``）：铸造用户凭证、写
``AgentMessage`` / ``AgentRun``、发 ``meta`` / ``done``、订阅事件总线。
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import logging
import os
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
from typing import Any

from .base import (
    BackendCapabilities,
    BackendError,
    BackendErrorKind,
    LiveBackendHandle,
    RunContext,
    SkillDelivery,
    StreamFrame,
)
from .pydantic_ai_brief import TOOL_NAME as BRIEF_TOOL
from .pydantic_ai_control import (
    DEFAULT_MAX_RUNS,
    MAX_RUNS_ENV,
    LiveRunState,
    PydanticAiHandle,
    build_steer_capability,
    get_background_run_slots,
    get_run_slots,
    max_runs,
)
from .pydantic_ai_external_mcp import PreparedExternalMcp, acquire_external_mcp_surfaces, is_external_tool_name
from .pydantic_ai_gateway import (
    DEFAULT_LLM_TIMEOUT_SECONDS,
    GatewayPlan,
    ModelCandidate,
    build_model,
    build_model_and_fallback,
    non_thinking_candidate,
    resolve_gateway_plan,
    resolve_gateway_plan_for_model,
    thinking_extra,
)
from .pydantic_ai_history import (
    ContextGauge,
    build_compaction_capability,
    compact_session_now,
    estimate_messages_tokens,
    estimate_text_tokens,
    load_session_history,
    save_session_history,
)
from .pydantic_ai_mcp import (
    BLOCKED_TOOL_NAMES,
    MAX_TOOL_RESULT_CHARS_ENV,
    TOOL_SEARCH_ENV,
    TOOL_TIER_ENV,
    PreparedMcpSurface,
    acquire_mcp_surface,
    full_name,
    guard_tool_result,
    guard_tool_text,
    is_direct_tool,
    parse_patterns,
    release_mcp_surface,
    search_legal_tools,
    short_name,
    tool_allowed,
    tool_search_enabled,
    tool_tier,
)
from .pydantic_ai_multimodal import build_user_prompt
from .pydantic_ai_prompt import build_system_prompt, render_system_prompt
from .pydantic_ai_workspace import TurnWorkspace
from .result_store import BoundedResultStore

logger = logging.getLogger(__name__)

#: 后端标识。进事件流的 ``agent`` 字段与 ``AgentRun`` 归因，改名等于历史数据对不上。
KIND = "pydantic-ai"

#: 审批闸门开关（默认开）。关掉时 ``approval`` 能力声明同步为 ``False``。
APPROVAL_ENV = "FACHUAN_PYDANTIC_AI_APPROVAL"

#: 默认单轮最大模型请求数（未指定 ``ctx.max_turns`` 时的防失控上限）。
DEFAULT_MAX_REQUESTS = 24

#: 单轮最大模型请求数的环境变量覆盖（未指定 ``ctx.max_turns`` 时生效）。
REQUEST_LIMIT_ENV = "FACHUAN_PYDANTIC_AI_REQUEST_LIMIT"

#: 等事件队列的 tick 上限（秒）。超时 ``yield None`` 让编排层排空审批事件总线。
TICK_TIMEOUT_SECONDS = 0.2

#: 审批拒绝后回流给模型的文案（模型据此换只读方案，不直接中止整轮）。
APPROVAL_REJECTED_MESSAGE = "律师未批准该操作（已拒绝），请换一个只读方案或告知用户需要人工处理。"

#: 工具面搜索单次返回上限（配合 ``defer_loading`` 混合分层）。
TOOL_SEARCH_MAX_RESULTS = 12


@dataclass(frozen=True)
class PydanticAiRunResult:
    """一轮跑完后交回编排层的收尾事实（含上下文水位，供前端水位条展示）。"""

    model: str | None
    context_used: int | None = None
    context_total: int | None = None


# ── 可用性与能力声明 ──────────────────────────────────────────────────────


def is_available() -> bool:
    """探测 ``pydantic_ai`` 是否已安装（纯 ``find_spec``，不 import、不起进程）。"""
    return importlib.util.find_spec("pydantic_ai") is not None


def approval_enabled() -> bool:
    """审批闸门是否启用（默认开）。"""
    raw = os.environ.get(APPROVAL_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def max_requests() -> int:
    """单轮最大模型请求数（默认 :data:`DEFAULT_MAX_REQUESTS`）。

    ``ctx.max_turns`` 未指定时使用。即使非法 / 非正数也不当「不限」：0 会静默变成
    无上限，所以非法值 warning 后回落默认（同 ``pydantic_ai_gateway.max_step_attempts``）。
    案件目录 @ 引用后一轮可能连调 30+ 次工具，需要更高上限时用这个环境变量调大，
    不改默认值（默认 24 与 claude-agent / qoder 的 ``MAX_TURNS`` 保持一致）。
    """
    raw = os.environ.get(REQUEST_LIMIT_ENV, "").strip()
    if not raw:
        return DEFAULT_MAX_REQUESTS
    try:
        value = int(raw)
    except ValueError:
        logger.warning("请求上限配置无法解析（%s=%r），使用默认 %d", REQUEST_LIMIT_ENV, raw, DEFAULT_MAX_REQUESTS)
        return DEFAULT_MAX_REQUESTS
    if value <= 0:
        logger.warning("请求上限必须为正整数（%s=%r），使用默认 %d", REQUEST_LIMIT_ENV, raw, DEFAULT_MAX_REQUESTS)
        return DEFAULT_MAX_REQUESTS
    return value


def backend_capabilities() -> BackendCapabilities:
    """后端静态能力声明（每项 True 均由真实实现背书）。"""
    return BackendCapabilities(
        streaming=True,
        tool_calls=True,
        approval=approval_enabled(),
        compaction=True,
        manual_compaction=True,
        steer=True,
        # 与 LiveSessionRegistry 单会话互斥锁及按 session_id 存储的历史缓存口径严格一致
        concurrent_in_session=False,
        skill_delivery=SkillDelivery.PROMPT,
    )


# ── 系统提示与技能注入 ───────────────────────────────────────────────────


def _system_prompt_text(ctx: RunContext) -> str:
    """同步渲染系统提示（供单测与同步调用方；运行中由 ``build_system_prompt`` 注入记忆快照）。"""
    return render_system_prompt(ctx)


def apply_thinking_level(plan: GatewayPlan, level: str | None) -> GatewayPlan:
    """把本轮显式思考档位覆盖到网关计划的每个候选上（``level`` 为空时原样返回）。

    语义与 :func:`apps.core.llm.gateway_profile.resolve_thinking` 对齐：

    - 模型不支持思考 → 候选原样（不注入任何思考字段）；
    - ``level == "off"`` → 显式关思考（``thinking=False``，不带 effort）；
    - 平台总开关关着（``thinking_enabled=False``）→ 保持关；
    - 否则保持 ``thinking=True`` 并把 ``reasoning_effort`` 换成
      :func:`gateway_profile.gateway_effort` 归一后的值（``medium`` 等非法档位
      不原样下发，避免网关 400）。
    """
    cleaned = (level or "").strip().lower()
    if not cleaned:
        return plan

    from apps.core.llm.gateway_profile import resolve_thinking, wire_fields

    def _apply(candidate: ModelCandidate) -> ModelCandidate:
        if not candidate.supports_thinking:
            return candidate
        # 平台总开关（``thinking_enabled``）关着时保持关，不因本轮档位重新打开。
        if not candidate.thinking_enabled and cleaned != "off":
            return candidate
        directives = resolve_thinking(
            candidate.model,
            enable_thinking=cleaned != "off",
            level=cleaned,
        )
        return replace(
            candidate,
            thinking_wire=wire_fields(directives),
            thinking_enabled=directives.enabled,
        )

    return replace(
        plan,
        primary=_apply(plan.primary),
        fallbacks=tuple(_apply(candidate) for candidate in plan.fallbacks),
    )


# ── 序列化与事件翻译 ─────────────────────────────────────────────────────


def _serialize_args(args: Any) -> str | None:
    if args is None or args == {} or args == "":
        return None
    if isinstance(args, str):
        return args
    try:
        return json.dumps(args, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(args)


def _result_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


class _EventSink:
    """后台运行任务 → 外层流式生成器的保序队列（满载自动合并增量文本，绝不丢正文或结构帧）。"""

    MAXSIZE = 1024
    OVERFLOW_LIMIT = 2048

    def __init__(self, ctx: RunContext, kind: str) -> None:
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self.MAXSIZE)
        self._overflow: list[dict[str, Any]] = []
        self._ctx = ctx
        self._kind = kind
        self._dropped = 0

    def push(self, frame: dict[str, Any]) -> None:
        tagged = {**frame, "agent": self._kind, "run_id": self._ctx.run_id}
        if not self._overflow:
            try:
                self.queue.put_nowait(tagged)
                return
            except asyncio.QueueFull:
                pass
        # 队列满或已有溢出帧：同类型连续 delta / thinking 合并，零丢字且严格保序
        if (
            self._overflow
            and tagged.get("type") in ("delta", "thinking")
            and self._overflow[-1].get("type") == tagged.get("type")
        ):
            self._overflow[-1]["content"] = f"{self._overflow[-1].get('content', '')}{tagged.get('content', '')}"
            return
        if len(self._overflow) < self.OVERFLOW_LIMIT:
            self._overflow.append(tagged)
            return
        # 极端兜底：仅在溢出区也满时丢弃最旧的非关键 delta
        self._dropped += 1
        for idx, queued in enumerate(self._overflow):
            if queued.get("type") in ("delta", "thinking"):
                self._overflow.pop(idx)
                self._overflow.append(tagged)
                break
        if self._dropped == 1 or self._dropped % 50 == 0:
            logger.warning(
                "pydantic-ai 事件溢出区满（已丢 %d 条）：run=%s",
                self._dropped,
                self._ctx.run_id,
            )

    def drain_nowait(self) -> list[dict[str, Any]]:
        frames: list[dict[str, Any]] = []
        while True:
            try:
                frames.append(self.queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if self._overflow:
            frames.extend(self._overflow)
            self._overflow.clear()
        return frames


def _translate_event(event: Any) -> list[dict[str, Any]]:
    """把 Pydantic AI v2 ``AgentStreamEvent`` 翻译为 ``sse_types.py`` 契约事件列表。"""
    event_kind = getattr(event, "event_kind", "")

    if event_kind == "part_start":
        part = getattr(event, "part", None)
        part_kind = getattr(part, "part_kind", "")
        content = getattr(part, "content", "") or ""
        if not content:
            return []
        if part_kind == "text":
            return [{"type": "delta", "content": content}]
        if part_kind == "thinking":
            return [{"type": "thinking", "content": content}]
        return []

    if event_kind == "part_delta":
        delta = getattr(event, "delta", None)
        delta_kind = getattr(delta, "part_delta_kind", "")
        content = getattr(delta, "content_delta", "") or ""
        if not content:
            return []
        if delta_kind == "text":
            return [{"type": "delta", "content": content}]
        if delta_kind == "thinking":
            return [{"type": "thinking", "content": content}]
        return []

    if event_kind == "function_tool_call":
        part = getattr(event, "part", None)
        if part is None:
            return []
        name = short_name(str(getattr(part, "tool_name", "") or ""))
        call_id = str(getattr(part, "tool_call_id", "") or "")
        args_raw = getattr(part, "args", None)
        return [
            {
                "type": "tool_call",
                "tool_call_id": call_id,
                "name": name,
                "arguments": _serialize_args(args_raw),
            }
        ]

    if event_kind == "function_tool_result":
        part = getattr(event, "part", None)
        if part is None:
            return []
        name = short_name(str(getattr(part, "tool_name", "") or ""))
        call_id = str(getattr(part, "tool_call_id", "") or "")
        part_kind = getattr(part, "part_kind", "")
        content = getattr(part, "content", None)
        if part_kind == "retry-prompt":
            is_error = True
        else:
            outcome = getattr(part, "outcome", "success")
            is_error = outcome != "success" or (
                isinstance(content, dict) and content.get("status") in ("delivery_failed", "blocked")
            )
        return [
            {
                "type": "tool_result",
                "tool_call_id": call_id,
                "name": name,
                "result": _result_text(content),
                "is_error": is_error,
            }
        ]

    return []


def _usage_frame(usage: Any) -> dict[str, Any] | None:
    """``RunUsage`` → ``sse_types.UsageEvent``（扣除 cache_read + cache_write，防双重计账）。

    Pydantic AI v2 ``UsageBase.input_tokens`` 为含缓存总口径（含 ``cache_read_tokens`` 与
    ``cache_write_tokens``），此处还原为非缓存增量输入 token，使前端缓存命中率精确。
    """
    if usage is None:
        return None
    raw_input = int(getattr(usage, "input_tokens", 0) or 0)
    output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    cache_read = int(getattr(usage, "cache_read_tokens", 0) or 0)
    cache_write = int(getattr(usage, "cache_write_tokens", 0) or 0)
    if raw_input == 0 and output_tokens == 0 and cache_read == 0 and cache_write == 0:
        return None
    return {
        "type": "usage",
        "input_tokens": max(0, raw_input - cache_read - cache_write),
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
    }


def _record_undelivered(live_state: Any, exc: BaseException) -> None:
    """异常收尾时把未消费队列取出并挂到异常上（N-R6-03）。

    日志由 :meth:`LiveRunState.collect_undelivered` 写（只记条数不记原文）；
    这里把计数字段挂到 ``BackendError.detail``（或非 BackendError 的
    ``_backend_error_detail``，由 ``_stream`` wrap 后透传），让客户端在 error 帧
    ``detail`` 里能看到还有几条已排队消息未送达。
    """
    undelivered = live_state.collect_undelivered(reason=type(exc).__name__)
    steers = len(undelivered.get("steer") or [])
    follow_ups = len(undelivered.get("follow_up") or [])
    if not steers and not follow_ups:
        return
    detail: dict[str, Any] = {"undelivered_steers": steers, "undelivered_follow_ups": follow_ups}
    if isinstance(exc, BackendError):
        exc.detail.update(detail)
        return
    # 非 BackendError（如 SDK 的 ToolRetriesExceeded）：先挂在异常对象上，由 ``_stream``
    # wrap 成 BackendError 时透传（setattr 而非属性赋值：mypy 不允许给 BaseException 添属性）。
    with contextlib.suppress(AttributeError, TypeError):
        setattr(exc, "_backend_error_detail", detail)  # noqa: B010


def _merge_usage(acc: dict[str, int], frame: dict[str, Any] | None) -> None:
    if not frame:
        return
    for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
        acc[key] = acc.get(key, 0) + int(frame.get(key, 0) or 0)


# ── 错误分类 ──────────────────────────────────────────────────────────────


def wrap_error(exc: BaseException) -> BackendError:
    """把 Pydantic AI / OpenAI / Anthropic / HTTP 异常映射为统一的 ``BackendError``。"""
    if isinstance(exc, BackendError):
        return exc
    if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
        raise exc

    from ..services.live_sessions import SessionBusyError

    if isinstance(exc, SessionBusyError):
        return BackendError.wrap(exc, BackendErrorKind.BUSY, retryable=True)

    from pydantic_ai.exceptions import (
        ModelAuthenticationError,
        ModelConnectionError,
        ModelContextWindowExceededError,
        ModelRateLimitError,
        ModelRequestTimeout,
        ModelServerError,
        ModelUnavailableError,
    )

    if isinstance(exc, ModelContextWindowExceededError):
        return BackendError.wrap(exc, BackendErrorKind.CONTEXT_OVERFLOW)
    if isinstance(exc, ModelAuthenticationError):
        return BackendError.wrap(exc, BackendErrorKind.AUTH)
    if isinstance(exc, ModelRateLimitError):
        return BackendError.wrap(exc, BackendErrorKind.RATE_LIMITED, retryable=True)
    if isinstance(exc, (ModelConnectionError, ModelRequestTimeout, ModelUnavailableError, ModelServerError)):
        return BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE, retryable=True)

    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        if status_code in (401, 403):
            return BackendError.wrap(exc, BackendErrorKind.AUTH)
        if status_code == 429:
            return BackendError.wrap(exc, BackendErrorKind.RATE_LIMITED, retryable=True)
        if status_code in (502, 503, 504):
            return BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE, retryable=True)

    cls_name = type(exc).__name__
    if cls_name in ("APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout", "ReadTimeout"):
        return BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE, retryable=True)
    if cls_name in ("AuthenticationError", "PermissionDeniedError"):
        return BackendError.wrap(exc, BackendErrorKind.AUTH)
    if cls_name == "RateLimitError":
        return BackendError.wrap(exc, BackendErrorKind.RATE_LIMITED, retryable=True)
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE, retryable=True)

    text = (str(exc) or cls_name).lower()
    if "api key" in text or "401" in text or "403" in text or "unauthorized" in text or "authentication" in text:
        return BackendError.wrap(exc, BackendErrorKind.AUTH)
    if "429" in text or "rate limit" in text or "retry-after" in text:
        return BackendError.wrap(exc, BackendErrorKind.RATE_LIMITED, retryable=True)
    if (
        ("context" in text and ("window" in text or "length" in text or "overflow" in text or "maximum" in text))
        or "prompt is too long" in text
        or "input is too long" in text
        or "too many tokens" in text
        or "token limit" in text
    ):
        return BackendError.wrap(exc, BackendErrorKind.CONTEXT_OVERFLOW)
    return BackendError.wrap(exc, BackendErrorKind.UNKNOWN)


# ── 后端主体 ──────────────────────────────────────────────────────────────


class PydanticAiBackend:
    """Pydantic AI v2 全满血原生后端。"""

    kind = KIND
    _results: dict[str, PydanticAiRunResult]

    def __init__(self) -> None:
        self._results = BoundedResultStore()

    @property
    def capabilities(self) -> BackendCapabilities:
        """实时反映当前环境配置（避免构造期快照与运行期 ``approval_enabled()`` 漂移）。"""
        return backend_capabilities()

    def result_for(self, run_id: str) -> PydanticAiRunResult | None:
        return self._results.get(run_id)

    def make_handle(self, ctx: RunContext, inner: Any) -> LiveBackendHandle | None:
        """把运行中状态包成 ``LiveBackendHandle``（满足 ``base.MAKE_HANDLE_METHOD`` 契约）。"""
        if not isinstance(inner, LiveRunState):
            return None
        return PydanticAiHandle(inner)

    def stream(self, ctx: RunContext) -> AsyncGenerator[StreamFrame, None]:
        return self._stream(ctx)

    async def _stream(self, ctx: RunContext) -> AsyncGenerator[StreamFrame, None]:
        import httpx
        import httpx2
        from anthropic import APIError as AnthropicAPIError
        from openai import OpenAIError
        from pydantic_ai.exceptions import AgentRunError, UserError

        from ..services.live_sessions import SessionBusyError

        handled_errors: tuple[type[BaseException], ...] = (
            AgentRunError,
            UserError,
            OpenAIError,
            AnthropicAPIError,
            httpx.HTTPError,
            httpx2.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
        )
        try:
            plan = await resolve_gateway_plan(ctx)
            plan = apply_thinking_level(plan, ctx.thinking_level)
            async with contextlib.aclosing(self._run_with_slots(ctx, plan)) as inner:
                async for frame in inner:
                    yield frame
        except (BackendError, SessionBusyError, asyncio.CancelledError, GeneratorExit):
            raise
        except handled_errors as exc:
            logger.warning("pydantic-ai 本轮失败 run=%s err=%s", ctx.run_id, type(exc).__name__, exc_info=True)
            wrapped = wrap_error(exc)
            # _drive 失败时把「已排队但未送达」的插话/追问数挂到异常上（N-R6-03）；
            # 这里透传进 BackendError.detail → SSE error 帧 detail，不改变既有错误语义。
            extra = getattr(exc, "_backend_error_detail", None)
            if isinstance(extra, dict):
                wrapped.detail.update(extra)
            raise wrapped from exc

    async def _run_with_slots(self, ctx: RunContext, plan: GatewayPlan) -> AsyncGenerator[StreamFrame, None]:
        use_bg_slots = ctx.background or getattr(ctx.session, "origin", "") == "observer"
        slots = get_background_run_slots() if use_bg_slots else get_run_slots()
        acquired = False
        acquired_now, position, waiter = slots.try_acquire_or_enqueue()
        try:
            if acquired_now:
                acquired = True
            else:
                # 真正开始排队之前立刻播报位次，让前端在等待期间显示排队进度
                yield {
                    "type": "activity",
                    "status": "queued",
                    "position": position,
                    "agent": self.kind,
                    "run_id": ctx.run_id,
                }
                logger.info("pydantic-ai 并发位排队 position=%d run=%s", position, ctx.run_id)
                if waiter is not None:
                    await slots.wait_for_slot(waiter)
                acquired = True
            async with contextlib.aclosing(self._drive(ctx, plan)) as inner:
                async for frame in inner:
                    yield frame
        finally:
            if acquired:
                slots.release()
            elif waiter is not None:
                slots.cancel_waiter(waiter)

    def _build_approval_capability(self, ctx: RunContext) -> Any:
        from pydantic_ai import DeferredToolResults, ToolDenied
        from pydantic_ai.capabilities import HandleDeferredToolCalls

        from ..services.approval import request_approval
        from ..services.approval.policy import MULTI_LANE_WRITE_REFUSAL, MULTI_LANE_WRITE_TOOLS

        async def _handle_deferred(_run_ctx: Any, requests: Any) -> Any:
            approvals: dict[str, Any] = {}
            for call in requests.approvals:
                if is_external_tool_name(call.tool_name):
                    call_args = call.args_as_dict()
                    approved, _approval_id, reason = await request_approval(
                        tool_name=call.tool_name,
                        tool_args=call_args,
                        user_id=ctx.user_id,
                        session_id=str(ctx.session.session_id),
                        run_id=ctx.run_id,
                        tool_call_id=call.tool_call_id,
                        force_ask=ctx.ask_all,
                    )
                    if approved:
                        approvals[call.tool_call_id] = True
                    else:
                        approvals[call.tool_call_id] = ToolDenied(reason or APPROVAL_REJECTED_MESSAGE)
                    continue
                short = short_name(call.tool_name)
                if ctx.multi_lane and short in MULTI_LANE_WRITE_TOOLS:
                    approvals[call.tool_call_id] = ToolDenied(MULTI_LANE_WRITE_REFUSAL)
                    continue
                call_args = call.args_as_dict()
                approved, _approval_id, reason = await request_approval(
                    tool_name=full_name(short),
                    tool_args=call_args,
                    user_id=ctx.user_id,
                    session_id=str(ctx.session.session_id),
                    run_id=ctx.run_id,
                    tool_call_id=call.tool_call_id,
                    force_ask=ctx.ask_all or short == BRIEF_TOOL,
                )
                if approved:
                    approvals[call.tool_call_id] = True
                else:
                    approvals[call.tool_call_id] = ToolDenied(reason or APPROVAL_REJECTED_MESSAGE)
            return DeferredToolResults(approvals=approvals)

        return HandleDeferredToolCalls(_handle_deferred)

    def _build_summary_model(self, plan: GatewayPlan, *, http_client: Any) -> tuple[Any, Any]:
        """构造用于上下文压缩的摘要模型（经 ``gateway_profile`` 显式关闭思考，兼容 OpenAI / Anthropic 协议）。"""
        return build_model(non_thinking_candidate(plan.primary), http_client=http_client)

    async def compact(
        self,
        session: Any,
        *,
        user_id: int | None = None,
        api_key: str | None = None,
    ) -> tuple[bool, int | None, int | None]:
        """手动压缩会话上下文（供 ``compact_service.compact_session`` 调用）。"""
        import httpx2

        del user_id
        model_hint = str(getattr(session, "llm_model", "") or "").strip() or None
        plan = await resolve_gateway_plan_for_model(model_hint, api_key=api_key)
        llm_http = httpx2.AsyncClient(trust_env=False, timeout=httpx2.Timeout(plan.timeout_seconds))
        summary_client: Any = None
        try:
            summary_model, summary_client = self._build_summary_model(plan, http_client=llm_http)
            return await compact_session_now(session=session, summary_model=summary_model)
        finally:
            if summary_client is not None:
                with contextlib.suppress(OSError, RuntimeError):
                    await summary_client.close()
            await llm_http.aclose()

    async def _drive(self, ctx: RunContext, plan: GatewayPlan) -> AsyncGenerator[StreamFrame, None]:
        os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

        import httpx2
        from mcp.shared.exceptions import MCPError
        from pydantic_ai import Agent, CancellationToken, UsageLimits
        from pydantic_ai.capabilities import ToolSearch

        from ..services.chat import env as chat_env
        from ..services.live_sessions import get_live_registry, register_live_route, unregister_live_route

        llm_http = httpx2.AsyncClient(trust_env=False, timeout=httpx2.Timeout(plan.timeout_seconds))
        clients_to_close: list[Any] = []
        mcp_surface: PreparedMcpSurface | None = None
        external_mcp = PreparedExternalMcp()
        mcp_broken = False
        sink = _EventSink(ctx, self.kind)
        gauge = ContextGauge()
        live_state = LiveRunState(
            run_id=ctx.run_id,
            cancel_token=CancellationToken(),
            steer_queue=asyncio.Queue(),
            follow_up_queue=asyncio.Queue(),
        )
        handle = self.make_handle(ctx, live_state)
        session_id = str(ctx.session.session_id)
        registered_live = False
        registered_route = False
        try:
            primary_model, fallback_cap, model_clients = build_model_and_fallback(plan, http_client=llm_http)
            clients_to_close.extend(model_clients)
            summary_model, summary_client = self._build_summary_model(plan, http_client=llm_http)
            clients_to_close.append(summary_client)

            approval_on = self.capabilities.approval or ctx.ask_all
            mcp_surface = await acquire_mcp_surface(ctx, approval_on=approval_on)
            external_mcp = await acquire_external_mcp_surfaces(ctx, approval_on=approval_on)
            toolsets = ([mcp_surface.toolset] if mcp_surface is not None else []) + list(external_mcp.toolsets)
            instructions_text = await build_system_prompt(ctx)
            # 工具成本在 before_model_request 按 SDK 准备后的实际定义逐步更新。
            workspace = TurnWorkspace(ctx, sink.push)
            instructions_text += await workspace.prepare()
            local_tools: list[Any] = []
            if mcp_surface and not ctx.isolated and not ctx.tool_selection and ctx.system_prompt is None:
                from pydantic_ai import Tool

                if not ctx.tool_exclude or "check_evidence" not in ctx.tool_exclude:
                    local_tools.append(Tool(workspace.check_evidence, requires_approval=ctx.ask_all))
                    instructions_text += (
                        "\n引用关键原文时先用 check_evidence(cite_no, quote) 逐字核对；该工具不判断法律适用。"
                    )
                if (
                    approval_on
                    and ctx.user_id
                    and not ctx.observe_only
                    and not ctx.multi_lane
                    and (not ctx.background or getattr(ctx.session, "origin", "") == "task")
                    and not ctx.tool_exclude
                ):
                    local_tools.append(Tool(workspace.create_review_draft, name=BRIEF_TOOL, requires_approval=True))
                    instructions_text += (
                        "\n律师明确要求导出庭审提纲、合同审查意见、法律研究备忘或证据梳理时，"
                        "使用 create_review_draft 生成待复核 Word。每项引文必须来自本轮资料；"
                        "未核实的只放 pending。禁止无依据编造、未经要求生成或自动外发。"
                    )
            gauge.baseline_tokens = estimate_text_tokens(instructions_text)

            from pydantic_ai.capabilities import AbstractCapability, RetryOnModelErrors
            from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

            step_usage: dict[str, int] = {
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
            }

            class _StepUsageTracker(AbstractCapability[Any]):
                """每完成一次上游模型请求立刻累记真实 usage，确保中途报错/中止也不丢成本台账。"""

                async def after_model_request(self, _ctx: Any, *, request_context: Any, response: Any) -> Any:
                    del request_context
                    _merge_usage(step_usage, _usage_frame(getattr(response, "usage", None)))
                    return response

            capabilities: list[Any] = [
                _StepUsageTracker(),
                build_steer_capability(live_state),
                build_compaction_capability(
                    summary_model=summary_model,
                    sink=sink,
                    gauge=gauge,
                    session=ctx.session,
                    isolated=ctx.isolated,
                    model_name=plan.reported_model(),
                ),
            ]
            if fallback_cap is not None:
                capabilities.append(fallback_cap)
            else:
                # 单 Key 且无 fallback_models 时，挂 SDK 原生退避重试抵御瞬时断链/503
                capabilities.append(RetryOnModelErrors(max_attempts=3, initial_delay=0.5, max_delay=4.0))
            if (mcp_surface is not None and mcp_surface.use_tool_search) or external_mcp.has_deferred:
                capabilities.append(
                    ToolSearch(
                        strategy=search_legal_tools,
                        max_results=TOOL_SEARCH_MAX_RESULTS,
                        tool_description=(
                            "在法穿系统的全量专项法律工具及已配置的外部 MCP 工具中按中英文关键词检索并加载所需工具"
                            "（例如域外法、东盟法、诉讼费、工商查询、文书模板、法规检索或外部知识库/协同工具等）。"
                        ),
                        parameter_description="中英文关键词列表（如 ['东盟', '域外法', 'asean'] 或 ['诉讼费']）。",
                    )
                )
            if (mcp_surface is not None or bool(external_mcp.toolsets)) and approval_on:
                capabilities.append(self._build_approval_capability(ctx))

            agent: Agent[TurnWorkspace, str] = Agent(
                primary_model,
                deps_type=TurnWorkspace,
                tools=local_tools,
                instructions=instructions_text,
                toolsets=toolsets,
                capabilities=capabilities,
            )

            clean_prompt, message_history = await load_session_history(
                session=ctx.session,
                raw_prompt=ctx.prompt,
                isolated=ctx.isolated,
            )
            request_limit = ctx.max_turns if ctx.max_turns is not None else max_requests()
            usage_limits = UsageLimits(request_limit=request_limit)

            # 隔离运行（综合裁判）与多栏并答（multi_lane=True，与其它后端共享同一 session_id）
            # 均不抢注单槽 live_registry，避免与并行栏互撞 SessionBusyError（对齐 opencode_backend）。
            if handle is not None and not ctx.isolated and not ctx.multi_lane:
                await get_live_registry().register(session_id, handle)
                registered_live = True
                register_live_route(session_id, chat_env._worker_id())
                registered_route = True

            total_usage: dict[str, int] = {
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
            }
            first_prompt: str | list[Any] = await build_user_prompt(
                clean_prompt,
                session=ctx.session,
                user_id=ctx.user_id,
                isolated=ctx.isolated,
            )
            next_prompt: str | list[Any] | None = first_prompt
            current_history = list(message_history)
            while next_prompt is not None:
                for key in step_usage:
                    step_usage[key] = 0
                partial_deltas: list[str] = []
                prompt_text_for_est = next_prompt if isinstance(next_prompt, str) else clean_prompt
                attempt_input_est = (
                    gauge.baseline_tokens
                    + estimate_messages_tokens(current_history)
                    + estimate_text_tokens(prompt_text_for_est)
                )
                live_state.run_task = asyncio.create_task(
                    self._consume_stream(
                        agent,
                        next_prompt,
                        current_history,
                        sink,
                        usage_limits,
                        live_state.cancel_token,
                        workspace,
                    ),
                    name=f"pydantic-ai:{ctx.run_id}",
                )
                async with contextlib.aclosing(
                    self._merge(
                        live_state.run_task,
                        sink,
                        route_session_id=session_id if registered_route else "",
                    )
                ) as merged:
                    async for frame in merged:
                        if frame is not None and frame.get("type") == "delta":
                            piece = frame.get("content")
                            if isinstance(piece, str) and piece:
                                partial_deltas.append(piece)
                        yield frame
                try:
                    run_usage, all_messages = await live_state.run_task
                except BaseException as exc:
                    if isinstance(exc, GeneratorExit):
                        raise
                    # 报错或用户 abort：把已完成步的真实 usage + 断流步估算补发给成本台账，
                    # 并把已流出的半截正文写入会话历史（便于下一轮「继续」承接上下文）。
                    partial_usage = dict(total_usage)
                    _merge_usage(partial_usage, step_usage)
                    partial_text = "".join(partial_deltas).strip()
                    if partial_text and not any(step_usage.values()):
                        est_in = max(1, attempt_input_est)
                        est_out = max(1, estimate_text_tokens(partial_text))
                        partial_usage["input_tokens"] += est_in
                        partial_usage["output_tokens"] += est_out
                        logger.info(
                            "pydantic-ai 断流/中止补发估算 usage（非网关精确账单）run=%s est_in=%d est_out=%d",
                            ctx.run_id,
                            est_in,
                            est_out,
                        )
                    if any(partial_usage.values()):
                        yield {"type": "usage", **partial_usage, "agent": self.kind, "run_id": ctx.run_id}
                    if partial_text and not ctx.isolated:
                        interrupted_history = [
                            *current_history,
                            ModelRequest(parts=[UserPromptPart(content=prompt_text_for_est)]),
                            ModelResponse(parts=[TextPart(content=f"{partial_text}\n\n[本轮输出因中断未完成]")]),
                        ]
                        save_session_history(session=ctx.session, messages=interrupted_history, isolated=False)
                    raise
                if all_messages:
                    current_history = all_messages
                    save_session_history(session=ctx.session, messages=all_messages, isolated=ctx.isolated)
                uframe = _usage_frame(run_usage)
                _merge_usage(total_usage, uframe)
                live_state.input_tokens = total_usage["input_tokens"]
                live_state.output_tokens = total_usage["output_tokens"]
                live_state.cache_read_tokens = total_usage["cache_read_tokens"]
                live_state.cache_write_tokens = total_usage["cache_write_tokens"]
                live_state.context_used = gauge.context_used
                live_state.context_total = gauge.context_total
                if live_state.aborted:
                    if any(total_usage.values()):
                        yield {"type": "usage", **total_usage, "agent": self.kind, "run_id": ctx.run_id}
                    raise asyncio.CancelledError("pydantic-ai run aborted")
                next_prompt = live_state.pop_follow_up()

            if any(total_usage.values()):
                yield {"type": "usage", **total_usage, "agent": self.kind, "run_id": ctx.run_id}
            self._results[ctx.run_id] = PydanticAiRunResult(
                model=plan.reported_model(),
                context_used=gauge.context_used or None,
                context_total=gauge.context_total if gauge.context_used else None,
            )
        except MCPError as exc:
            # 仅 MCP 传输/协议故障才摘除本地 MCP 热连接；上游 LLM 网关超时绝不连坐本地 MCP 池
            mcp_broken = True
            _record_undelivered(live_state, exc)
            raise
        except BaseException as exc:
            # N-R6-03：主 run 抛错（如 ToolRetriesExceeded）/ 中止 / 断流时，队列随
            # LiveRunState 销毁——先 drain 并留 warning，把条数带进错误帧 detail，
            # 不再静默丢。GeneratorExit 上只做同步操作，绝不 yield/await。
            _record_undelivered(live_state, exc)
            raise
        finally:
            if registered_route:
                unregister_live_route(session_id)
            if registered_live and handle is not None:
                with contextlib.suppress(RuntimeError):
                    await get_live_registry().unregister(session_id, handle)
            live_state.cancel_token.cancel()
            if live_state.run_task is not None and not live_state.run_task.done():
                live_state.run_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, RuntimeError):
                    await live_state.run_task
            await external_mcp.aclose()
            await release_mcp_surface(mcp_surface, broken=mcp_broken)
            for client in clients_to_close:
                with contextlib.suppress(OSError, RuntimeError):
                    await client.close()
            await llm_http.aclose()

    @staticmethod
    async def _consume_stream(
        agent: Any,
        prompt: str | list[Any],
        message_history: list[Any],
        sink: _EventSink,
        usage_limits: Any,
        cancel_token: Any,
        workspace: TurnWorkspace,
    ) -> tuple[Any, list[Any]]:
        """消费 ``run_stream_events``，推帧入队并返回 ``(RunUsage, all_messages)``。"""
        async with agent.run_stream_events(
            prompt,
            message_history=message_history or None,
            usage_limits=usage_limits,
            cancellation_token=cancel_token,
            deps=workspace,
        ) as events:
            async for event in events:
                for frame in _translate_event(event):
                    sink.push(frame)
            result = events.result
            if result is None:
                return None, []
            if isinstance(result.output, str):
                workspace.review_answer(result.output)
            return result.usage, list(result.all_messages())

    async def _merge(
        self,
        run_task: asyncio.Task[Any],
        sink: _EventSink,
        *,
        route_session_id: str = "",
    ) -> AsyncGenerator[StreamFrame, None]:
        """合流事件队列与后台任务；每 0.2s 无事件时 ``yield None`` 让编排层排空审批总线并按需续期跨 worker 路由。"""
        from ..services.chat import env as chat_env
        from ..services.live_sessions import register_live_route

        getter: asyncio.Task[dict[str, Any]] | None = None
        route_refresh_at = time.monotonic() + 60.0 if route_session_id else float("inf")
        try:
            while True:
                if route_session_id and time.monotonic() >= route_refresh_at:
                    register_live_route(route_session_id, chat_env._worker_id())
                    route_refresh_at = time.monotonic() + 60.0
                for frame in sink.drain_nowait():
                    yield frame
                if run_task.done():
                    for frame in sink.drain_nowait():
                        yield frame
                    break
                if getter is None:
                    getter = asyncio.ensure_future(sink.queue.get())
                done, _pending = await asyncio.wait({getter}, timeout=TICK_TIMEOUT_SECONDS)
                if not done:
                    yield None
                    continue
                frame = getter.result()
                getter = None
                yield frame
        finally:
            if getter is not None:
                getter.cancel()


# 向后兼容别名（单测与内部调用方）
_tool_allowed = tool_allowed
_parse_patterns = parse_patterns
_short_name = short_name
_full_name = full_name

__all__ = [
    "APPROVAL_ENV",
    "APPROVAL_REJECTED_MESSAGE",
    "BLOCKED_TOOL_NAMES",
    "DEFAULT_LLM_TIMEOUT_SECONDS",
    "DEFAULT_MAX_REQUESTS",
    "DEFAULT_MAX_RUNS",
    "KIND",
    "MAX_RUNS_ENV",
    "MAX_TOOL_RESULT_CHARS_ENV",
    "PydanticAiBackend",
    "REQUEST_LIMIT_ENV",
    "PydanticAiHandle",
    "PydanticAiRunResult",
    "TOOL_SEARCH_ENV",
    "TOOL_TIER_ENV",
    "apply_thinking_level",
    "approval_enabled",
    "backend_capabilities",
    "guard_tool_result",
    "guard_tool_text",
    "is_available",
    "is_direct_tool",
    "max_requests",
    "max_runs",
    "thinking_extra",
    "tool_search_enabled",
    "tool_tier",
    "wrap_error",
]
