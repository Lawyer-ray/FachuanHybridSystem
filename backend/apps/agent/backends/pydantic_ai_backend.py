"""pydantic-ai 后端：把「Pydantic AI v2 ``Agent.run_stream_events``」接成 ``AgentBackend``。

纯 Python 进程内运行时（基于 ``pydantic-ai==2.77.0`` 完整版），与外部 CLI 子进程
后端（pi / opencode / codex / qoder / antigravity / cline）互补：

## 本模块管什么

1. **统一网关（``LLMProvider``）**：base_url / key / 模型 / 思考开关全部来自数据库
   ``LLMProvider``（``gateway_cache.get_gateway_settings`` +
   ``resolve_gateway_target`` + ``apps.core.llm.gateway_profile``）。直连
   ``AsyncOpenAI(http_client=httpx.AsyncClient(trust_env=False), max_retries=0)``，
   无需 loopback 反向代理即可绕开系统代理直连内网网关，也不会被 SDK 内置重试卡死
   Key 轮转。
2. **共享 MCP（``:8011/mcp``）**：通过 ``MCPToolset``（streamable-http + 自定义
   Header 透传律师 token / session / tier）接入全量业务工具，并经 ``FilteredToolset``
   统一执行 ``BLOCKED_TOOL_NAMES``、``ctx.tool_exclude``、``ctx.tool_selection``
   与多栏写工具摘除；可选开启 ``ToolSearch`` + ``defer_loading``（``full`` 档按需检索）。
3. **参数级四级审批**：通过 ``ApprovalRequiredToolset`` + ``HandleDeferredToolCalls``
   在工具执行前挂起等待 ``services/approval`` 判定（拿得到完整工具名与完整入参），
   拒绝时用 ``ToolDenied`` 把文案回流模型继续作答，多栏写类工具直接拒写不弹卡。
4. **事件翻译与零遥测**：``PartStartEvent`` / ``PartDeltaEvent``（含
   ``reasoning_content`` 思考块）/ ``FunctionToolCallEvent`` / ``FunctionToolResultEvent``
   → ``sse_types.py`` 契约事件；默认不启用 Logfire/OTel 上报，且禁用启动 banner。

**不接管**（留在编排层 ``services/chat/stream.py``）：铸造用户凭证、写
``AgentMessage`` / ``AgentRun``、发 ``meta`` / ``done``、订阅事件总线。

## 能力声明是事实，不是愿望

- ``streaming=True``：``PartStartEvent`` / ``PartDeltaEvent`` 逐块产出 ``delta`` /
  ``thinking``（支持 vLLM / Kimi / DeepSeek 的 ``reasoning_content``）。
- ``tool_calls=True``：``FunctionToolCallEvent`` / ``FunctionToolResultEvent`` 完整对账。
- ``approval``：与 :func:`approval_enabled` 同源，默认 ``True``；关闭时既不包审批
  toolset 也不声明能力。
- ``compaction=False``：每轮无状态隔离（零落盘），历史由编排层渲染进 ``ctx.prompt``。
- ``steer=False``：无运行中插话通道（支持取消停止 ``CancellationToken``）。
- ``concurrent_in_session=True``：每次 ``stream()`` 独立构造客户端与 Agent，无进程级
  会话状态共享。
- ``skill_delivery=SkillDelivery.PROMPT``：技能索引块拼入 ``instructions``（遵守
  ``isolated`` 与 ``skill_block_override`` 不变量门禁），且默认零内置文件/shell 工具。
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import importlib.util
import json
import logging
import os
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError

from .base import BackendCapabilities, BackendError, BackendErrorKind, RunContext, SkillDelivery, StreamFrame
from .gateway_cache import get_gateway_settings, resolve_gateway_target
from .result_store import BoundedResultStore
from .toolface import (
    SERVER_NAME,
    SESSION_HEADER,
    TIER_FULL,
    TIER_LITE,
    TOOL_TIER_HEADER,
    TOOL_TIMEOUT_SECONDS,
    endpoint_from_env,
    port_open,
    shared_enabled,
    tool_prefix,
)

logger = logging.getLogger(__name__)

#: 后端标识。进事件流的 ``agent`` 字段与 ``AgentRun`` 归因，改名等于历史数据对不上。
KIND = "pydantic-ai"

#: 审批闸门开关（默认开）。关掉时 ``approval`` 能力声明同步为 ``False``。
APPROVAL_ENV = "FACHUAN_PYDANTIC_AI_APPROVAL"

#: 工具面档位（``lite`` / ``full``）。默认 ``lite``（61 个常用直连工具，~1.5 万 token）；
#: 设为 ``full`` 时建议同时开 ``FACHUAN_PYDANTIC_AI_TOOL_SEARCH=1`` 按需检索。
TOOL_TIER_ENV = "FACHUAN_PYDANTIC_AI_TOOL_TIER"

#: 是否对 MCP 工具启用 Pydantic AI v2 内置 ``ToolSearch`` + ``defer_loading``。
#: 默认关（``lite`` 档直接暴露全部 schema 最稳）；``full`` 档（~448 工具）可开启以压低 prefill。
TOOL_SEARCH_ENV = "FACHUAN_PYDANTIC_AI_TOOL_SEARCH"

#: 默认单轮最大模型请求数（未指定 ``ctx.max_turns`` 时的防失控上限）。
DEFAULT_MAX_REQUESTS = 24

#: 等事件队列的 tick 上限（秒）。超时 ``yield None`` 让编排层排空审批事件总线，
#: 否则高危工具在 ``HandleDeferredToolCalls`` 里等审批时前端永远收不到审批卡。
TICK_TIMEOUT_SECONDS = 0.2

#: 明确危险、不交给模型的 MCP 工具（短名，与 ``antigravity_backend`` / ``claude_agent_backend`` 同口径）。
BLOCKED_TOOL_NAMES: tuple[str, ...] = ("delete_case",)

#: 审批拒绝后回流给模型的文案（模型据此换只读方案，不直接中止整轮）。
APPROVAL_REJECTED_MESSAGE = "律师未批准该操作（已拒绝），请换一个只读方案或告知用户需要人工处理。"

#: 网关默认请求超时（秒）。流式长回复下给足余量，避免长思考中断。
DEFAULT_LLM_TIMEOUT_SECONDS = 300.0


@dataclass(frozen=True)
class PydanticAiRunResult:
    """一轮跑完后交回编排层的收尾事实（与 ``AntigravityRunResult`` 同构）。"""

    model: str | None
    context_used: int | None = None
    context_total: int | None = None


@dataclass(frozen=True)
class ResolvedTarget:
    """本轮网关解析快照（``LLMProvider`` → 直连 ``AsyncOpenAI``）。"""

    base_url: str
    api_key: str
    model: str
    thinking_wire: dict[str, Any]
    thinking_enabled: bool


# ── 可用性与配置开关 ──────────────────────────────────────────────────────


def is_available() -> bool:
    """探测 ``pydantic_ai`` 是否已安装（纯 ``find_spec``，不 import、不起进程）。"""
    return importlib.util.find_spec("pydantic_ai") is not None


def approval_enabled() -> bool:
    """审批闸门是否启用（默认开）。"""
    raw = os.environ.get(APPROVAL_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def tool_tier() -> str:
    """本轮 MCP 请求头里的工具面档位（``lite`` / ``full``）。非法值回落 ``lite``。"""
    raw = os.environ.get(TOOL_TIER_ENV, TIER_LITE).strip().lower()
    return TIER_FULL if raw == TIER_FULL else TIER_LITE


def tool_search_enabled() -> bool:
    """是否开启 Pydantic AI v2 内置 ``ToolSearch`` 按需工具发现（默认关）。"""
    raw = os.environ.get(TOOL_SEARCH_ENV, "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def backend_capabilities() -> BackendCapabilities:
    """后端静态能力声明（``approval`` 与开关同源，``skill_delivery`` 实事求是）。"""
    return BackendCapabilities(
        streaming=True,
        tool_calls=True,
        approval=approval_enabled(),
        compaction=False,
        steer=False,
        concurrent_in_session=True,
        # 技能索引块直接拼进 ``instructions``（见 ``_system_prompt_text``），
        # 且本后端零内置文件/shell 工具，安全边界闭环。
        skill_delivery=SkillDelivery.PROMPT,
    )


def thinking_extra(settings: Any, model: str) -> tuple[dict[str, Any], bool]:
    """按唯一权威 ``gateway_profile`` 计算本轮思考请求字段与是否开启思考。

    直接消费 :func:`apps.core.llm.gateway_profile.resolve_thinking` 与
    :func:`apps.core.llm.gateway_profile.wire_fields`：

    - 非推理模型：返回 ``({}, False)``（不下发未知字段，防 400）；
    - 推理模型 + 平台开思考：返回 ``(wire_fields(directives), True)``；
    - 推理模型 + 平台关思考：返回 ``(wire_fields(directives), False)``
      （显式下发关闭字段——实测省略开关时 vLLM/Kimi 仍默认思考）。
    """
    from apps.core.llm.gateway_profile import resolve_thinking, wire_fields

    if settings is None:
        return {}, False
    directives = resolve_thinking(model, enable_thinking=bool(getattr(settings, "enable_thinking", False)))
    return wire_fields(directives), directives.enabled


# ── 系统提示与技能注入 ───────────────────────────────────────────────────


def _skill_block(ctx: RunContext) -> str | None:
    """本轮要拼进系统提示的技能索引块（遵守 ``isolated`` 与 ``override`` 门禁）。"""
    return (
        ctx.skill_block_override
        if ctx.skill_block_override is not None
        else (None if ctx.isolated else ctx.skill_block)
    )


def _instructions(ctx: RunContext) -> str:
    """默认法务系统提示（零内置代码/shell 能力声明）。"""
    return (
        "你是「法穿」法律事务管理系统里的律师助理。"
        "统一使用简体中文回答，结论先行，引用法条时给出法律名称与条款号。"
        "涉及案件、合同、当事人、期限、金额等事实时，必须先用可用的业务工具查询后再回答，"
        "不要凭记忆编造；工具查不到就如实说明，并给出下一步建议。"
        "不要假装具备读写本机文件或执行终端命令的能力——你的全部能力来自系统提供的业务工具。"
        f"本轮会话：{ctx.session.session_id}"
    )


def _system_prompt_text(ctx: RunContext) -> str:
    """本轮交给 Agent 的 ``instructions`` 全文（支持 ``ctx.system_prompt`` 全量替换）。"""
    base = ctx.system_prompt if ctx.system_prompt is not None else _instructions(ctx)
    block = _skill_block(ctx)
    return f"{base}\n\n{block}" if block else base


# ── 工具面过滤与审批判定 ─────────────────────────────────────────────────


def _short_name(tool_name: str) -> str:
    """剥掉可选的 ``mcp__fachuan__`` 前缀，得到业务短名。"""
    prefix = tool_prefix(SERVER_NAME)
    if tool_name.startswith(prefix):
        return tool_name[len(prefix) :]
    return tool_name


def _full_name(tool_name: str) -> str:
    """补齐 ``mcp__fachuan__`` 前缀，供 ``services/approval`` 四级分级使用。"""
    prefix = tool_prefix(SERVER_NAME)
    if tool_name.startswith(prefix):
        return tool_name
    return f"{prefix}{tool_name}"


def _parse_patterns(raw: str | None) -> tuple[str, ...]:
    """解析逗号分隔的工具白名单模式（兼容 ``mcp__fachuan__get_*`` 与 ``get_*``）。"""
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _matches_any(short: str, full: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatchcase(short, pattern) or fnmatch.fnmatchcase(full, pattern):
            return True
    return False


def _tool_allowed(
    tool_name: str,
    *,
    selection: tuple[str, ...],
    excluded: frozenset[str],
    multi_lane: bool,
    multi_lane_writes: frozenset[str],
) -> bool:
    """判断单个 MCP 工具是否允许进入本轮工具面。"""
    short = _short_name(tool_name)
    full = _full_name(short)
    if short in BLOCKED_TOOL_NAMES or full in BLOCKED_TOOL_NAMES:
        return False
    if short in excluded or full in excluded:
        return False
    if multi_lane and short in multi_lane_writes:
        return False
    if selection and not _matches_any(short, full, selection):
        return False
    return True


def _serialize_args(args: Any) -> str | None:
    """把工具入参规范化为 ``ToolCallEvent.arguments``。"""
    if args is None or args == {} or args == "":
        return None
    if isinstance(args, str):
        return args
    try:
        return json.dumps(args, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(args)


def _result_text(value: Any) -> str | None:
    """把 ``ToolReturnPart.content`` / ``RetryPromptPart.content`` 规范化为字符串。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


