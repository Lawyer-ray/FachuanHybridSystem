from __future__ import annotations

from typing import Any

_ROLE_SIDE: dict[str, str] = {
    "PRINCIPAL": "our",
    "BENEFICIARY": "our",
    "OPPOSING": "opposing",
}

_CASE_SIDE_STATUS: dict[str, dict[str, str]] = {
    "civil": {"our": "plaintiff", "opposing": "defendant"},
    "administrative": {"our": "plaintiff", "opposing": "defendant"},
    "labor": {"our": "applicant", "opposing": "respondent"},
    "intl": {"our": "applicant", "opposing": "respondent"},
    "criminal": {"our": "criminal_defendant", "opposing": "victim"},
}


def default_legal_status_for(case_type: Any, role: Any) -> str:
    """Return a conservative default party status for a contract party."""
    case_key = str(getattr(case_type, "value", case_type) or "").strip().lower()
    role_key = str(getattr(role, "value", role) or "").strip().upper()
    side = _ROLE_SIDE.get(role_key)
    return _CASE_SIDE_STATUS.get(case_key, {}).get(side or "", "")
