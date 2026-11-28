"""pydantic-ai 结构化多轮历史与中文法律上下文压缩（``compaction=True``）。

## 为什么不只靠编排层 ``render_transcript``

编排层在无 pi session 时会把历史压成一段纯文本 transcript 附在 ``ctx.prompt`` 前：
1. 丢失原生 ``ToolCallPart`` / ``ToolReturnPart`` 协议边界；
2. 每轮前缀文本整体漂移，难以命中网关的 prompt cache；
3. 24,000 字符硬截断在长尽调/长合同审改中容易丢掉关键案号、金额与期限锚点。

本模块提供两层衔接：
- **热会话缓存**（进程内有界 LRU，按 ``session_id`` 存上轮 ``result.all_messages()``）：
  直接保留原生结构化消息列表，多轮前缀字节级稳定，最大化命中网关缓存；
- **冷启动 DB 回填**（进程重启 / 跨 worker 时读 ``AgentMessage`` 还原结构化消息，
  剥离 ``render_transcript`` 外壳避免重复注入历史）；
- **中文法律域自动压缩**（``LegalCompactionCapability`` 挂在 ``before_model_request``）：
  估算上下文超阈值时发 ``compaction(start)`` → 调无工具/关思考的摘要模型按法律锚点
  （当事人、案号、标的额、关键期限、已核实法条与工具事实、未决事项）压缩旧轮次、
  完整保留最近若干轮且绝不拆断 ``tool_call``/``tool_return`` 对 → 发 ``compaction(end)``；
  摘要调用失败时回退确定性裁剪，绝不拖垮当前对话。
"""

from __future__ import annotations

import logging
import os
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError

logger = logging.getLogger(__name__)

#: 与 ``services/history.render_transcript`` 对齐的外壳标记，用于剥离重复 transcript。
_TRANSCRIPT_HEADER = "以下是与法穿 AI 法律助手的历史对话记录（供延续上下文）"
_LATEST_USER_MARKER = "\n\n【最新用户消息】\n"

#: 进程内结构化历史最大缓存会话数（防长驻进程无界增长）。
MAX_CACHED_SESSIONS = 128

#: 默认上下文窗口预算与触发自动压缩水位比例（可由环境变量覆盖）。
CONTEXT_WINDOW_ENV = "FACHUAN_PYDANTIC_AI_CONTEXT_WINDOW"
COMPACT_RATIO_ENV = "FACHUAN_PYDANTIC_AI_COMPACT_RATIO"
DEFAULT_CONTEXT_WINDOW = 128_000
DEFAULT_COMPACT_RATIO = 0.78

#: 压缩时保留在尾部的最近完整消息条数（最少 4 条）。
KEEP_RECENT_MESSAGES = 8

#: DB 回填最大条数（仅冷启动用）。
DB_BACKFILL_LIMIT = 40

#: 中文法律上下文摘要提示词（绝不用软件工程英文模板）。
LEGAL_COMPACTION_SYSTEM_PROMPT = (
    "你是法穿法律事务系统的上下文压缩器。请把较早的法律对话与工具查询记录压缩为结构化中文工作备忘，"
    "严格保留以下五类法律锚点，不得编造、不得遗漏数字与日期：\n"
    "1. 【案件/合同与主体】案号、案件/合同名称、委托人、对方当事人、审理机构；\n"
    "2. 【核心金额与期限】标的额、付款/违约金、举证/开庭/上诉/诉讼时效等关键日期；\n"
    "3. 【已查实事实与工具结论】通过系统工具查到的确凿字段、文件与状态；\n"
    "4. 【已引用法条与法律判断】法律名称、条款号及核心分析结论；\n"
    "5. 【未决事项与律师最新诉求】待核实问题、被拒绝的高危操作及后续方向。\n"
    "控制总长度在 1500 字以内，条理清晰。"
)


