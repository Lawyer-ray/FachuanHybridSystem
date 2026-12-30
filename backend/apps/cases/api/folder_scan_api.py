"""案件文件夹自动捕获 API。"""

from __future__ import annotations

from uuid import UUID

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.cases.schemas import (
    CaseFolderScanStageIn,
    CaseFolderScanStageOut,
    CaseFolderScanStartIn,
    CaseFolderScanStartOut,
    CaseFolderScanStatusOut,
    CaseFolderScanSubfolderListOut,
)
from apps.cases.services.case.case_access_policy import CaseAccessPolicy
from apps.cases.services.case.case_query_service import CaseQueryService
from apps.cases.services.material.folder_scan_service import CaseFolderScanService
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security import get_request_access_context

router = Router()


def _get_service() -> CaseFolderScanService:
    return CaseFolderScanService()


async def _require_case_access_async(request: HttpRequest, case_id: int) -> None:
    ctx = get_request_access_context(request)
    await sync_to_async(CaseQueryService(access_policy=CaseAccessPolicy()).get_case)(
        case_id=case_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )


async def _require_admin_for_cloud_binding(request: HttpRequest, case_id: int) -> None:
    """云存储绑定的读取/扫描链路属管理员配置面；本地绑定保持仅案件 ACL。

    安全审计 093-be-core-2：否则普通律师可借云绑定经 folder-scan 读取任意启用
    云账号目录与 PDF 文本/文件。
    """
    ctx = get_request_access_context(request)
    from apps.core.security.admin_access import is_admin_user

    if is_admin_user(ctx.user):
        return
    storage_type = await sync_to_async(_get_service().get_binding_storage_type)(case_id=case_id)
    if storage_type != "local":
        from apps.core.exceptions import PermissionDenied

        raise PermissionDenied(message="云存储绑定仅管理员可访问", code="PERMISSION_DENIED")


@router.post("/{case_id}/folder-scan", response=CaseFolderScanStartOut)
@rate_limit_from_settings("TASK", by_user=True)
async def start_case_scan(
    request: HttpRequest, case_id: int, payload: CaseFolderScanStartIn
) -> dict[str, str]:  # pragma: no cover
    await _require_case_access_async(request, case_id)
    await _require_admin_for_cloud_binding(request, case_id)
    ctx = get_request_access_context(request)

    session = await sync_to_async(_get_service().start_scan)(
        case_id=case_id,
        started_by=ctx.user,
        rescan=bool(payload.rescan),
        scan_subfolder=str(payload.scan_subfolder or ""),
        enable_recognition=bool(payload.enable_recognition),
    )
    return {
        "session_id": str(session.id),
        "status": str(session.status),
        "task_id": str(session.task_id or ""),
    }


@router.get("/{case_id}/folder-scan/subfolders", response=CaseFolderScanSubfolderListOut)
async def list_case_scan_subfolders(request: HttpRequest, case_id: int) -> dict[str, object]:  # pragma: no cover
    await _require_case_access_async(request, case_id)
    await _require_admin_for_cloud_binding(request, case_id)
    return await sync_to_async(_get_service().list_scan_subfolders)(case_id=case_id)


@router.get("/{case_id}/folder-scan/{session_id}", response=CaseFolderScanStatusOut)
async def get_case_scan_status(
    request: HttpRequest, case_id: int, session_id: UUID
) -> dict[str, object]:  # pragma: no cover
    await _require_case_access_async(request, case_id)
    await _require_admin_for_cloud_binding(request, case_id)

    service = _get_service()
    session = await sync_to_async(service.get_session)(case_id=case_id, session_id=session_id)
    return await sync_to_async(service.build_status_payload)(session=session)


@router.post("/{case_id}/folder-scan/{session_id}/stage", response=CaseFolderScanStageOut)
@rate_limit_from_settings("TASK", by_user=True)
async def stage_case_scan(  # pragma: no cover
    request: HttpRequest,
    case_id: int,
    session_id: UUID,
    payload: CaseFolderScanStageIn,
) -> dict[str, object]:
    await _require_case_access_async(request, case_id)
    await _require_admin_for_cloud_binding(request, case_id)
    ctx = get_request_access_context(request)

    return await sync_to_async(_get_service().stage_to_attachments)(
        case_id=case_id,
        session_id=session_id,
        items=[item.model_dump() for item in payload.items],
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
