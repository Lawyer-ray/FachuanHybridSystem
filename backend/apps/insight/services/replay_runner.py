"""L-06 离线回放服务：拿同一段办案事件流横向对比多个 Agent 后端。

特点：
- **隔离且只读**：``isolated=True`` + ``background=True`` + ``readonly_tool_selection()``，
  不污染会话历史、不挤占前台 ``/bot`` 并发槽、绝不调用写工具；
- **宽容容错**：单个后端报错或输出非 JSON 时记录 ``error`` / ``parse_failed``，不中断其余候选；
- **静前动后**：复用 ``OBSERVER_STATIC_SYSTEM_PROMPT`` 与 ``build_observer_prompt``。
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from asgiref.sync import sync_to_async

from apps.agent.backends import BackendError, RunContext
from apps.agent.backends import get as get_backend
from apps.agent.backends.builtin import ensure_registered
from apps.agent.pi.user_token import mint_user_access_token
from apps.agent.services.subtask import readonly_tool_selection

from ..domain.replay import (
    OBSERVER_STATIC_SYSTEM_PROMPT,
    ObserverDecision,
    build_observer_prompt,
    parse_observer_decision,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayRunResult:
    """单个候选后端在本次回放中的表现与结构化决策。"""

    agent_kind: str
    model: str
    latency_ms: int
    input_tokens: int
    output_tokens: int
    decision: ObserverDecision
    raw_preview: str
    error: str = ""


async def replay_single_backend(
    *,
    agent_kind: str,
    events: Sequence[Mapping[str, Any]],
    lawyer_id: int,
    case_id: int | None = None,
    contract_id: int | None = None,
    model: str | None = None,
    dossier_text: str = "",
    memory_text: str = "",
    user_token: str | None = None,
) -> ReplayRunResult:
    """对单个后端执行一次离线只读观察回放。"""
    ensure_registered()
    prompt = build_observer_prompt(events, dossier_text=dossier_text, memory_text=memory_text)
    started = time.perf_counter()

    try:
        backend = get_backend(agent_kind)
    except (KeyError, ValueError) as exc:
        return _error_result(agent_kind, model or "", started, f"后端未注册: {exc}")

    token = user_token
    if token is None:
        try:
            token = await sync_to_async(mint_user_access_token, thread_sensitive=True)(lawyer_id)
        except (ValueError, LookupError, RuntimeError) as exc:
            return _error_result(agent_kind, model or "", started, f"铸造只读凭证失败: {exc}")

    ephemeral_session = SimpleNamespace(
        session_id=uuid.uuid4(),
        origin="observer",
        case_id=case_id,
        contract_id=contract_id,
        agent_kind=agent_kind,
        bot_id=None,
    )
    run_id = f"replay:{ephemeral_session.session_id}:{agent_kind}:1"
    ctx = RunContext(
        run_id=run_id,
        session=ephemeral_session,
        user_id=lawyer_id,
        prompt=prompt,
        user_token=token,
        model=model,
        tool_selection=readonly_tool_selection(),
        system_prompt=OBSERVER_STATIC_SYSTEM_PROMPT,
        max_turns=6,
        isolated=True,
        background=True,
    )

    chunks: list[str] = []
    input_tokens = 0
    output_tokens = 0
    actual_model = model or ""
    try:
        async for frame in backend.stream(ctx):
            if not isinstance(frame, dict):
                continue
            ftype = frame.get("type")
            if ftype == "delta" and isinstance(frame.get("text"), str):
                chunks.append(frame["text"])
            elif ftype == "done":
                usage = frame.get("usage")
                if isinstance(usage, dict):
                    input_tokens = int(usage.get("input_tokens") or usage.get("input") or 0)
                    output_tokens = int(usage.get("output_tokens") or usage.get("output") or 0)
                if frame.get("model"):
                    actual_model = str(frame["model"])
    except (BackendError, RuntimeError, ValueError, OSError) as exc:
        logger.warning("离线回放失败 agent=%s err=%s", agent_kind, exc, exc_info=True)
        return _error_result(agent_kind, actual_model, started, f"{type(exc).__name__}: {exc}")

    raw_text = "".join(chunks).strip()
    decision = parse_observer_decision(raw_text)
    latency_ms = int((time.perf_counter() - started) * 1000)
    return ReplayRunResult(
        agent_kind=agent_kind,
        model=actual_model,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        decision=decision,
        raw_preview=raw_text[:200],
    )


async def replay_compare_backends(
    *,
    agent_kinds: Sequence[str],
    events: Sequence[Mapping[str, Any]],
    lawyer_id: int,
    case_id: int | None = None,
    contract_id: int | None = None,
    model: str | None = None,
    dossier_text: str = "",
    memory_text: str = "",
) -> list[ReplayRunResult]:
    """顺序回放多个候选后端并返回横向对比结果（顺序执行避免争抢本地测试资源）。"""
    token = await sync_to_async(mint_user_access_token, thread_sensitive=True)(lawyer_id)
    results: list[ReplayRunResult] = []
    for kind in agent_kinds:
        res = await replay_single_backend(
            agent_kind=kind,
            events=events,
            lawyer_id=lawyer_id,
            case_id=case_id,
            contract_id=contract_id,
            model=model,
            dossier_text=dossier_text,
            memory_text=memory_text,
            user_token=token,
        )
        results.append(res)
    return results


def _error_result(agent_kind: str, model: str, started: float, error: str) -> ReplayRunResult:
    latency_ms = int((time.perf_counter() - started) * 1000)
    empty = ObserverDecision(
        decision="silent",
        category="next_step",
        situation="",
        predicted_next="",
        fact_ref="",
        reasoning="",
        suggestion="",
        parse_ok=False,
        downgraded_reason="backend_error",
    )
    return ReplayRunResult(
        agent_kind=agent_kind,
        model=model,
        latency_ms=latency_ms,
        input_tokens=0,
        output_tokens=0,
        decision=empty,
        raw_preview="",
        error=error[:200],
    )
