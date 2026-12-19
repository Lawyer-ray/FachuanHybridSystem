"""续封工作卡。期限只认业务规则，绝不以模型提交的 missing、contradicts 或 can_generate 放行。"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..sse_types import RenewalCheck


def check_draft(raw: Any) -> RenewalCheck:
    from apps.documents.services.generation.preservation_renewal.extractor import finalize_draft
    from apps.documents.services.generation.preservation_renewal.schema import RenewalDraft
    from apps.documents.services.generation.preservation_renewal.term_rules import contradicts, default_term_months

    try:
        draft = RenewalDraft.model_validate(raw)
        if len(draft.measures) > 100 or any(m.term_months < 0 or m.term_months > 120 for m in draft.measures):
            raise ValueError
        computed = [m.freeze_end is None or m.derivation == "computed" for m in draft.measures]
        draft = finalize_draft(draft)
    except (ValidationError, ValueError, OverflowError):
        return RenewalCheck(blocked=True, missing=["请核对文书格式、日期和期限"])
    check = RenewalCheck(degraded=draft.degraded, missing=list(draft.missing))
    if not draft.respondents:
        check.missing.append("被申请人")
    if not draft.measures:
        check.missing.append("冻结清单")
    for index, person in enumerate([draft.applicant, *draft.respondents]):
        role = f"被申请人 {index}" if index else "申请人"
        if not person.name.strip():
            check.missing.append(role + "姓名或名称")
        if any("****" in value for value in (person.id_number, person.phone, person.credit_code)):
            check.conflicts.append(role + "证件或联系电话已脱敏，请到续封页面核对原始资料")
    for i, m in enumerate(draft.measures, 1):
        if m.freeze_end:
            source = "推算" if computed[i - 1] else "提供的止日"
            check.dates.append(f"第 {i} 项 · {m.freeze_end.isoformat()}（{source}）")
        if contradicts(freeze_start=m.freeze_start, freeze_end=m.freeze_end, term_months=m.term_months):
            check.conflicts.append(f"第 {i} 项：冻结起止与期限冲突")
        if m.term_months > default_term_months(m.asset_type):
            check.conflicts.append(f"第 {i} 项：超过该财产类型的期限上限")
    check.blocked = bool(check.missing or check.conflicts)
    return check


def renewal_result(name: str, raw: Any, guarded: Any) -> Any:
    if not isinstance(raw, dict) or not isinstance(guarded, dict) or raw.get("error"):
        return guarded
    if name == "resolve_renewal_window":
        end = raw.get("freeze_end")
        source = "推算" if raw.get("derivation") == "computed" else "提供的止日"
        check = RenewalCheck(
            dates=[f"{end}（{source}）"] if end else [],
            missing=[] if end else ["冻结起始日或止日"],
            conflicts=["冻结起止与期限冲突"] if raw.get("contradicts") else [],
            blocked=not end or bool(raw.get("contradicts")),
        )
    elif name in ("extract_renewal_draft", "update_renewal_draft"):
        check = check_draft(raw)
    else:
        return guarded
    return {**guarded, "renewal_check": check.model_dump()}
