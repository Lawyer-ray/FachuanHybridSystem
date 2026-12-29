"""案件绑定文件夹浏览 + 目录管理 API（前端办案详情页「文件夹视图」数据源）。

端点均为案件 ACL 同口径：浏览（列某一层 / 预览单文件）只读；管理
（新建文件夹 / 拖拽上传 / 重命名）写的是用户本地绑定目录，不进 media 仓库。
挂载进 cases router 后与全局一致走 ``JWTOrSessionAuth``
（Bearer 头 / ``?ticket=`` 短时票据 / Session）——前端用
``POST /api/v1/download-ticket`` 换票后 ``window.open`` 即可预览。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from asgiref.sync import sync_to_async
from django.http import FileResponse, HttpRequest
from django.utils.http import http_date
from ninja import Router

from apps.cases.schemas import (
    CaseFolderCopyIn,
    CaseFolderEntriesResponseSchema,
    CaseFolderEntryNameIn,
    CaseFolderPathIn,
    CaseFolderSaveOut,
)
from apps.core.http.download import content_disposition
from apps.core.http.streaming import resolve_inline_content_type
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.cases.api")
router = Router()

# 单文件预览的安全口径（B-INJ-04）：只有 PDF / 位图等安全类型 inline，其余一律
# application/octet-stream + attachment；判定统一收敛在 core.http.streaming
# （含 .xht/.svgz/.shtml/.mht/.mhtml/.hta 等扩展名与危险 Content-Type）。响应带
# X-Content-Type-Options: nosniff，避免浏览器按内容嗅探回 HTML/XHTML。


def _get_folder_browse_service() -> Any:
    from apps.cases.services.material.case_folder_browse_service import CaseFolderBrowseService

    return CaseFolderBrowseService()


async def _ensure_not_multi_lane(request: HttpRequest, endpoint: str) -> None:
    """R2-11：案件文件夹落盘写端点统一过「多栏并答拒写」闸门（409）。"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    await ensure_request_not_multi_lane(request, endpoint=endpoint)


async def _call_service(method: str, request: HttpRequest, case_id: int, **kwargs: Any) -> Any:
    """统一：ACL 上下文提取 + sync service 调用（案件 ACL 在 service 内）。"""
    service = _get_folder_browse_service()
    ctx = get_request_access_context(request)
    fn = getattr(service, method)
    return await sync_to_async(fn)(
        owner_id=case_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
        **kwargs,
    )


@router.get("/{case_id}/folder-entries", response=CaseFolderEntriesResponseSchema)
async def list_case_folder_entries(request: HttpRequest, case_id: int, subpath: str = "") -> Any:
    """列出案件绑定文件夹下某一层的子文件夹与文件（非递归，不含隐藏项）。"""
    return await _call_service("list_entries", request, case_id, subpath=subpath)


@router.get("/{case_id}/folder-file")
async def open_case_folder_file(request: HttpRequest, case_id: int, subpath: str) -> FileResponse:
    """内联预览（或下载）绑定文件夹内的单个文件。"""
    abs_path: Path = await _call_service("resolve_file", request, case_id, subpath=subpath)

    content_type, force_download = resolve_inline_content_type(abs_path)

    logger.info(
        "case_folder_file_open",
        extra={"action": "case_folder_file_open", "case_id": case_id, "file_name": abs_path.name},
    )
    response = FileResponse(open(abs_path, "rb"), content_type=content_type)
    response["Content-Disposition"] = content_disposition(abs_path.name, inline=not force_download)
    response["X-Content-Type-Options"] = "nosniff"
    # 写回乐观锁需要原文件真实 mtime；HTTP 日期头是秒级 RFC-1123。
    response["Last-Modified"] = http_date(abs_path.stat().st_mtime)
    return response


@router.post("/{case_id}/folder-mkdir")
async def create_case_folder(request: HttpRequest, case_id: int, data: CaseFolderEntryNameIn) -> Any:
    """在 subpath（空 = 绑定根）下新建子文件夹。"""
    await _ensure_not_multi_lane(request, "cases.folder_mkdir")
    return await _call_service("mkdir", request, case_id, subpath=data.subpath, name=data.name)


@router.post("/{case_id}/folder-upload")
@rate_limit_from_settings("UPLOAD", by_user=True)
async def upload_case_folder_files(request: HttpRequest, case_id: int, subpath: str = "") -> Any:
    """拖拽 / 多文件上传到 subpath 目录（multipart 字段名 files，同名自动加序号）。"""
    await _ensure_not_multi_lane(request, "cases.folder_upload")
    files = request.FILES.getlist("files") if hasattr(request, "FILES") else []
    return await _call_service("save_uploads", request, case_id, subpath=subpath, files=files)


async def _read_single_upload(request: HttpRequest) -> bytes:
    """读取 multipart 字段 `file` 的单个上传字节（与合同 folder-save 同口径）。"""
    from apps.core.exceptions import ValidationException

    files = request.FILES.getlist("file") if hasattr(request, "FILES") else []
    if not files:
        raise ValidationException(message="未收到文件内容", errors={"file": "空"})
    f = files[0]

    def _read() -> bytes:
        f.seek(0)
        data: bytes = f.read()
        return data

    return await sync_to_async(_read, thread_sensitive=True)()


@router.post("/{case_id}/folder-save", response=CaseFolderSaveOut)
@rate_limit_from_settings("UPLOAD", by_user=True)
async def save_case_folder_file(
    request: HttpRequest,
    case_id: int,
    subpath: str,
    expect_mtime: float | None = None,
) -> Any:
    """原地覆写案件绑定文件夹内的已有文件（带 expect_mtime 乐观锁，409 冲突保护）。"""
    await _ensure_not_multi_lane(request, "cases.folder_save")
    data = await _read_single_upload(request)
    return await _call_service(
        "save_file_content",
        request,
        case_id,
        subpath=subpath,
        data=data,
        expect_mtime=expect_mtime,
    )


@router.post("/{case_id}/folder-rename")
async def rename_case_folder_entry(request: HttpRequest, case_id: int, data: CaseFolderEntryNameIn) -> Any:
    """重命名 subpath 指向的文件或文件夹（new_name 同目录内生效）。"""
    await _ensure_not_multi_lane(request, "cases.folder_rename")
    return await _call_service("rename", request, case_id, subpath=data.subpath, new_name=data.name)


@router.post("/{case_id}/folder-copy")
async def copy_case_folder_entry(request: HttpRequest, case_id: int, data: CaseFolderCopyIn) -> Any:
    """复制文件/文件夹到目标目录（同名自动加序号；不覆盖既有文件）。"""
    await _ensure_not_multi_lane(request, "cases.folder_copy")
    return await _call_service("copy_entry", request, case_id, subpath=data.subpath, dest_subpath=data.dest_subpath)


@router.post("/{case_id}/folder-delete")
async def delete_case_folder_entry(request: HttpRequest, case_id: int, data: CaseFolderPathIn) -> Any:
    """删除 = 移入绑定根下 _已删除/（带时间戳，可恢复），不做物理删除。"""
    await _ensure_not_multi_lane(request, "cases.folder_delete")
    return await _call_service("delete_entry", request, case_id, subpath=data.subpath)
