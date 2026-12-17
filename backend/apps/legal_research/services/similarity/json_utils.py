"""案例相似度 - JSON 提取 / 修复 / 元数据结构化."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from .scorers import coerce_score

logger = logging.getLogger(__name__)

HARD_CONFLICT_NEEDLES = (
    "主体",
    "身份",
    "当事人关系",
    "法律关系",
    "合同类型",
    "交易对象",
    "违约方式",
    "违约行为",
    "损失类型",
    "损失原因",
    "请求权基础",
    "法律后果",
    "交易结构",
)
MIN_EVIDENCE_SPAN_CHARS = 4
# 前 4 维比「像不像」，后 4 维（IRAC）比「法律适用对不对」——两案事实相似但规则相反的，
# 只有后 4 维能把分拉下来。缺省必须为 1.0：8 维取 min()，若缺省 0.0，
# 老模型/老缓存未返回新维度时全站分数会恒被压到 0.55 以下。
STRUCTURED_COMPONENT_FIELDS = (
    "facts_match",
    "legal_relation_match",
    "dispute_match",
    "damage_match",
    "issue_match",
    "rule_match",
    "application_match",
    "conclusion_match",
)


def component_score(payload: dict[str, object], field_name: str) -> float:
    """取一个评分维度的分值；键缺失 / None / 空串一律按 1.0 处理。

    为什么不能只看 ``payload.get(name, 1.0)``：那只覆盖了「键不存在」，而模型返回
    ``"issue_match": null`` 或空串是退化时的常态（新维度第一次进 prompt 尤其常见），
    那样 ``coerce_score`` 会给出 0.0，8 维取 ``min()`` 后全站分数恒被压到 0.55 以下。
    但**明确给了 0.0 的情况必须保留 0.0**——“模型说这个维度完全不像”和“模型没说”
    是两回事。
    """
    value = payload.get(field_name)
    if value is None:
        return 1.0
    if isinstance(value, str) and not value.strip():
        return 1.0
    return coerce_score(value)


def extract_json(text: str) -> dict[str, object] | None:
    r"""从相似度 LLM 响应中提取 JSON 对象；非对象载荷或解析失败返回 ``None``。

    与权威实现 ``apps.core.llm.structured_output.extract_json_text`` 的差异
    （2026-11 实测，以下 4 类输入会分叉，故本函数**有意**不走权威实现）：

    1. ``'note: use { } braces {"a":1}'`` —— 旧实现 ``None``，权威实现 ``{}``。
       这是最危险的一条：空 dict 会让上层 ``coerce_score(payload.get("score", 0.0))``
       直接得出 0 分，并绕过 ``_repair_json_payload`` 的修复路径。
    2. ``'[{"a":1}]'`` —— 旧实现 ``{"a": 1}``（``\{.*\}`` 正则把数组内的
       对象“漏”了出来），权威实现 ``None``。
    3. ``'{"a":1}{"a":2}'`` —— 旧实现 ``None``，权威实现取第一个 ``{"a": 1}``。
    4. ``'{"a":1} 注意 { }'`` —— 旧实现 ``None``，权威实现 ``{"a": 1}``。

    不替换的原因：第 1 条会造成**静默的错误评分**（噪声被判为解析成功且得 0 分），
    比解析失败难发现得多；统一实现带来的可读性收益不足以抵消该业务风险。
    """
    if not text:
        return None

    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```[a-zA-Z0-9_-]*", "", candidate).strip()
        candidate = candidate.removesuffix("```").strip()

    try:
        data = json.loads(candidate)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, flags=re.S)
    if not match:
        return None

    try:
        data = json.loads(match.group(0))
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        logger.warning("相似度JSON解析失败", extra={"preview": text[:200]})

    return None


def normalize_text_list(value: object) -> list[str]:
    if isinstance(value, list):
        # 列表元素为 None（LLM 退化返回 [null, null]）时按「未提供」丢弃：
        # str(None) 会变成 'None'，被当成有效证据/冲突（与 component_score 口径一致）。
        return [text for item in value if item is not None and (text := str(item).strip())]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def normalize_match_text(text: str) -> str:
    if not text:
        return ""
    normalized = re.sub(r"\s+", "", text)
    normalized = re.sub(r"[，。；：、“”‘’\"'（）()【】\[\]《》<>、,.!?！？:;·\-]", "", normalized)
    return normalized.lower()


def evidence_span_hit_count(*, evidence_spans: list[str], context_text: str) -> tuple[int, int]:
    normalized_context = normalize_match_text(context_text)
    if not normalized_context:
        return 0, 0

    hits = 0
    total = 0
    for span in evidence_spans:
        normalized_span = normalize_match_text(span)
        if len(normalized_span) < MIN_EVIDENCE_SPAN_CHARS:
            continue
        total += 1
        if normalized_span in normalized_context:
            hits += 1
    return hits, total


def apply_structured_adjustments(
    *,
    score: float,
    payload: dict[str, object],
    context_text: str = "",
) -> float:
    adjusted = max(0.0, min(1.0, float(score)))

    decision = str(payload.get("decision", "") or "").strip().lower()
    if decision in {"reject", "不相似"}:
        adjusted = min(adjusted, 0.45)
    elif decision in {"low", "低"}:
        adjusted = min(adjusted, 0.6)
    elif decision in {"medium", "中"}:
        adjusted = min(adjusted, 0.85)

    component_scores = [component_score(payload, field_name) for field_name in STRUCTURED_COMPONENT_FIELDS]
    min_component = min(component_scores)
    if min_component < 0.2:
        adjusted = min(adjusted, 0.55)
    elif min_component < 0.35:
        adjusted = min(adjusted, 0.68)

    conflicts = normalize_text_list(payload.get("key_conflicts"))
    if conflicts and any(any(needle in conflict for needle in HARD_CONFLICT_NEEDLES) for conflict in conflicts):
        adjusted = min(adjusted, 0.62)

    evidence_spans = normalize_text_list(payload.get("evidence_spans"))
    if evidence_spans and len(evidence_spans) < 2:
        adjusted = min(adjusted, 0.82)
    if evidence_spans:
        hit_count, valid_count = evidence_span_hit_count(
            evidence_spans=evidence_spans,
            context_text=context_text,
        )
        if valid_count >= 2:
            hit_ratio = hit_count / valid_count
            if hit_ratio < 0.5:
                adjusted = min(adjusted, 0.72)
            elif hit_ratio < 1.0:
                adjusted = min(adjusted, 0.82)
        elif valid_count == 1 and hit_count == 0:
            adjusted = min(adjusted, 0.78)

    return max(0.0, min(1.0, adjusted))


def extract_structured_metadata(
    *,
    payload: dict[str, object],
    adjusted_score: float,
    context_text: str = "",
) -> dict[str, Any]:
    metadata: dict[str, Any] = {"score_adjusted": round(max(0.0, min(1.0, adjusted_score)), 4)}
    raw_score = coerce_score(payload.get("score", 0.0))
    metadata["score_raw"] = round(max(0.0, min(1.0, raw_score)), 4)

    decision = str(payload.get("decision", "") or "").strip().lower()
    if decision:
        metadata["decision"] = decision

    for field_name in STRUCTURED_COMPONENT_FIELDS:
        # 与打分同口径：没给（缺失 / None / 空串）就不落 metadata，避免把「模型没说」
        # 记成 0.0，让事后排障看到假的「这个维度完全不像」。
        if field_name not in payload or payload.get(field_name) in (None, ""):
            continue
        value = component_score(payload, field_name)
        metadata[field_name] = round(max(0.0, min(1.0, value)), 4)

    conflicts = [item[:120] for item in normalize_text_list(payload.get("key_conflicts"))[:6]]
    if conflicts:
        metadata["key_conflicts"] = conflicts

    evidence_spans = [item[:160] for item in normalize_text_list(payload.get("evidence_spans"))[:6]]
    if evidence_spans:
        metadata["evidence_spans"] = evidence_spans
        hit_count, valid_count = evidence_span_hit_count(
            evidence_spans=evidence_spans,
            context_text=context_text,
        )
        if valid_count > 0:
            metadata["evidence_hits"] = hit_count
            metadata["evidence_total"] = valid_count
            metadata["evidence_hit_ratio"] = round(hit_count / valid_count, 4)

    return metadata


def extract_transaction_tags(text: str) -> list[str]:
    normalized = (text or "").strip().lower()
    if not normalized:
        return []

    tag_rules: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("转卖", ("转卖", "转售", "另行出售", "卖给他人")),
        ("交货迟延", ("未按时", "逾期交货", "迟延交货", "延迟交货", "未交货", "不交货")),
        ("质量瑕疵", ("质量", "瑕疵", "不合格")),
        ("价差争议", ("价格", "价差", "高价另购", "市场价格", "固定价格")),
        ("付款迟延", ("逾期付款", "迟延付款", "未付款", "不付款", "拖欠")),
    )
    tags: list[str] = []
    for label, needles in tag_rules:
        if any(needle in normalized for needle in needles):
            tags.append(label)
    return tags
