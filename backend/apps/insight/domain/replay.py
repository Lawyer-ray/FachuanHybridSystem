"""离线回放与顾问输出解析（纯函数，零 IO）。

对应规格书 ``pet-features.md`` v3 §2.3 / §4.2 B-04 / §4.4 L-06：
- 严格遵守「静前动后」拼接顺序，保证系统提示前缀稳定命中 Prompt Cache；
- 宽容解析多后端（``pydantic-ai`` / ``claude-agent`` / ``codex`` / ``pi``）输出的结构化
  JSON，解析失败一律降级为 ``silent`` 并标记 ``parse_ok=False``，绝不把乱码推给律师；
- 硬性校验证据链：``decision != "silent"`` 但缺少 ``fact_ref`` 时强制降级为沉默。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

#: 顾问建议类别的固定枚举（用于拒绝衰减匹配与指标统计，拒绝自由文本漂移）
OBSERVER_CATEGORIES: frozenset[str] = frozenset(
    {
        "deadline",
        "missing_material",
        "risk_alert",
        "next_step",
        "contradiction",
        "efficiency",
    }
)

#: 静态角色提示（放在提示词最前方以最大化 Prompt Cache 命中率）
OBSERVER_STATIC_SYSTEM_PROMPT = """你是一位常驻在法穿办案系统旁边的资深中国执业律师搭档。
你刚看到当前律师的一段连续操作轨迹（含接口摘要与前端页面焦点）。

你的职责：
1. 判断律师此刻在推进什么业务，当前最可能卡在什么点；
2. 预测律师接下来 15 分钟内最可能执行的下一步动作（填入 predicted_next，哪怕保持沉默也要填）；
3. 严格克制：绝大多数时候保持沉默（decision="silent"）。只有在发现明确风险、遗漏、期限紧迫或高价值下一步时才开口（decision="nudge" 或 "question"）。
4. 禁止编造：每一条开口建议必须给出 fact_ref（直接指向某条事件序号 seq 或具体字段），没有依据就保持沉默。

请只输出一个 JSON 对象，不要附加额外解释：
{
  "decision": "silent" | "nudge" | "question",
  "category": "deadline" | "missing_material" | "risk_alert" | "next_step" | "contradiction" | "efficiency",
  "situation": "一句话概括律师当前正在干什么（≤50字）",
  "predicted_next": "预测律师下一步最可能做的具体动作（≤40字）",
  "fact_ref": "引用的事件序号或字段，例如 seq#42 current_stage=first_instance",
  "reasoning": "简要专业依据（≤80字）",
  "suggestion": "给律师的一句话建议（≤40字；silent 时为空串）"
}"""

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


@dataclass(frozen=True)
class ObserverDecision:
    """单次观察者回合的结构化解析结果。"""

    decision: str
    category: str
    situation: str
    predicted_next: str
    fact_ref: str
    reasoning: str
    suggestion: str
    parse_ok: bool
    downgraded_reason: str = ""


def format_event_line(event: Mapping[str, Any]) -> str:
    """将单条事件格式化为紧凑、模型易读的单行摘要。"""
    seq = event.get("seq") or event.get("id") or 0
    ts = str(event.get("created_at") or event.get("ts") or "")[:19]
    source = str(event.get("source") or "")
    kind = str(event.get("kind") or "")
    action = str(event.get("action") or event.get("route") or "")
    case_id = event.get("case_id")
    dwell_ms = event.get("dwell_ms")
    summary = event.get("summary")
    parts = [f"seq#{seq}", ts, f"{source}/{kind}", action]
    if case_id:
        parts.append(f"case={case_id}")
    if dwell_ms:
        parts.append(f"dwell={dwell_ms}ms")
    if isinstance(summary, Mapping) and summary:
        compact = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
        parts.append(f"data={compact}")
    return " | ".join(p for p in parts if p)


def build_observer_prompt(
    events: Sequence[Mapping[str, Any]],
    *,
    dossier_text: str = "",
    memory_text: str = "",
) -> str:
    """按「静前动后」顺序拼装观察者输入（卷宗/记忆靠前，增量事件放最后）。"""
    sections: list[str] = []
    if memory_text.strip():
        sections.append("## 律师习惯与历史纠正\n" + memory_text.strip())
    if dossier_text.strip():
        sections.append("## 当前案件卷宗\n" + dossier_text.strip())
    lines = [format_event_line(evt) for evt in events]
    sections.append("## 近期办案轨迹（按时间升序）\n" + ("\n".join(lines) if lines else "（暂无事件）"))
    sections.append("请依据上述轨迹输出唯一 JSON 对象。")
    return "\n\n".join(sections)


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """宽容提取模型输出中的首个 JSON 对象（兼容 markdown 代码块与前后闲聊）。"""
    text = (raw_text or "").strip()
    if not text:
        return None
    for candidate in _iter_json_candidates(text):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _iter_json_candidates(text: str) -> list[str]:
    candidates: list[str] = [text]
    for match in _JSON_FENCE_RE.finditer(text):
        candidates.append(match.group(1).strip())
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(text[first_brace : last_brace + 1])
    return candidates


def parse_observer_decision(raw_text: str) -> ObserverDecision:
    """宽容解析顾问输出并强制执行「无依据不开口」与类别白名单规则。"""
    parsed = _extract_json_object(raw_text)
    if parsed is None:
        return ObserverDecision(
            decision="silent",
            category="next_step",
            situation="",
            predicted_next="",
            fact_ref="",
            reasoning="",
            suggestion="",
            parse_ok=False,
            downgraded_reason="parse_failed",
        )

    raw_decision = str(parsed.get("decision") or "silent").strip().lower()
    decision = raw_decision if raw_decision in {"silent", "nudge", "question"} else "silent"

    raw_category = str(parsed.get("category") or "next_step").strip().lower()
    category = raw_category if raw_category in OBSERVER_CATEGORIES else "next_step"

    situation = str(parsed.get("situation") or "").strip()[:120]
    predicted_next = str(parsed.get("predicted_next") or "").strip()[:120]
    fact_ref = str(parsed.get("fact_ref") or "").strip()[:160]
    reasoning = str(parsed.get("reasoning") or "").strip()[:240]
    suggestion = str(parsed.get("suggestion") or "").strip()[:80]

    downgraded_reason = ""
    if decision in {"nudge", "question"} and not fact_ref:
        decision = "silent"
        suggestion = ""
        downgraded_reason = "missing_fact_ref"
    elif decision in {"nudge", "question"} and not suggestion:
        decision = "silent"
        downgraded_reason = "empty_suggestion"

    return ObserverDecision(
        decision=decision,
        category=category,
        situation=situation,
        predicted_next=predicted_next,
        fact_ref=fact_ref,
        reasoning=reasoning,
        suggestion=suggestion,
        parse_ok=True,
        downgraded_reason=downgraded_reason,
    )
