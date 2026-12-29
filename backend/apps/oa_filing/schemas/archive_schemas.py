"""归档材料提交 API schema。"""

from __future__ import annotations

from datetime import datetime

from ninja import Schema

from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME


class ArchiveApplyIn(Schema):
    file_paths: list[str]
    site_name: str = DEFAULT_SITE_NAME


class OpenOAIn(Schema):
    contract_id: int
    description: str = "详见卷宗"
    site_name: str = DEFAULT_SITE_NAME


class OpenInvoiceIn(Schema):
    contract_id: int
    site_name: str = DEFAULT_SITE_NAME


class OpenStampIn(Schema):
    case_id: int
    site_name: str = DEFAULT_SITE_NAME


class ArchiveLookupOut(Schema):
    contract_id: int
    oa_case_number: str
    contract_name: str
    file_path: str


class ArchiveSessionOut(Schema):
    id: int
    oa_case_number: str
    file_paths: list[str]
    status: str
    error_message: str
    created_at: datetime
