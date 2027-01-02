"""受控 1 轮交叉质证（Cross-Critique）服务。

定位：位于「生产并答」之后、「独立 Rubric 评审」之前。
- 严格限 1 轮：避免无限自由群聊引发的互吹顺从（Sycophancy）与 Token 爆炸；
- 匿名互评：各栏看到其余栏的匿名代号（``方案 A`` / ``方案 B``），防品牌偏见；
- 强制三段结构：``consensus``（认可与共识）、``objections``（异议与质证）、``revision``（本方是否修正及理由）；
- 落库可回放：存入 ``AgentCrossCritique``，刷新页面或次日打开可原样回读。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.llm.exceptions import LLMError

from ...models import AgentCrossCritique, AgentMessage, AgentSession
from .judge_client import _async_llm_service
from .judge_models import resolve_judge_models
from .store import load_turn_answers, load_turn_models

logger = logging.getLogger(__name__)

CRITIQUE_TIMEOUT_SECONDS = 60.0
CRITIQUE_MAX_TOKENS = 2000
CRITIQUE_CONCURRENCY = 5

CritiqueCaller = Callable[[str, str], Awaitable[str]]

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


@dataclass(frozen=True)
class CritiqueEntry:
    lane: str
    label: str
    model: str
    consensus: str
    objections: str
    revision: str
    raw_text: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lane": self.lane,
            "label": self.label,
            "model": self.model,
            "consensus": self.consensus,
            "objections": self.objections,
            "revision": self.revision,
            "raw_text": self.raw_text,
            "error": self.error,
        }


def _build_critique_prompt(
    *,
    task: str,
    own_label: str,
    own_answer: str,
    peer_answers: list[tuple[str, str]],
    round_focus: str = "",
) -> str:
    peers_block = "\n\n".join(f"### {alias}\n{body}" for alias, body in peer_answers)
    focus_line = f"\n补充讨论焦点：{round_focus.strip()}\n" if round_focus.strip() else ""
    return (
        f"你正在参与一场法律专家圆桌交叉质证（严格 1 轮，禁止盲目附和或客套吹捧）。\n"
        f"你的身份：{own_label}\n"
        f"原始问题：\n{task}\n{focus_line}\n"
        f"【你首轮给出的方案】\n{own_answer}\n\n"
        f"【其余匿名专家首轮方案】\n{peers_block}\n\n"
        "请严格基于事实、证据与法律条文，输出 JSON（只返回 JSON 对象，不要多余前后缀）：\n"
        "{\n"
        '  "consensus": "你认可其余方案中哪几处有充分依据的观点（无则写无）",\n'
        '  "objections": "你反驳其余方案的漏洞、遗漏、逻辑冲突或可疑法条引用（指明具体方案代号与理由）",\n'
        '  "revision": "综合交叉质证后，你是否修正自己的原结论？若修正请写出具体调整；若坚持原立场请说明核心依据"\n'
        "}"
    )


def parse_critique_reply(raw: str) -> tuple[str, str, str]:
    """解析模型返回的三段 JSON；格式偏离时优雅降级到原文，不把整轮打死。"""
    text = (raw or "").strip()
    if not text:
        return "", "", ""
    match = _JSON_BLOCK_RE.search(text)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return (
                    str(data.get("consensus") or "").strip(),
                    str(data.get("objections") or "").strip(),
                    str(data.get("revision") or "").strip(),
                )
        except json.JSONDecodeError:
            pass
    return "", text, ""


async def _default_call_llm(prompt: str, model: str) -> str:
    service = await _async_llm_service()
    response = await asyncio.wait_for(
        service.chat(
            messages=[{"role": "user", "content": prompt}],
            model=model or None,
            max_tokens=CRITIQUE_MAX_TOKENS,
            timeout_seconds=CRITIQUE_TIMEOUT_SECONDS,
        ),
        timeout=CRITIQUE_TIMEOUT_SECONDS + 5.0,
    )
    return str(getattr(response, "content", "") or "")


async def _load_lane_metadata(session: AgentSession, turn: int, lanes: Sequence[str]) -> dict[str, dict[str, Any]]:
    user_ids = [
        pk
        async for pk in AgentMessage.objects.filter(session=session, role=AgentMessage.Role.USER)
        .order_by("id")
        .values_list("pk", flat=True)
    ]
    if turn > len(user_ids):
        return {}
    rows = AgentMessage.objects.filter(
        session=session,
        role=AgentMessage.Role.ASSISTANT,
        agent_kind__in=list(lanes),
        id__gt=user_ids[turn - 1],
    )
    if turn < len(user_ids):
        rows = rows.filter(id__lt=user_ids[turn])
    meta_by_lane: dict[str, dict[str, Any]] = {}
    async for row in rows.order_by("id"):
        if row.content.strip():
            meta_by_lane[row.agent_kind] = dict(row.metadata or {})
    return meta_by_lane


async def run_cross_critique(
    *,
    session: AgentSession,
    user_id: int | None,
    turn: int,
    lanes: Sequence[str],
    round_focus: str = "",
    caller: CritiqueCaller | None = None,
) -> AgentCrossCritique:
    """对指定轮次的多栏回答执行受控 1 轮交叉质证并落库。"""
    normalized_lanes = [lane.strip() for lane in dict.fromkeys(lanes) if lane and lane.strip()]
    if len(normalized_lanes) < 2:
        raise ValidationException(message="交叉质证至少需要 2 个参与栏", errors={"agents": normalized_lanes})

    try:
        task, answers = await load_turn_answers(session, turn, normalized_lanes)
    except LookupError:
        raise NotFoundError(message="该轮次不存在", errors={"turn": turn}) from None

    usable = [(lane, answers[lane]) for lane in normalized_lanes if answers.get(lane, "").strip()]
    if len(usable) < 2:
        raise ValidationException(
            message="至少需要 2 栏有有效回答才能发起交叉质证",
            errors={"usable": len(usable)},
        )

    meta_by_lane = await _load_lane_metadata(session, turn, [lane for lane, _ in usable])
    turn_models = await load_turn_models(session, turn, [lane for lane, _ in usable])
    fallback_models = resolve_judge_models(
        requested=[],
        configured=[],
        turn_models=turn_models,
        available=turn_models,
    )
    fallback_model = fallback_models[0] if fallback_models else ""

    call_fn = caller or _default_call_llm
    semaphore = asyncio.Semaphore(CRITIQUE_CONCURRENCY)

    async def _run_one(index: int, lane: str, own_answer: str) -> CritiqueEntry:
        meta = meta_by_lane.get(lane, {})
        label = str(meta.get("lane_label") or lane)
        model = str(meta.get("model") or fallback_model or "")
        peers: list[tuple[str, str]] = []
        peer_idx = 0
        for other_lane, other_answer in usable:
            if other_lane == lane:
                continue
            alias = f"方案 {chr(ord('A') + peer_idx)}"
            peer_idx += 1
            peers.append((alias, other_answer))

        prompt = _build_critique_prompt(
            task=task,
            own_label=label,
            own_answer=own_answer,
            peer_answers=peers,
            round_focus=round_focus,
        )
        try:
            async with semaphore:
                raw = await call_fn(prompt, model)
            consensus, objections, revision = parse_critique_reply(raw)
            return CritiqueEntry(
                lane=lane,
                label=label,
                model=model,
                consensus=consensus,
                objections=objections,
                revision=revision,
                raw_text=raw,
            )
        except (TimeoutError, LLMError, RuntimeError, ValueError) as exc:
            logger.warning("交叉质证失败 lane=%s session=%s: %s", lane, session.session_id, exc)
            return CritiqueEntry(
                lane=lane,
                label=label,
                model=model,
                consensus="",
                objections="",
                revision="",
                error=f"质证调用失败：{type(exc).__name__}",
            )

    entries = await asyncio.gather(*[_run_one(idx, lane, body) for idx, (lane, body) in enumerate(usable)])
    succeeded = [entry for entry in entries if not entry.error]
    summary = (
        f"共 {len(usable)} 栏完成 1 轮匿名交叉质证（成功 {len(succeeded)} 栏）。"
        if succeeded
        else "本轮交叉质证未能取得有效回复，请检查模型网关配置。"
    )

    return await AgentCrossCritique.objects.acreate(
        critique_id=uuid.uuid4().hex,
        session=session,
        user_id=user_id,
        turn=turn,
        lanes=[lane for lane, _ in usable],
        entries=[entry.to_dict() for entry in entries],
        summary=summary,
    )


async def latest_cross_critique(session: AgentSession, turn: int | None = None) -> AgentCrossCritique | None:
    qs = AgentCrossCritique.objects.filter(session=session)
    if turn is not None:
        qs = qs.filter(turn=turn)
    return await qs.order_by("-created_at", "-id").afirst()
