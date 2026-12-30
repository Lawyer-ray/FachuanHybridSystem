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


class InvoiceTakeoverIn(Schema):
    """申请开票远程接管会话准备入参（与 OpenInvoiceIn 同口径）。"""

    contract_id: int
    site_name: str = DEFAULT_SITE_NAME


class InvoiceTakeoverOut(Schema):
    """申请开票远程接管会话句柄（前端用它接已有会话，不再新建浏览器）。"""

    session_id: str
    status: str
    url: str
    contract_id: int | None = None


class ArchiveTakeoverIn(Schema):
    """归档页远程接管会话准备入参（与 OpenOAIn 同口径）。"""

    contract_id: int
    description: str = "详见卷宗"
    site_name: str = DEFAULT_SITE_NAME


class ArchiveTakeoverOut(Schema):
    """归档页远程接管会话句柄（前端用它接已有会话，不再新建浏览器）。"""

    session_id: str
    status: str
    url: str
    contract_id: int | None = None


class OpenStampIn(Schema):
    case_id: int
    site_name: str = DEFAULT_SITE_NAME


class StampTakeoverOut(Schema):
    """用印远程接管会话句柄（空白表单已在无头页内预填，律师核对后自己保存）。"""

    session_id: str
    status: str
    url: str
    case_id: int | None = None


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
