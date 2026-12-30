"""多当事人抽取结果的确定性归一化层。

LLM 输出一律视为不可信自由文本，进响应前必须过这里：
- 原文中文地位 → ``LegalStatus`` 英文 code（含「上诉人（原审原告）」双身份拆解）；
- 按案型收敛（行政案件不使用 orig_plaintiff/orig_defendant，见 business_config）；
- 主体类型推断、代理人 is_lawyer 推断；
- 库内客户精确匹配（id_number 优先，其次 name），只读不写库；
- ``suggested_side`` 仅作提示，最终我方/对方由律师在前端选择。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from apps.cases.domain.party_status import is_defendant_side, is_plaintiff_side
from apps.contracts.services.contract.intake.normalize import normalize_case_type
from apps.contracts.services.contract.intake.party_schema import (
    DocumentParty,
    DocumentPartyAgent,
    DocumentPartyExtraction,
)
from apps.core.models.enums import CaseStage, LegalStatus

_VALID_STATUSES = tuple(choice.value for choice in LegalStatus)
_ORIG_STATUSES = (
    LegalStatus.ORIGINAL_PLAINTIFF.value,
    LegalStatus.ORIGINAL_DEFENDANT.value,
    LegalStatus.ORIGINAL_THIRD.value,
)

#: 中文地位别名 → 英文 code（长别名在前，避免「被上诉人」被「上诉人」截胡）
_STATUS_ALIASES: tuple[tuple[str, str], ...] = (
    ("原审第三人", LegalStatus.ORIGINAL_THIRD.value),
    ("再审被申请人", LegalStatus.RESPONDENT.value),
    ("被申请复议人", LegalStatus.RESPONDENT.value),
    ("被申请执行人", LegalStatus.RESPONDENT.value),
    ("申请执行人", LegalStatus.APPLICANT.value),
    ("申请复议人", LegalStatus.APPLICANT.value),
    ("再审申请人", LegalStatus.APPLICANT.value),
    ("原审原告", LegalStatus.ORIGINAL_PLAINTIFF.value),
    ("原审被告", LegalStatus.ORIGINAL_DEFENDANT.value),
    ("被上诉人", LegalStatus.APPELLEE.value),
    ("上诉人", LegalStatus.APPELLANT.value),
    ("被申请人", LegalStatus.RESPONDENT.value),
    ("申请人", LegalStatus.APPLICANT.value),
    ("第三人", LegalStatus.THIRD.value),
    ("被告人", LegalStatus.CRIMINAL_DEFENDANT.value),
    ("被害人", LegalStatus.VICTIM.value),
    ("原告", LegalStatus.PLAINTIFF.value),
    ("被告", LegalStatus.DEFENDANT.value),
)

_TRIAL_LEVEL_ALIASES: dict[str, str] = {
    "一审": CaseStage.FIRST_TRIAL.value,
    "二审": CaseStage.SECOND_TRIAL.value,
    "重审一审": CaseStage.RETRIAL_FIRST.value,
    "重审二审": CaseStage.RETRIAL_SECOND.value,
    "再审一审": CaseStage.REHEARING_FIRST.value,
    "再审二审": CaseStage.REHEARING_SECOND.value,
    "申请再审": CaseStage.APPLY_RETRIAL.value,
    "执行": CaseStage.ENFORCEMENT.value,
    "行政复议": CaseStage.ADMIN_REVIEW.value,
    "劳动仲裁": CaseStage.LABOR_ARBITRATION.value,
}

_LEGAL_MARKERS = (
    "公司",
    "集团",
    "银行",
    "医院",
    "学校",
    "大学",
    "研究院",
    "研究所",
    "政府",
    "委员会",
    "管委会",
    "办公室",
    "事务所",
    "协会",
    "学会",
    "基金会",
    "合作社",
    "合伙企业",
    "中心",
    "局",
    "厅",
    "委",
    "院",
    "所",
    "厂",
    "店",
    "社",
    "站",
)
_PAREN_RE = re.compile(r"^([^(]+)\(([^)]+)\)$")
_CN_NAME_RE = re.compile(r"^[\u4e00-\u9fff·]{2,4}$")
_PRINCIPAL_RAW_HINTS = ("甲方", "委托方", "委托人", "原告", "申请人", "上诉人", "申请执行人", "申请复议人")
_OPPOSING_RAW_HINTS = ("乙方", "受托方", "对方", "被告", "被申请人", "被上诉人", "被申请执行人")


def _clean(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def _map_status_text(text: str) -> str:
    for alias, code in _STATUS_ALIASES:
        if alias in text:
            return code
    return ""


def normalize_legal_status(
    *,
    raw_status: str,
    legal_status: str = "",
    orig_legal_status: str = "",
    case_type_hint: str = "",
) -> tuple[str, str, list[str]]:
    """返回 ``(legal_status, orig_legal_status, warnings)``。"""
    warnings: list[str] = []
    status = str(legal_status or "").strip().lower()
    if status not in _VALID_STATUSES:
        status = ""
    orig = str(orig_legal_status or "").strip().lower()
    if orig not in _ORIG_STATUSES:
        orig = ""

    raw = _clean(raw_status)
    if raw:
        matched = _PAREN_RE.match(raw)
        outer_text, inner_text = (matched.group(1), matched.group(2)) if matched else (raw, "")
        codes = [_map_status_text(outer_text)]
        if inner_text:
            codes.append(_map_status_text(inner_text))
        for code in codes:
            if not code:
                continue
            if code in _ORIG_STATUSES:
                orig = orig or code
            else:
                status = status or code
        if not any(codes) and not status and not orig:
            warnings.append("有当事人的原文诉讼地位无法映射到系统地位，已留空待人工确认")

    case_type, ok = normalize_case_type(case_type_hint)
    if ok and case_type == "administrative":
        if orig in (LegalStatus.ORIGINAL_PLAINTIFF.value, LegalStatus.ORIGINAL_DEFENDANT.value):
            orig = ""
            warnings.append("行政案件不使用原审原告/原审被告地位，已清除 orig_legal_status")
        if status in (LegalStatus.ORIGINAL_PLAINTIFF.value, LegalStatus.ORIGINAL_DEFENDANT.value):
            status = ""
            warnings.append("行政案件不使用原审地位，已将诉讼地位留空待人工确认")
    return status, orig, warnings


def normalize_case_type_hint(raw: str) -> str:
    value, ok = normalize_case_type(raw)
    return value if ok else ""


def normalize_trial_level_hint(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in _TRIAL_LEVEL_ALIASES:
        return _TRIAL_LEVEL_ALIASES[text]
    lowered = text.lower()
    valid = {choice.value for choice in CaseStage}
    return lowered if lowered in valid else ""


def infer_party_kind(party: DocumentParty) -> str:
    """主体类型推断：声明优先，否则按名称/证照/法代启发式，判断不出返回 unknown。"""
    declared = str(party.kind or "").strip().lower()
    if declared in ("natural", "legal", "non_legal_org"):
        return declared
    name = _clean(party.name)
    credit = _clean(party.credit_code)
    if credit and len(credit) == 18 and credit.startswith("91"):
        return "legal"
    if party.legal_representative or any(marker in name for marker in _LEGAL_MARKERS):
        return "legal"
    if _CN_NAME_RE.match(name) and not credit:
        return "natural"
    return "unknown"


def normalize_agent(agent: DocumentPartyAgent) -> dict[str, Any]:
    firm = str(agent.firm or "").strip()
    role = str(agent.role or "").strip()
    is_lawyer = bool(agent.is_lawyer) or "律师事务所" in firm or "律师" in firm or "律师" in role
    return {"name": str(agent.name or "").strip(), "role": role, "firm": firm, "is_lawyer": is_lawyer}


def match_client(
    *, credit_code: str, name: str, client_lookup: dict[str, tuple[int, str]]
) -> tuple[str, int | None, str]:
    """库内精确匹配：id_number 优先，其次 name。只读，不创建 Client。"""
    code = str(credit_code or "").strip()
    if code and code in client_lookup:
        client_id, label = client_lookup[code]
        return "exact_id", client_id, label
    clean_name = str(name or "").strip()
    if clean_name and clean_name in client_lookup:
        client_id, label = client_lookup[clean_name]
        return "exact_name", client_id, label
    return "none", None, ""


def suggest_side(*, raw_status: str, legal_status: str, orig_legal_status: str) -> str:
    """仅作提示的我方/对方倾向：有原审地位时以原审地位为准（上诉人可能是原审被告）。"""
    for code in (orig_legal_status, legal_status):
        if code:
            if is_plaintiff_side(code):
                return "principal"
            if is_defendant_side(code):
                return "opposing"
    raw = _clean(raw_status)
    if any(hint in raw for hint in _OPPOSING_RAW_HINTS):
        return "opposing"
    if any(hint in raw for hint in _PRINCIPAL_RAW_HINTS):
        return "principal"
    return "unknown"


def normalize_party_extraction(
    extraction: DocumentPartyExtraction, *, client_lookup: dict[str, tuple[int, str]] | None = None
) -> dict[str, Any]:
    """把抽取结果归一化成响应可用的字典结构（不写库）。"""
    lookup = client_lookup or {}
    case_type = normalize_case_type_hint(extraction.case_type_hint)
    parties: list[dict[str, Any]] = []
    warnings: list[str] = list(dict.fromkeys(str(w or "").strip() for w in extraction.warnings if str(w or "").strip()))
    for party in extraction.parties:
        name = str(party.name or "").strip()
        if not name:
            continue
        status, orig, status_warnings = normalize_legal_status(
            raw_status=party.raw_status,
            legal_status=party.legal_status,
            orig_legal_status=party.orig_legal_status,
            case_type_hint=case_type,
        )
        warnings.extend(status_warnings)
        match_kind, client_id, client_label = match_client(
            credit_code=party.credit_code, name=name, client_lookup=lookup
        )
        parties.append(
            {
                "name": name,
                "raw_status": str(party.raw_status or "").strip(),
                "legal_status": status,
                "orig_legal_status": orig,
                "kind": infer_party_kind(party),
                "credit_code": str(party.credit_code or "").strip(),
                "address": str(party.address or "").strip(),
                "legal_representative": str(party.legal_representative or "").strip(),
                "agents": [normalize_agent(agent) for agent in party.agents if str(agent.name or "").strip()],
                "suggested_side": suggest_side(
                    raw_status=party.raw_status, legal_status=status, orig_legal_status=orig
                ),
                "source_quote": str(party.source_quote or "").strip(),
                "confidence": float(party.confidence),
                "match_kind": match_kind,
                "client_id": client_id,
                "client_label": client_label,
            }
        )
    if not parties:
        warnings.append("未识别到任何当事人，请人工添加或换一份更清晰的文书")
    return {
        "document_kind": extraction.document_kind,
        "court_name": str(extraction.court_name or "").strip(),
        "case_number": str(extraction.case_number or "").strip(),
        "case_type_hint": case_type,
        "trial_level_hint": normalize_trial_level_hint(extraction.trial_level_hint),
        "parties": parties,
        "warnings": list(dict.fromkeys(warnings)),
    }