def context_window_tokens() -> int:
    raw = os.environ.get(CONTEXT_WINDOW_ENV, "").strip()
    if not raw:
        return DEFAULT_CONTEXT_WINDOW
    try:
        return max(16_000, int(raw))
    except ValueError:
        return DEFAULT_CONTEXT_WINDOW


def compact_trigger_tokens() -> int:
    raw = os.environ.get(COMPACT_RATIO_ENV, "").strip()
    ratio = DEFAULT_COMPACT_RATIO
    if raw:
        try:
            ratio = min(0.95, max(0.3, float(raw)))
        except ValueError:
            ratio = DEFAULT_COMPACT_RATIO
    return int(context_window_tokens() * ratio)


def extract_latest_user_prompt(prompt: str) -> tuple[str, bool]:
    """若 ``prompt`` 已被编排层 ``render_transcript`` 包壳，剥出纯净的最新用户消息。

    Returns:
        ``(clean_prompt, was_wrapped)``。未包壳时原样返回 ``(prompt, False)``。
    """
    if prompt.startswith(_TRANSCRIPT_HEADER) and _LATEST_USER_MARKER in prompt:
        _, _, tail = prompt.rpartition(_LATEST_USER_MARKER)
        return tail, True
    return prompt, False


# ── 进程内有界结构化会话历史存储 ──────────────────────────────────────────


class _SessionHistoryStore:
    """按 ``session_id`` 保存 Pydantic AI 原生 ``list[ModelMessage]``（有界 LRU）。"""

    def __init__(self, *, max_sessions: int = MAX_CACHED_SESSIONS) -> None:
        self._max_sessions = max_sessions
        self._store: OrderedDict[str, list[Any]] = OrderedDict()

    def get(self, session_id: str) -> list[Any] | None:
        messages = self._store.get(session_id)
        if messages is None:
            return None
        self._store.move_to_end(session_id)
        return list(messages)

    def save(self, session_id: str, messages: list[Any]) -> None:
        if not session_id:
            return
        self._store[session_id] = list(messages)
        self._store.move_to_end(session_id)
        while len(self._store) > self._max_sessions:
            self._store.popitem(last=False)

    def clear(self, session_id: str | None = None) -> None:
        if session_id is None:
            self._store.clear()
        else:
            self._store.pop(session_id, None)


_HISTORY_STORE = _SessionHistoryStore()


def get_history_store() -> _SessionHistoryStore:
    return _HISTORY_STORE


def _reconstruct_from_db_rows(rows: list[Any], *, current_prompt: str) -> list[Any]:
    """把 ``AgentMessage`` 列表还原为 Pydantic AI ``ModelRequest`` / ``ModelResponse`` 列表。"""
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    # 跳过尾部刚刚由编排层落库的当前这一条 user 消息（它会作为本轮 prompt 传入）
    trimmed = list(rows)
    if trimmed:
        last = trimmed[-1]
        if (
            getattr(last, "role", "") == "user"
            and str(getattr(last, "content", "") or "").strip() == current_prompt.strip()
        ):
            trimmed.pop()

    reconstructed: list[Any] = []
    for row in trimmed:
        role = str(getattr(row, "role", "") or "")
        content = str(getattr(row, "content", "") or "").strip()
        if not content:
            continue
        if role == "user":
            reconstructed.append(ModelRequest(parts=[UserPromptPart(content=content[:6000])]))
        elif role == "assistant":
            reconstructed.append(ModelResponse(parts=[TextPart(content=content[:6000])]))
        elif role == "tool":
            tool_name = str(getattr(row, "tool_name", "") or "tool")
            reconstructed.append(
                ModelRequest(parts=[UserPromptPart(content=f"[历史工具结果:{tool_name}]\n{content[:3000]}")])
            )
    return reconstructed


def _load_db_rows_sync(session: Any) -> list[Any]:
    from ..models import AgentMessage

    pk = getattr(session, "pk", None)
    if pk is None:
        return []
    rows = list(AgentMessage.objects.filter(session_id=pk).order_by("-created_at", "-id")[:DB_BACKFILL_LIMIT])
    rows.reverse()
    return rows


