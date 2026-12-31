"""合同文件夹绑定 API。"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema

from apps.contracts.schemas import (
    FolderBindingCreateSchema,
    FolderBindingResponseSchema,
    FolderBrowseEntrySchema,
    FolderBrowseResponseSchema,
)
from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.contracts.api")
router = Router()


class FolderBindingEnsureIn(Schema):
    """`POST /{contract_id}/folder-binding/ensure` 的请求体（整体可空）。

    `name` 省略 = 用合同名当文件夹名；只在服务端允许的根目录下生效，不接受任何路径。
    """

    name: str | None = None


class FolderBindingEnsureOut(Schema):
    """「找到或创建」结果。

    失败也是异常（403/400），`success` 恒为 True，保留它是为了前端统一处理
    「建目录 + 绑定」类响应的形状。`created` 只表示目录是不是**本次新建**的。
    """

    success: bool
    folder_path: str
    created: bool
    message: str


def _get_folder_binding_service() -> Any:
    """
    工厂函数:创建 FolderBindingService 实例

    Returns:
        FolderBindingService 实例
    """
    from apps.contracts.services import FolderBindingService
    from apps.core.dependencies.documents import build_document_template_binding_service

    return FolderBindingService(document_template_binding_service=build_document_template_binding_service())


def _require_contract_access(request: HttpRequest, contract_id: int) -> None:
    from apps.contracts.services.contract import wiring

    ctx = get_request_access_context(request)
    wiring.get_contract_query_facade().get_contract_ctx(contract_id=contract_id, ctx=ctx)


def _require_admin(request: HttpRequest) -> None:
    # 安全审计（2026-10-19）：原实现仅校验 is_authenticated，名不副实（任何登录用户均可
    # 改删文件夹绑定/浏览目录）。收紧为 core 的管理员口径（is_admin / is_superuser）。
    # 前端 frontend/src 无该组端点的实际调用（仅自动生成的 api-schema 类型残留），无正常用户依赖。
    from apps.core.security.admin_access import ensure_admin_request

    ensure_admin_request(request, message="需要管理员权限", code="PERMISSION_DENIED")


@router.post("/{contract_id}/folder-binding", response=FolderBindingResponseSchema)
async def create_folder_binding(
    request: HttpRequest, contract_id: int, data: FolderBindingCreateSchema
) -> Any:  # pragma: no cover
    """
    创建或更新文件夹绑定

    Args:
        contract_id: 合同ID
        data: 绑定数据,包含文件夹路径

    Returns:
        FolderBindingResponseSchema: 绑定信息

    Raises:
        ValidationException: 路径无效或合同不存在

    Requirements: 9.1, 9.4
    """
    _require_admin(request)
    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_folder_binding_service()
    ctx = await sync_to_async(get_request_access_context)(request)

    # Resolve storage_account if provided
    storage_account = None
    if data.storage_account_id and data.storage_type != "local":
        from apps.cloud_storage.account_service import resolve_active_storage_account

        storage_account = await resolve_active_storage_account(data.storage_account_id, data.storage_type)

    binding = await sync_to_async(service.create_binding)(
        owner_id=contract_id,
        folder_path=data.folder_path,
        storage_type=data.storage_type,
        storage_account=storage_account,
    )

    display_path = await sync_to_async(service.format_path_for_display)(binding.folder_path)
    is_accessible = await sync_to_async(service.check_folder_accessible)(binding.folder_path, binding=binding)

    logger.info(
        "contract_folder_binding_upsert",
        extra={
            "action": "contract_folder_binding_upsert",
            "contract_id": contract_id,
            "folder_path": str(getattr(binding, "folder_path", "") or ""),
            "display_path": str(display_path or ""),
            "is_accessible": bool(is_accessible),
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return FolderBindingResponseSchema.from_binding(
        binding,
        is_accessible=is_accessible,
        display_path=display_path,
        path_auto_repaired=False,
    )


@router.post("/{contract_id}/folder-binding/ensure", response=FolderBindingEnsureOut)
async def ensure_folder_binding(
    request: HttpRequest, contract_id: int, data: FolderBindingEnsureIn | None = None
) -> Any:  # pragma: no cover
    """在服务端允许的根目录下「找到或创建」`<root>/<name>` 并绑定为该合同文件夹（幂等）。

    前端「自动建文件夹」的数据源：body 可空（`name` 省略 = 用合同名），已绑定且目录在
    就原样返回（`created=false`），所以重复点不会建出第二层目录。

    权限口径与 bind 完全一致（管理员 + 合同行级 ACL）：演示律师是 superuser，普通律师仍 403。
    建目录 / 路径校验全在 `FolderBindingService.ensure_binding_for_contract`。
    """
    _require_admin(request)
    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_folder_binding_service()
    ctx = await sync_to_async(get_request_access_context)(request)

    result = await sync_to_async(service.ensure_binding_for_contract)(
        contract_id=contract_id,
        name=data.name if data else None,
    )
    binding = result.binding

    logger.info(
        "contract_folder_binding_ensure",
        extra={
            "action": "contract_folder_binding_ensure",
            "contract_id": contract_id,
            "folder_path": str(getattr(binding, "folder_path", "") or ""),
            "folder_created": bool(result.created),
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return FolderBindingEnsureOut(
        success=True,
        folder_path=binding.folder_path,
        created=bool(result.created),
        message=result.message,
    )


@router.get("/{contract_id}/folder-binding", response=FolderBindingResponseSchema | None)
async def get_folder_binding(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """
    获取文件夹绑定信息

    Args:
        contract_id: 合同ID

    Returns:
        Optional[FolderBindingResponseSchema]: 绑定信息,如果未绑定则返回 None

    Requirements: 9.2, 9.4
    """
    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_folder_binding_service()

    binding = await sync_to_async(service.get_binding)(owner_id=contract_id)
    if not binding:
        return None

    # 通过 inode 自动修复路径（如果需要）
    is_accessible, path_auto_repaired = await sync_to_async(service.check_and_repair_path)(binding)

    # 格式化显示路径
    display_path = await sync_to_async(service.format_path_for_display)(binding.folder_path)

    return FolderBindingResponseSchema.from_binding(
        binding,
        is_accessible=is_accessible,
        display_path=display_path,
        path_auto_repaired=path_auto_repaired,
    )


@router.delete("/{contract_id}/folder-binding")
async def delete_folder_binding(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """
    删除文件夹绑定

    Args:
        contract_id: 合同ID

    Returns:
        dict: 删除结果

    Requirements: 9.3, 9.5
    """
    _require_admin(request)
    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_folder_binding_service()

    ctx = await sync_to_async(get_request_access_context)(request)
    success = await sync_to_async(service.delete_binding)(owner_id=contract_id)

    logger.info(
        "contract_folder_binding_delete",
        extra={
            "action": "contract_folder_binding_delete",
            "contract_id": contract_id,
            "success": bool(success),
            "user_id": getattr(getattr(ctx, "user", None), "id", None),
        },
    )

    return {"success": success, "message": "绑定已删除" if success else "绑定不存在"}


@router.get("/folder-browse", response=FolderBrowseResponseSchema)
def browse_folders(  # pragma: no cover
    request: HttpRequest,
    path: str | None = None,
    include_hidden: bool = False,
    storage_type: str = "local",
    storage_account_id: int | None = None,
) -> Any:
    _require_admin(request)
    ctx = get_request_access_context(request)
    from apps.core.filesystem.path_validator import normalize_folder_path

    # 粘贴路径常见外层成对引号：入口先统一规范化，后续浏览逻辑保持裸路径行为不变。
    if path is not None:
        path = normalize_folder_path(path)

    # ── Cloud storage browse ──
    if storage_type and storage_type != "local" and storage_account_id:
        from apps.cloud_storage.browse_helper import browse_cloud_folder

        result = browse_cloud_folder(
            storage_type=storage_type,
            storage_account_id=storage_account_id,
            path=path,
            include_hidden=include_hidden,
        )
        return FolderBrowseResponseSchema(
            browsable=result["browsable"],
            message=result["message"],
            path=result["path"],
            parent_path=result["parent_path"],
            entries=[FolderBrowseEntrySchema(**e) for e in result["entries"]],
            storage_type=result["storage_type"],
        )

    # ── Local filesystem browse (existing logic) ──
    service = _get_folder_binding_service()

    if not path or not str(path).strip():
        # 默认进入用户下载文件夹
        default_path = service.get_default_browse_path()
        if default_path:
            path = str(default_path)
        else:
            # 降级：显示根目录列表
            roots = service.get_browse_roots()
            entries = [FolderBrowseEntrySchema(name=(p.name or str(p)), path=str(p)) for p in roots]
            logger.info(
                "contract_folder_browse_roots",
                extra={
                    "action": "contract_folder_browse_roots",
                    "include_hidden": bool(include_hidden),
                    "roots_count": len(roots),
                    "user_id": getattr(getattr(ctx, "user", None), "id", None),
                },
            )
            return FolderBrowseResponseSchema(
                browsable=True, message=None, path=None, parent_path=None, entries=entries, storage_type="local"
            )

    browsable, browse_message = service.is_browsable_path(str(path))
    if not browsable:
        return FolderBrowseResponseSchema(
            browsable=False,
            message=browse_message,
            path=str(path).strip(),
            parent_path=None,
            entries=[],
            storage_type="local",
        )

    resolved = service.resolve_under_allowed_roots(str(path))
    entries = [
        FolderBrowseEntrySchema(**item) for item in service.list_subdirs(str(path), include_hidden=include_hidden)
    ]
    parent_path = service.compute_parent_path(resolved)

    logger.info(
        "contract_folder_browse",
        extra={
            "action": "contract_folder_browse",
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
def list_cloud_storage_accounts(request: HttpRequest) -> list[dict[str, Any]]:  # pragma: no cover
    """List available cloud storage accounts for folder binding."""
    _require_admin(request)
    from apps.cloud_storage.browse_helper import list_active_cloud_accounts

    return list_active_cloud_accounts()
