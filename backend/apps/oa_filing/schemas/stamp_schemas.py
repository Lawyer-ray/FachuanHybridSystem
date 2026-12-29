"""盖章申请 API schema。"""

from __future__ import annotations

from datetime import datetime

from ninja import Schema

from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME


class StampApplyIn(Schema):
    file_path: str
    site_name: str = DEFAULT_SITE_NAME


class StampLookupOut(Schema):
    contract_id: int
    oa_case_number: str
    contract_name: str
    file_path: str


class StampSessionOut(Schema):
    id: int
    oa_case_number: str
    file_path: str
    status: str
    error_message: str
    created_at: datetime
