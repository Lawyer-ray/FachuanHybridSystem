"""enrich-parties 单测的虚构 provider 假数据与异常构造。"""

from __future__ import annotations

from apps.core.exceptions import ValidationException


def fake_search_result(
    rows: list[tuple[str, str, str, str, str]],
) -> dict[str, object]:
    """rows: (company_id, company_name, legal_person, status, enterprise_type)。"""
    return {
        "data": {
            "items": [
                {
                    "company_id": cid,
                    "company_name": cname,
                    "legal_person": rep,
                    "status": status,
                    "enterprise_type": etype,
                }
                for cid, cname, rep, status, etype in rows
            ]
        },
        "meta": {"provider": "fake-provider"},
    }


def provider_with_missing_key() -> ValidationException:
    return ValidationException(message="fake 未配置", code="PROVIDER_API_KEY_MISSING")
