"""案件文件夹绑定 API"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.cases.schemas import (
    CaseFolderBindingCreateSchema,
    CaseFolderBindingResponseSchema,
    ContractFolderPathSchema,
    FolderBrowseEntrySchema,
    FolderBrowseResponseSchema,
)
from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.cases.api")
router = Router()


def _require_admin(request: HttpRequest) -> None:
    # 安全审计（2026-12-15）：云存储账号/云目录属管理员配置面，收紧为 core 的
    # 管理员口径（is_admin / is_superuser）。本地目录浏览供律师绑定案件文件夹
    # （FolderBindDialog 案件侧走 browseCaseFolders），保留登录即可的产品口径。
    from apps.core.security.admin_access import ensure_admin_request

    ensure_admin_request(request, message="需要管理员权限", code="PERMISSION_DENIED")


def _get_folder_binding_service() -> Any:
    """工厂函数:获取案件文件夹绑定服务"""
    from apps.cases.services import CaseFolderBindingService
    from apps.core.dependencies import (
        build_case_service_with_deps,
        build_client_service,
        build_contract_query_service,
        build_document_service,
    )

    return CaseFolderBindingService(
        document_service=build_document_service(),
        case_service=build_case_service_with_deps(
            contract_service=build_contract_query_service(),
            client_service=build_client_service(),
        ),
    )


async def _require_case_access(request: HttpRequest, case_id: int) -> None:
    """案件行级访问校验（无权时由 CaseQueryService 抛 NotFoundError/PermissionDenied）"""
    ctx = get_request_access_context(request)
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy
    from apps.cases.services.case.case_query_service import CaseQueryService

    await sync_to_async(CaseQueryService(access_policy=CaseAccessPolicy()).get_case)(
        case_id=case_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )


@router.post("/{case_id}/folder-binding", response=CaseFolderBindingResponseSchema)
async def create_folder_binding(
    request: HttpRequest, case_id: int, data: CaseFolderBindingCreateSchema
) -> Any:  # pragma: no cover
    """创建或更新案件文件夹绑定"""
    # 安全审计 093-be-core-2：云存储账号属全局管理员配置资源，非 local 绑定
    # 必须管理员（与同文件 browse_folders 云分支、合同侧 POST 同口径）；
    # local 绑定保持仅案件行级 ACL（普通律师仍可在案件卡绑定本地文件夹）。
    if data.storage_type != "local":
        _require_admin(request)

    service = _get_folder_binding_service()
    ctx = get_request_access_context(request)

    # 云存储账号解析下沉在 service（API 层不直接摸 ORM）
    storage_account = None
    if data.storage_account_id and data.storage_type != "local":
        storage_account = await sync_to_async(service.resolve_storage_account)(
            data.storage_account_id, data.storage_type, user=ctx.user
        )

    binding = await sync_to_async(service.create_binding_ctx)(
        case_id=case_id,
        folder_path=data.folder_path,
        ctx=ctx,
        storage_type=data.storage_type,
        storage_account=storage_account,
    )
    is_accessible: bool = await sync_to_async(
        lambda: service.check_folder_accessible(binding.resolved_folder_path, binding=binding),
    )()
    display_path: str = await sync_to_async(
        lambda: service.format_path_for_display(binding.resolved_folder_path),
    )()

    logger.info(
        "case_folder_binding_upsert",
        extra={
            "action": "case_folder_binding_upsert",
            "case_id": case_id,
            "folder_path": str(getattr(binding, "folder_path", "") or ""),
            "display_path": str(display_path or ""),
            "is_accessible": bool(is_accessible),
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return CaseFolderBindingResponseSchema.from_binding(
        binding,
        is_accessible=is_accessible,
        display_path=display_path,
    )


@router.get("/{case_id}/folder-binding", response=CaseFolderBindingResponseSchema | None)
async def get_folder_binding(
    request: HttpRequest, case_id: int
) -> CaseFolderBindingResponseSchema | None:  # pragma: no cover
    """获取案件文件夹绑定信息

    自动修复链路：
    1. 先修复合同文件夹路径（通过 inode BFS 搜索）
    2. 再检查案件 resolved_folder_path 是否可达
    """
    service = _get_folder_binding_service()
    ctx = get_request_access_context(request)

    binding = await sync_to_async(service.get_binding_ctx)(case_id=case_id, ctx=ctx)

    if not binding:
        return None

    # 先尝试修复合同文件夹路径（合同路径修复后，案件的 resolved_folder_path 自动更新）
    contract_auto_repaired = await sync_to_async(service.check_and_repair_contract_path)(binding)

    is_accessible: bool = await sync_to_async(
        lambda: service.check_folder_accessible(binding.resolved_folder_path, binding=binding),
    )()
    display_path: str = await sync_to_async(
        lambda: service.format_path_for_display(binding.resolved_folder_path),
    )()

    return CaseFolderBindingResponseSchema.from_binding(
        binding,
        is_accessible=is_accessible,
        display_path=display_path,
        path_auto_repaired=contract_auto_repaired,
    )


@router.delete("/{case_id}/folder-binding")
async def delete_folder_binding(request: HttpRequest, case_id: int) -> dict[str, bool | str]:  # pragma: no cover
    """删除案件文件夹绑定"""
    service = _get_folder_binding_service()
    ctx = get_request_access_context(request)

    # 安全审计 093-be-core-2：删除云存储绑定属管理员配置面（本地绑定保持案件 ACL）
    existing = await sync_to_async(service.get_binding_ctx)(case_id=case_id, ctx=ctx)
    if existing is not None and str(getattr(existing, "storage_type", "local") or "local") != "local":
        _require_admin(request)

    success: bool = await sync_to_async(service.delete_binding_ctx)(case_id=case_id, ctx=ctx)

    logger.info(
        "case_folder_binding_delete",
        extra={
            "action": "case_folder_binding_delete",
            "case_id": case_id,
            "success": bool(success),
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return {"success": success, "message": "文件夹绑定删除成功" if success else "未找到绑定记录"}


@router.get("/{case_id}/contract-folder-path", response=ContractFolderPathSchema)
async def get_contract_folder_path(request: HttpRequest, case_id: int) -> ContractFolderPathSchema:  # pragma: no cover
    """获取案件关联合同的文件夹路径"""
    await _require_case_access(request, case_id)
    service = _get_folder_binding_service()
    ctx = get_request_access_context(request)

    folder_path = await sync_to_async(service.get_contract_folder_path)(case_id)

    logger.info(
        "case_contract_folder_path",
        extra={
            "action": "case_contract_folder_path",
            "case_id": case_id,
            "has_folder_path": folder_path is not None,
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return ContractFolderPathSchema(folder_path=folder_path)


@router.get("/folder-browse", response=FolderBrowseResponseSchema)
async def browse_folders(  # pragma: no cover
    request: HttpRequest,
    path: str | None = None,
    include_hidden: bool = False,
    storage_type: str = "local",
    storage_account_id: int | None = None,
) -> Any:
    service = _get_folder_binding_service()
    ctx = get_request_access_context(request)
    await sync_to_async(service.require_admin)(ctx)

    from apps.core.filesystem.path_validator import normalize_folder_path

    # 粘贴路径常见外层成对引号：入口先统一规范化，后续浏览逻辑保持裸路径行为不变。
    if path is not None:
        path = normalize_folder_path(path)

    # ── Cloud storage browse ──
    if storage_type and storage_type != "local" and storage_account_id:
        _require_admin(request)
        from apps.cloud_storage.browse_helper import browse_cloud_folder

        result = await sync_to_async(
            lambda: browse_cloud_folder(
                storage_type=storage_type,
                storage_account_id=storage_account_id,
                path=path,
                include_hidden=include_hidden,
            ),
        )()
        return FolderBrowseResponseSchema(
            browsable=result["browsable"],
            message=result["message"],
            path=result["path"],
            parent_path=result["parent_path"],
            entries=[FolderBrowseEntrySchema(**e) for e in result["entries"]],
            storage_type=result["storage_type"],
        )

    # ── Local filesystem browse (existing logic) ──
    if not path or not str(path).strip():
        default_path = await sync_to_async(service.get_default_browse_path)()
        if default_path:
            path = str(default_path)
        else:
            roots = await sync_to_async(service.get_browse_roots)()
            entries = [FolderBrowseEntrySchema(name=(p.name or str(p)), path=str(p)) for p in roots]
            logger.info(
                "case_folder_browse_roots",
                extra={
                    "action": "case_folder_browse_roots",
                    "include_hidden": bool(include_hidden),
                    "roots_count": len(roots),
                    "user_id": getattr(getattr(ctx, "user", None), "id", None),
                },
            )
            return FolderBrowseResponseSchema(
                browsable=True, message=None, path=None, parent_path=None, entries=entries, storage_type="local"
            )

    browsable, browse_message = await sync_to_async(service.is_browsable_path)(str(path))
    if not browsable:
        return FolderBrowseResponseSchema(
            browsable=False,
            message=browse_message,
            path=str(path).strip(),
            parent_path=None,
            entries=[],
            storage_type="local",
        )

    resolved = await sync_to_async(service.resolve_under_allowed_roots)(str(path))
    raw_entries = await sync_to_async(
        lambda: service.list_subdirs(str(path), include_hidden=include_hidden),
    )()
    entries = [FolderBrowseEntrySchema(**item) for item in raw_entries]
    parent_path = await sync_to_async(service.compute_parent_path)(resolved)

    logger.info(
        "case_folder_browse",
        extra={
            "action": "case_folder_browse",
            "path": str(path).strip(),
            "resolved_path": str(resolved),
            "include_hidden": bool(include_hidden),
            "entries_count": len(entries),
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return FolderBrowseResponseSchema(
        browsable=True, message=None, path=str(resolved), parent_path=parent_path, entries=entries, storage_type="local"
    )


@router.get("/cloud-storage-accounts")
async def list_cloud_storage_accounts(request: HttpRequest) -> list[dict[str, Any]]:  # pragma: no cover
    """List available cloud storage accounts for folder binding."""
    from apps.cloud_storage.browse_helper import list_active_cloud_accounts

    _require_admin(request)
    return await sync_to_async(list_active_cloud_accounts)()
