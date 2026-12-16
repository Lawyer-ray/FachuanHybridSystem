"""域外法查明的确定性结论注入（从 ``foreign_law.py`` 拆出，避免单文件 ≥800 行）。

状态常量与结论注入函数集中在此，由 ``foreign_law`` 重新导出以保持既有 import 路径。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import Consequence, Delivery, Jurisdiction, RiskSource, RuleClass, Severity, SourceWeight, Stage, Verdict

if TYPE_CHECKING:
    from .foreign_law import ForeignLawEvidence

#: 查明状态的枚举（写进 `run.summary`，也要落 Finding 的 rule_key）
STATUS_VERIFIED = "verified"
"""法存在且取到了该条原文"""
STATUS_MISSING_LAW = "missing_law"
"""法名在该国库里零命中——真编造"""
STATUS_MISSING_SECTION = "missing_section"
"""法存在、条款切分可信、但该条号不在其中——错法号"""
STATUS_UNCONFIRMED = "unconfirmed"
"""查不清（法名近似 / 切分不完整 / 名称多国同名），必须人工核对"""
STATUS_UNAVAILABLE = "unavailable"
"""查明服务不可用（无凭据 / 网络 / 上游故障）"""
STATUS_SKIPPED = "skipped"
"""本轮没查（无引用 / 无法域 / 已关闭）"""


# ── 结论注入（确定性，不依赖模型是否听话）──────────────────────────────


def _jurisdiction_label(jurisdiction: str) -> str:
    """法域代码 → 中文名（用于结论文案，不能写死泰国）。"""
    try:
        return str(Jurisdiction(jurisdiction).label)
    except ValueError:
        return "域外法"


def _base_item(
    *,
    rule_key: str,
    title: str,
    reason: str,
    quote: str,
    severity: str,
    rule_class: str,
    consequence: str = Consequence.UNEFFECTIVE,
    impact: str = "以不存在的法律为依据的条款，在争议中不产生任何说服力；对方可据此主张起草方未尽审慎义务。",
) -> dict[str, Any]:
    return {
        "rule_key": rule_key,
        "clause_type": "法律引用",
        "rule_class": rule_class,
        "stage": Stage.GENERAL,
        "risk_source": RiskSource.STATUTE,
        "source_weight": SourceWeight.CORE,
        "consequence": consequence,
        "severity": severity,
        "verdict": Verdict.DEVIATION,
        "kind": "risk",
        "quote": quote,
        "title": title,
        "reason": reason,
        "impact": impact,
        "legal_basis": "",
        "case_ref": "",
        "suggestion_original": "",
        "suggestion_replacement": "",
        "suggestion_note": "",
        "delivery": Delivery.LIST_ONLY,
        "direction": "mandatory" if rule_class == RuleClass.MANDATORY else "neutral",
        "in_top": False,
        "source": "foreign_law",
    }


def deterministic_findings(evidence: ForeignLawEvidence) -> list[dict[str, Any]]:
    """把「查无此法/查无此条」直接变成结论。

    ## 为什么不能只靠模型报

    提示词里写了「必须报」也没用：模型漏报时，程序这边没有任何兜底，律师看到的是
    「AI 审过了，这条没问题」。而「合同引用了一部不存在的泰国法」是**可以机械判定**
    的事实——查无此法就是查无此法，不需要模型同意。所以这一档由程序直接落结论，
    模型只管补充「条文内容对不上」那类需要语义判断的。

    `delivery=list_only` 是刻意的：替换成哪一部法、哪一条，只有律师知道
    （可能要改走 30 年 + 续期，也可能整段重写）。程序不乱改正文。
    """
    items: list[dict[str, Any]] = []
    region = _jurisdiction_label(evidence.jurisdiction)
    for item in evidence.invalid:
        section = f" 第 {item.citation.section_number} 条" if item.citation.section_number else ""
        if item.status == STATUS_MISSING_LAW:
            title = f"合同引用的《{item.citation.law_name}》在{region}现行法库中查无此法"
        else:
            title = f"合同引用的《{item.citation.law_name}》{section} 查无此条号"
        items.append(
            _base_item(
                rule_key="foreign_law.citation_invalid",
                title=title[:200],
                reason=f"{item.reason or '域外法查明结论'}"
                + (f"；库中法名：{item.law_title}" if item.law_title else "")
                + "。请替换为正确的法名与条号，或删除该引用。",
                quote=item.citation.raw,
                severity=Severity.HIGH,
                rule_class=RuleClass.MANDATORY,
            )
        )
    for item in evidence.unconfirmed:
        section = f" 第 {item.citation.section_number} 条" if item.citation.section_number else ""
        items.append(
            _base_item(
                rule_key="foreign_law.citation_unconfirmed",
                title=f"《{item.citation.law_name}》{section} 的域外法引用无法确认，需人工核对原文"[:200],
                reason=(item.reason or "无法确认") + "。签约前须由执业律师核对条文原文与现行版本。",
                quote=item.citation.raw,
                severity=Severity.MEDIUM,
                rule_class=RuleClass.PROCEDURAL,
                consequence=Consequence.BREACH,
                impact="该引用尚未确认真实有效（可能错法号、旧版本或已修订条文），签约前须人工核对条文原文，不得直接依赖。",
            )
        )
    return items


def escalate_model_citations(items: list[dict[str, Any]], evidence: ForeignLawEvidence) -> int:
    """模型自己写了一条「引用了查无此法」的结论时，把它升到 mandatory。

    模型可能报出 `foreign_law.citation_verified` 却把 severity 写成 medium
    （「引用不规范」）。但这里的事实是「这部法不存在」——按可谈的建议处理会让律师
    把它当措辞问题跳过。返回被升级的条数（写进 summary，可观测）。
    """
    invalid_names = {(i.citation.law_name or "").lower() for i in evidence.invalid if i.citation.law_name}
    if not invalid_names:
        return 0
    escalated = 0
    for item in items:
        if item.get("source") == "foreign_law":
            continue
        # 只认结构化引用字段：reason/quote 常复述原句，会把同一法名下的其他缺陷误升级
        haystack = " ".join(str(item.get(key) or "") for key in ("legal_basis", "title")).lower()
        if not any(name and name in haystack for name in invalid_names):
            continue
        if item.get("rule_class") != RuleClass.MANDATORY:
            item["rule_class"] = RuleClass.MANDATORY
            item["severity"] = Severity.HIGH
            item["consequence"] = Consequence.UNEFFECTIVE
            escalated += 1
    return escalated