async def load_session_history(
    *,
    session: Any,
    raw_prompt: str,
    isolated: bool,
) -> tuple[str, list[Any]]:
    """返回 ``(本轮纯净 user_prompt, 结构化 message_history)``。

    - ``isolated=True``：严格零读写，原样返回 ``(raw_prompt, [])``；
    - ``isolated=False``：先剥离编排层的 transcript 外壳，再优先从热缓存取结构化
      ``ModelMessage``；冷启动未命中时从 DB 回填；若热缓存和 DB 均无历史，则保留
      原始 ``raw_prompt``（确保测试/桩会话不丢编排层给的上下文）。
    """
    if isolated:
        return raw_prompt, []

    session_id = str(getattr(session, "session_id", "") or "")
    clean_prompt, was_wrapped = extract_latest_user_prompt(raw_prompt)

    cached = _HISTORY_STORE.get(session_id)
    if cached:
        return clean_prompt, cached

    try:
        rows = await sync_to_async(_load_db_rows_sync, thread_sensitive=True)(session)
    except (DatabaseError, RuntimeError):
        rows = []

    if rows:
        reconstructed = _reconstruct_from_db_rows(rows, current_prompt=clean_prompt)
        if reconstructed:
            return clean_prompt, reconstructed

    # 无结构化历史可用时：若编排层已包了 transcript 则保留原串，绝不静默失忆
    return (raw_prompt if was_wrapped else clean_prompt), []


def save_session_history(*, session: Any, messages: list[Any], isolated: bool) -> None:
    if isolated or not messages:
        return
    session_id = str(getattr(session, "session_id", "") or "")
    if session_id:
        _HISTORY_STORE.save(session_id, messages)


# ── Token 估算与安全切割点 ────────────────────────────────────────────────


def _part_char_len(part: Any) -> int:
    total = 0
    for attr in ("content", "args"):
        val = getattr(part, attr, None)
        if isinstance(val, str):
            total += len(val)
        elif val is not None:
            total += len(str(val))
    return total


def estimate_messages_tokens(messages: list[Any]) -> int:
    """保守估算消息列表的 token 数（中英混排法务文本按 ~2.2 字符/token + 消息开销）。"""
    chars = 0
    for msg in messages:
        parts = getattr(msg, "parts", ()) or ()
        for part in parts:
            chars += _part_char_len(part)
        chars += 32
    return int(chars / 2.2)


def _has_tool_return(message: Any) -> bool:
    for part in getattr(message, "parts", ()) or ():
        if getattr(part, "part_kind", "") in ("tool-return", "retry-prompt"):
            return True
    return False


def _has_tool_call(message: Any) -> bool:
    for part in getattr(message, "parts", ()) or ():
        if getattr(part, "part_kind", "") == "tool-call":
            return True
    return False


def find_safe_split_index(messages: list[Any], *, keep_recent: int = KEEP_RECENT_MESSAGES) -> int:
    """找一个不拆断 ``tool_call`` / ``tool_return`` 对的安全切割点，返回旧段长度。"""
    n = len(messages)
    if n <= keep_recent:
        return 0
    split = n - keep_recent
    # 尾部第一条不能是 tool-return（必须带上前面配对的 tool-call response），
    # 也不能让旧段最后一条悬着一个未配对的 tool-call。
    while split > 0 and (_has_tool_return(messages[split]) or _has_tool_call(messages[split - 1])):
        split -= 1
    return split


