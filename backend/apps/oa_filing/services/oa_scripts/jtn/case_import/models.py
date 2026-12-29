"""金诚同达 OA 案件导入 - 数据结构。"""

from __future__ import annotations

from dataclasses import dataclass

# re-export 通用数据类（OAListCaseCandidate 已上提到 oa_data_models，此处保留 re-export 兼容原 import 路径）
from apps.oa_filing.services.oa_data_models import (
    OACaseCustomerData,
    OACaseData,
    OACaseInfoData,
    OAConflictData,
    OAListCaseCandidate,
)


@dataclass
class CaseSearchItem:
    """案件搜索结果项。"""

    case_no: str
    keyid: str


@dataclass
class CaseListFormState:
    """案件列表表单状态。"""

    action_url: str
    payload: dict[str, str]


__all__ = [
    "CaseListFormState",
    "CaseSearchItem",
    "OACaseCustomerData",
    "OACaseData",
    "OACaseInfoData",
    "OAConflictData",
    "OAListCaseCandidate",
]