# ── 事件翻译与用量归一化 ─────────────────────────────────────────────────


class _EventSink:
    """后台运行任务 → 外层流式生成器的有界队列（支持 0.2s tick 让位排空审批总线）。"""

    MAXSIZE = 256

    def __init__(self, ctx: RunContext, kind: str) -> None:
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self.MAXSIZE)
        self._ctx = ctx
        self._kind = kind
        self._dropped = 0

    def push(self, frame: dict[str, Any]) -> None:
        tagged = {**frame, "agent": self._kind, "run_id": self._ctx.run_id}
        try:
            self.queue.put_nowait(tagged)
        except asyncio.QueueFull:
            self._dropped += 1
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
                self.queue.put_nowait(tagged)
            if self._dropped == 1 or self._dropped % 50 == 0:
                logger.warning(
                    "pydantic-ai 事件队列满（已丢 %d 条，队列上限 %d）：run=%s",
                    self._dropped,
                    self.MAXSIZE,
                    self._ctx.run_id,
                )

    def drain_nowait(self) -> list[dict[str, Any]]:
        frames: list[dict[str, Any]] = []
        while True:
            try:
                frames.append(self.queue.get_nowait())
            except asyncio.QueueEmpty:
                return frames


def _translate_event(event: Any) -> list[dict[str, Any]]:
    """把 Pydantic AI v2 ``AgentStreamEvent`` 翻译为 ``sse_types.py`` 契约事件列表。

    仅按 ``event_kind`` / ``part_kind`` / ``part_delta_kind`` 与结构属性分发，
    不依赖顶层 import ``pydantic_ai``，便于离线单测覆盖全部事件形状。
    """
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
        name = _short_name(str(getattr(part, "tool_name", "") or ""))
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
        name = _short_name(str(getattr(part, "tool_name", "") or ""))
        call_id = str(getattr(part, "tool_call_id", "") or "")
        part_kind = getattr(part, "part_kind", "")
        content = getattr(part, "content", None)
        if part_kind == "retry-prompt":
            is_error = True
        else:
            outcome = getattr(part, "outcome", "success")
            is_error = outcome != "success"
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
    """``RunUsage`` → ``sse_types.UsageEvent``。

    OpenAI 协议的 ``input_tokens``（``prompt_tokens``）包含 ``cache_read_tokens``，
    而本仓库编排层把 ``input_tokens`` 与 ``cache_read_tokens`` 分开记账，所以扣除缓存
    命中部分（下限 0，与 ``antigravity_backend._usage_frame`` 同口径）。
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
        "input_tokens": max(0, raw_input - cache_read),
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
    }


# ── 错误分类 ──────────────────────────────────────────────────────────────


def wrap_error(exc: BaseException) -> BackendError:
    """把 Pydantic AI / OpenAI / HTTP 异常映射为统一的 ``BackendError``。"""
    if isinstance(exc, BackendError):
        return exc
    if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
        raise exc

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
    if "context" in text and ("window" in text or "length" in text or "overflow" in text or "maximum" in text):
        return BackendError.wrap(exc, BackendErrorKind.CONTEXT_OVERFLOW)
    return BackendError.wrap(exc, BackendErrorKind.UNKNOWN)


# ── 后端主体 ──────────────────────────────────────────────────────────────


class PydanticAiBackend:
    """Pydantic AI v2 原生后端（每次 ``stream()`` 独立构造客户端与 Agent，零落盘）。"""

    kind = KIND
    capabilities: BackendCapabilities
    _results: dict[str, PydanticAiRunResult]

    def __init__(self) -> None:
        self.capabilities = backend_capabilities()
        self._results = BoundedResultStore()

    def result_for(self, run_id: str) -> PydanticAiRunResult | None:
        """取某一轮的收尾事实；未跑过 / 本轮异常时为 ``None``。"""
        return self._results.get(run_id)

    def stream(self, ctx: RunContext) -> AsyncGenerator[StreamFrame, None]:
        """跑一轮，产出一轮全部 SSE 事件（不发 ``done``，由编排层收尾）。"""
        return self._stream(ctx)

    async def _stream(self, ctx: RunContext) -> AsyncGenerator[StreamFrame, None]:
        import httpx
        import httpx2
        from openai import OpenAIError
        from pydantic_ai.exceptions import AgentRunError, UserError

        handled_errors: tuple[type[BaseException], ...] = (
            AgentRunError,
            UserError,
            OpenAIError,
            httpx.HTTPError,
            httpx2.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
        )
        try:
            target = await self._resolve_target(ctx)
            async for frame in self._drive(ctx, target):
                yield frame
        except (BackendError, asyncio.CancelledError, GeneratorExit):
            raise
        except handled_errors as exc:
            logger.warning("pydantic-ai 本轮失败 run=%s err=%s", ctx.run_id, type(exc).__name__, exc_info=True)
            raise wrap_error(exc) from exc

    async def _resolve_target(self, ctx: RunContext) -> ResolvedTarget:
        """从 ``LLMProvider`` 缓存解析本轮 ``(base_url, api_key, model, thinking)``。"""
        try:
            settings = await sync_to_async(get_gateway_settings, thread_sensitive=True)(ctx.model)
        except (DatabaseError, ImproperlyConfigured, RuntimeError) as exc:
            raise BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE) from exc
        resolved = resolve_gateway_target(settings, ctx.model, api_key=ctx.api_key)
        if resolved is None:
            raise BackendError(
                BackendErrorKind.UNAVAILABLE,
                "未配置可用的 AI 平台（base_url / api_key / 模型），pydantic-ai 无法启动；请联系管理员",
            )
        wire, enabled = thinking_extra(settings, resolved.model)
        return ResolvedTarget(
            base_url=resolved.base_url,
            api_key=resolved.api_key,
            model=resolved.model,
            thinking_wire=wire,
            thinking_enabled=enabled,
        )

    def _build_mcp_toolset(self, ctx: RunContext) -> tuple[Any | None, Any | None]:
        """构造共享 MCP 工具集与对应 ``httpx2.AsyncClient``；不可连时降级为无工具。

        ``MCPToolset`` 要求 ``headers`` 与 ``http_client`` 二选一，因此把律师身份头、
        会话头、工具面档位头统一放进 ``trust_env=False`` 的 ``http_client`` 中，既绕过
        宿主机代理又透传全部自定义 Header。
        """
        token = (ctx.user_token or "").strip()
        if not token:
            logger.warning("pydantic-ai 本轮没有律师 token，无法接入法穿 MCP 工具（无工具但可对话）")
            return None, None
        if not shared_enabled():
            logger.warning("共享 MCP 已禁用（FACHUAN_MCP_SHARED=0），pydantic-ai 本轮无业务工具")
            return None, None
        endpoint = endpoint_from_env()
        if not port_open(endpoint.host, endpoint.port):
            logger.warning("共享 MCP %s 不可连，pydantic-ai 本轮无业务工具", endpoint.url)
            return None, None

        import httpx2
        from pydantic_ai.mcp import MCPToolset

        from ..services.approval import RiskLevel, classify_risk
        from ..services.approval.policy import MULTI_LANE_WRITE_TOOLS

        mcp_http = httpx2.AsyncClient(
            trust_env=False,
            timeout=httpx2.Timeout(float(TOOL_TIMEOUT_SECONDS)),
            headers={
                SESSION_HEADER: str(ctx.session.session_id),
                "Authorization": f"Bearer {token}",
                TOOL_TIER_HEADER: tool_tier(),
            },
        )
        raw_toolset: Any = MCPToolset(
            endpoint.url,
            id=SERVER_NAME,
            http_client=mcp_http,
            init_timeout=30.0,
            read_timeout=float(TOOL_TIMEOUT_SECONDS),
        )

        selection = _parse_patterns(ctx.tool_selection)
        excluded = ctx.tool_exclude or frozenset()
        toolset: Any = raw_toolset.filtered(
            lambda _run_ctx, tool_def: _tool_allowed(
                tool_def.name,
                selection=selection,
                excluded=excluded,
                multi_lane=ctx.multi_lane,
                multi_lane_writes=MULTI_LANE_WRITE_TOOLS,
            )
        )

        if tool_search_enabled():
            toolset = toolset.defer_loading()

        if approval_enabled():

            def _needs_approval(_run_ctx: Any, tool_def: Any, tool_args: dict[str, Any]) -> bool:
                short = _short_name(tool_def.name)
                if ctx.multi_lane and short in MULTI_LANE_WRITE_TOOLS:
                    return True
                full = _full_name(short)
                return classify_risk(full, tool_args) in (RiskLevel.HIGH, RiskLevel.CRITICAL)

            toolset = toolset.approval_required(_needs_approval)

        return toolset, mcp_http

    def _build_capabilities(self, ctx: RunContext, *, has_mcp: bool) -> list[Any]:
        """构造 Pydantic AI v2 capabilities（按需挂载 ``ToolSearch`` 与 ``HandleDeferredToolCalls``）。"""
        from pydantic_ai import DeferredToolResults, ToolDenied
        from pydantic_ai.capabilities import HandleDeferredToolCalls, ToolSearch

        capabilities: list[Any] = []
        if has_mcp and tool_search_enabled():
            capabilities.append(ToolSearch())

        if has_mcp and approval_enabled():
            from ..services.approval import request_approval
            from ..services.approval.policy import MULTI_LANE_WRITE_REFUSAL, MULTI_LANE_WRITE_TOOLS

            async def _handle_deferred(_run_ctx: Any, requests: Any) -> Any:
                approvals: dict[str, Any] = {}
                for call in requests.approvals:
                    short = _short_name(call.tool_name)
                    if ctx.multi_lane and short in MULTI_LANE_WRITE_TOOLS:
                        approvals[call.tool_call_id] = ToolDenied(MULTI_LANE_WRITE_REFUSAL)
                        continue
                    call_args = call.args_as_dict()
                    approved, _approval_id, reason = await request_approval(
                        tool_name=_full_name(short),
                        tool_args=call_args,
                        user_id=ctx.user_id,
                        session_id=str(ctx.session.session_id),
                        run_id=ctx.run_id,
                    )
                    if approved:
                        approvals[call.tool_call_id] = True
                    else:
                        approvals[call.tool_call_id] = ToolDenied(reason or APPROVAL_REJECTED_MESSAGE)
                return DeferredToolResults(approvals=approvals)

            capabilities.append(HandleDeferredToolCalls(_handle_deferred))

        return capabilities

    async def _drive(self, ctx: RunContext, target: ResolvedTarget) -> AsyncGenerator[StreamFrame, None]:
        """构建直连 ``LLMProvider`` 的 Agent，后台跑事件流并每 0.2s tick 让位。"""
        # 禁止启动期向 stderr 打印 Logfire 引导 banner（不改写用户显式环境变量）。
        os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

        import httpx2
        from openai import AsyncOpenAI
        from pydantic_ai import Agent, CancellationToken, UsageLimits
        from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
        from pydantic_ai.profiles.openai import OpenAIModelProfile
        from pydantic_ai.providers.openai import OpenAIProvider

        # ``trust_env=False``：内网网关与本地共享 MCP 均绕过宿主机代理（Clash 下直连
        # 内网会 502，与 antigravity_gateway / dsh_config 同口径）。
        llm_http = httpx2.AsyncClient(trust_env=False, timeout=httpx2.Timeout(DEFAULT_LLM_TIMEOUT_SECONDS))
        mcp_http: Any | None = None
        openai_client = AsyncOpenAI(
            base_url=target.base_url,
            api_key=target.api_key,
            max_retries=0,
            http_client=llm_http,
        )
        sink = _EventSink(ctx, self.kind)
        cancel_token = CancellationToken()
        run_task: asyncio.Task[Any] | None = None
        try:
            profile = OpenAIModelProfile(openai_chat_thinking_field="reasoning_content")
            model = OpenAIChatModel(
                target.model,
                provider=OpenAIProvider(openai_client=openai_client),
                profile=profile,
            )
            model_settings: OpenAIChatModelSettings = OpenAIChatModelSettings(max_retries=0)
            if target.thinking_wire:
                model_settings["extra_body"] = dict(target.thinking_wire)

            mcp_toolset, mcp_http = self._build_mcp_toolset(ctx)
            toolsets = [mcp_toolset] if mcp_toolset is not None else []
            capabilities = self._build_capabilities(ctx, has_mcp=mcp_toolset is not None)

            agent: Agent[None, str] = Agent(
                model,
                instructions=_system_prompt_text(ctx),
                model_settings=model_settings,
                toolsets=toolsets,
                capabilities=capabilities,
            )
            request_limit = ctx.max_turns if ctx.max_turns is not None else DEFAULT_MAX_REQUESTS
            usage_limits = UsageLimits(request_limit=request_limit)

            run_task = asyncio.create_task(
                self._consume_stream(agent, ctx.prompt, sink, usage_limits, cancel_token),
                name=f"pydantic-ai:{ctx.run_id}",
            )
            async for frame in self._merge(run_task, sink):
                yield frame
            usage = await run_task
            usage_event = _usage_frame(usage)
            if usage_event is not None:
                yield {**usage_event, "agent": self.kind, "run_id": ctx.run_id}
            self._results[ctx.run_id] = PydanticAiRunResult(model=target.model)
        finally:
            cancel_token.cancel()
            if run_task is not None and not run_task.done():
                run_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, RuntimeError):
                    await run_task
            await openai_client.close()
            await llm_http.aclose()
            if mcp_http is not None:
                await mcp_http.aclose()

    @staticmethod
    async def _consume_stream(
        agent: Any,
        prompt: str,
        sink: _EventSink,
        usage_limits: Any,
        cancel_token: Any,
    ) -> Any:
        """在后台任务里消费 ``run_stream_events``，把翻译后的帧推入有界队列并返回 ``RunUsage``。"""
        async with agent.run_stream_events(
            prompt,
            usage_limits=usage_limits,
            cancellation_token=cancel_token,
        ) as events:
            async for event in events:
                for frame in _translate_event(event):
                    sink.push(frame)
            result = events.result
            return result.usage if result is not None else None

    async def _merge(self, run_task: asyncio.Task[Any], sink: _EventSink) -> AsyncGenerator[StreamFrame, None]:
        """合流事件队列与后台任务；每 0.2s 无事件时 ``yield None`` 让编排层排空审批总线。"""
        getter: asyncio.Task[dict[str, Any]] | None = None
        try:
            while True:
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


__all__ = [
    "APPROVAL_ENV",
    "APPROVAL_REJECTED_MESSAGE",
    "BLOCKED_TOOL_NAMES",
    "DEFAULT_MAX_REQUESTS",
    "KIND",
    "PydanticAiBackend",
    "PydanticAiRunResult",
    "ResolvedTarget",
    "TOOL_SEARCH_ENV",
    "TOOL_TIER_ENV",
    "approval_enabled",
    "backend_capabilities",
    "is_available",
    "thinking_extra",
    "tool_search_enabled",
    "tool_tier",
    "wrap_error",
]