def _render_messages_for_summary(messages: list[Any], *, max_chars: int = 36_000) -> str:
    lines: list[str] = []
    for msg in messages:
        for part in getattr(msg, "parts", ()) or ():
            pk = getattr(part, "part_kind", "")
            if pk == "user-prompt":
                lines.append(f"【律师】{str(getattr(part, 'content', '') or '')[:3000]}")
            elif pk == "text":
                lines.append(f"【助手】{str(getattr(part, 'content', '') or '')[:3000]}")
            elif pk == "tool-call":
                lines.append(f"【调工具:{getattr(part, 'tool_name', '')}】{str(getattr(part, 'args', ''))[:800]}")
            elif pk in ("tool-return", "retry-prompt"):
                lines.append(f"【工具结果:{getattr(part, 'tool_name', '')}】{str(getattr(part, 'content', ''))[:1500]}")
    joined = "\n\n".join(lines)
    if len(joined) > max_chars:
        return joined[-max_chars:]
    return joined


def _fallback_deterministic_summary(messages: list[Any]) -> str:
    """摘要模型失败时的确定性兜底摘要（保留最近关键片段，不丢上下文也不炸主链路）。"""
    snippet = _render_messages_for_summary(messages, max_chars=4000)
    return f"【早期对话确定性摘要（摘要模型暂不可用，已裁剪保留要点）】\n{snippet}"


# ── 中文法律上下文自动压缩 Capability ─────────────────────────────────────


@dataclass
class ContextGauge:
    """跟踪本轮实时上下文水位（供 ``PydanticAiRunResult`` 与 ``LiveBackendHandle.get_stats`` 读取）。"""

    context_used: int = 0
    context_total: int = DEFAULT_CONTEXT_WINDOW
    compactions: int = 0
    last_actual_input_tokens: int = 0


def build_compaction_capability(
    *,
    summary_model: Any | None,
    sink: Any,
    gauge: ContextGauge,
    trigger_tokens: int | None = None,
    keep_recent: int = KEEP_RECENT_MESSAGES,
) -> Any:
    """构造挂在 ``before_model_request`` / ``after_model_request`` 的中文法律自动压缩 Capability。"""
    from pydantic_ai import Agent
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    threshold = compact_trigger_tokens() if trigger_tokens is None else trigger_tokens
    gauge.context_total = context_window_tokens()

    class _LegalCompactionCapability(AbstractCapability[Any]):
        async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
            messages = list(request_context.messages)
            est = estimate_messages_tokens(messages)
            pressure = max(est, gauge.last_actual_input_tokens)
            gauge.context_used = pressure
            if pressure < threshold:
                return request_context

            split = find_safe_split_index(messages, keep_recent=keep_recent)
            if split <= 1:
                return request_context

            older = messages[:split]
            recent = messages[split:]
            sink.push({"type": "compaction", "phase": "start"})
            summary_text = ""
            if summary_model is not None:
                try:
                    summarizer: Agent[None, str] = Agent(
                        summary_model,
                        instructions=LEGAL_COMPACTION_SYSTEM_PROMPT,
                    )
                    source_text = _render_messages_for_summary(older)
                    result = await summarizer.run(f"请压缩以下早期对话记录：\n\n{source_text}")
                    summary_text = (result.output or "").strip()
                except (OSError, RuntimeError, ValueError):
                    logger.warning("pydantic-ai 上下文摘要模型调用失败，回退确定性摘要", exc_info=True)
            if not summary_text:
                summary_text = _fallback_deterministic_summary(older)

            summary_msg = ModelRequest(
                parts=[UserPromptPart(content=f"【早期对话法律工作备忘（系统自动压缩）】\n{summary_text}")]
            )
            compacted = [summary_msg, *recent]
            gauge.last_actual_input_tokens = 0
            gauge.context_used = estimate_messages_tokens(compacted)
            gauge.compactions += 1
            sink.push({"type": "compaction", "phase": "end", "summary": summary_text[:2000]})
            return replace(request_context, messages=compacted)

        async def after_model_request(self, ctx: Any, *, request_context: Any, response: Any) -> Any:
            usage = getattr(response, "usage", None)
            actual_input = int(getattr(usage, "input_tokens", 0) or 0)
            if actual_input > 0:
                gauge.last_actual_input_tokens = actual_input
                gauge.context_used = actual_input
            return response

    return _LegalCompactionCapability()
