"""微信来件 API：配置 / 扫描 / 台账列表（前缀 `/api/v1/wechat-intake`）。

安全审计 A-05：来件配置 / 全局扫描 / 全所来件台账均属于部署级数据，三个端点统一
要求管理员；``config`` 不回传本机绝对路径与内部审查用户名。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema

from apps.core.security.admin_access import ensure_admin_request, get_request_user

router = Router()


_ADMIN_MESSAGE = "仅管理员可访问微信来件"


def _ensure_admin(request: HttpRequest) -> None:
    ensure_admin_request(request, message=_ADMIN_MESSAGE, code="PERMISSION_DENIED")


class WeChatIntakeScanIn(Schema):
    limit: int = 500
    dry_run: bool = False


class WeChatIntakeRecordOut(Schema):
    id: int
    message_key: str
    username: str
    local_id: int
    file_title: str
    file_path: str
    file_ext: str
    message_timestamp: int
    status: str
    client_id: int | None = None
    client_name: str = ""
    contract_id: int | None = None
    contract_name: str = ""
    contract_log_id: int | None = None
    review_task_id: str | None = None
    folder_subpath: str = ""
    error_message: str = ""
    created_at: str


class WeChatIntakeScanOut(Schema):
    total_file_messages: int = 0
    processed: int = 0
    filed: int = 0
    review_created: int = 0
    review_skipped: int = 0
    unmatched_client: int = 0
    no_contract: int = 0
    no_binding: int = 0
    skipped: int = 0
    failed: int = 0
    items: list[WeChatIntakeRecordOut] = []


class WeChatIntakeRecordsOut(Schema):
    total: int
    items: list[WeChatIntakeRecordOut]


class WeChatIntakeConfigOut(Schema):
    enabled: bool
    messages_path: str
    messages_path_exists: bool
    auto_review: bool
    review_user: str


def _get_intake_service() -> Any:
    from apps.wechat_intake.services.intake_service import WeChatIntakeService

    return WeChatIntakeService()


@router.get("/config", response=WeChatIntakeConfigOut)
async def get_wechat_intake_config(request: HttpRequest) -> Any:
    """当前开关与消息文件是否存在（仅管理员；不返回本机路径与内部用户名）。"""
    _ensure_admin(request)
    service = _get_intake_service()
    data = await sync_to_async(service.config)()
    return WeChatIntakeConfigOut(
        enabled=bool(data.get("enabled")),
        # 脱敏：不回传本机绝对路径与内部审查用户名（安全审计 A-05）
        messages_path="",
        messages_path_exists=bool(data.get("messages_path_exists")),
        auto_review=bool(data.get("auto_review")),
        review_user="",
    )


@router.post("/scan", response=WeChatIntakeScanOut)
async def scan_wechat_intake(request: HttpRequest, payload: WeChatIntakeScanIn | None = None) -> Any:
    """触发全局微信来件扫描（部署级副作用，仅管理员，安全审计 A-05）。"""
    _ensure_admin(request)
    service = _get_intake_service()
    data = payload or WeChatIntakeScanIn()
    user = get_request_user(request)
    return await sync_to_async(service.scan)(user=user, limit=data.limit, dry_run=data.dry_run)


@router.get("/records", response=WeChatIntakeRecordsOut)
async def list_wechat_intake_records(request: HttpRequest, limit: int = 50, status: str | None = None) -> Any:
    """全所微信来件台账（跨客户数据，仅管理员，安全审计 A-05）。"""
    _ensure_admin(request)
    service = _get_intake_service()
    return await sync_to_async(service.list_records)(limit=limit, status=status)
