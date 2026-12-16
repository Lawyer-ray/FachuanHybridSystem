"""
发票识别 API

提供发票文件上传、识别状态查询和下载接口。
"""

import logging
import mimetypes
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from ninja import File, Router
from ninja.errors import HttpError
from ninja.files import UploadedFile

from apps.core.http.download import content_disposition
from apps.core.http.streaming import build_range_file_response
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.auth import JWTOrSessionAuth

logger = logging.getLogger("apps.invoice_recognition")

router = Router(tags=["发票识别"], auth=JWTOrSessionAuth())


def _batch_envelope(items: list[dict[str, Any]]) -> dict[str, Any]:
    """批量操作结果统一使用标准分页信封（单页语义：page=1，total=len）。"""
    count = len(items)
    return {
        "items": items,
        "total": count,
        "page": 1,
        "page_size": count,
        "total_pages": 1,
    }


@router.post("/quick-recognize")
@rate_limit_from_settings("UPLOAD", by_user=True)
async def quick_recognize(  # pragma: no cover
    request: Any,
    files: list[UploadedFile] = File(...),
) -> dict[str, Any]:
    """快速识别发票文件（不创建任务）"""
    if not files:
        raise HttpError(400, "未提供文件")

    service = _get_quick_recognition_service()

    try:

        @sync_to_async
        def _recognize() -> list[Any]:
            return service.recognize_files(files)  # type: ignore[no-any-return]

        results = await _recognize()
    except Exception as exc:
        logger.exception("快速识别失败: %s", exc)
        raise HttpError(500, "服务器内部错误")

    results_data: list[dict[str, Any]] = []
    for result in results:
        result_dict: dict[str, Any] = {
            "filename": result.filename,
            "success": result.success,
        }

        if result.success and result.data:
            import datetime
            from decimal import Decimal

            def _serialize_value(value: Any) -> Any:
                if isinstance(value, (datetime.datetime, datetime.date)):
                    return str(value)
                if isinstance(value, Decimal):
                    return str(value)
                return value

            result_dict["data"] = {
                "invoice_code": _serialize_value(result.data.invoice_code),
                "invoice_number": _serialize_value(result.data.invoice_number),
                "invoice_date": _serialize_value(result.data.invoice_date),
                "amount": _serialize_value(result.data.amount),
                "tax_amount": _serialize_value(result.data.tax_amount),
                "total_amount": _serialize_value(result.data.total_amount),
                "buyer_name": _serialize_value(result.data.buyer_name),
                "seller_name": _serialize_value(result.data.seller_name),
                "project_name": _serialize_value(result.data.project_name),
                "category": _serialize_value(result.data.category),
            }
        else:
            result_dict["error"] = result.error

        results_data.append(result_dict)

    return _batch_envelope(results_data)


def _get_recognition_service() -> Any:
    from apps.invoice_recognition.services.wiring import get_invoice_recognition_service

    return get_invoice_recognition_service()


def _get_download_service() -> Any:
    from apps.invoice_recognition.services.wiring import get_invoice_download_service

    return get_invoice_download_service()


def _get_quick_recognition_service() -> Any:
    from apps.invoice_recognition.services.wiring import get_quick_recognition_service

    return get_quick_recognition_service()


@router.post("/{task_id}/upload")
@rate_limit_from_settings("UPLOAD", by_user=True)
async def upload_invoices(  # pragma: no cover
    request: Any,
    task_id: int,
    files: list[UploadedFile] = File(...),
) -> dict[str, Any]:
    """多文件上传 + 自动识别"""
    from django.core.exceptions import ObjectDoesNotExist

    from apps.core.exceptions import ValidationException

    service = _get_recognition_service()
    user = getattr(request, "user", None)
    try:
        # 内部同时含 ORM create/save 与长 OCR：走默认 thread_sensitive=True，避免
        # thread_sensitive=False 配连接池时借走连接不归还（同文件 delete_invoice_record 口径）。
        records = await sync_to_async(service.upload_and_recognize)(task_id, files, user=user)
    except ObjectDoesNotExist:
        raise HttpError(404, "任务不存在")
    except ValidationException as exc:
        # 解耦（2026-10-19）：服务层校验错误统一为 ValidationException；
        # 边界转回既有 HttpError(400) 信封，对外 HTTP 行为不变
        raise HttpError(400, str(exc.message)) from None

    record_list: list[dict[str, Any]] = [
        {
            "id": r.id,
            "original_filename": r.original_filename,
            "status": r.status,
            "invoice_code": r.invoice_code,
            "invoice_number": r.invoice_number,
            "is_duplicate": r.is_duplicate,
            "category": r.category,
        }
        for r in records
    ]
    return _batch_envelope(record_list)


@router.delete("/{task_id}/records/{record_id}")
async def delete_invoice_record(
    request: Any,
    task_id: int,
    record_id: int,
) -> dict[str, Any]:
    """删除单张发票记录（原件文件同删，任务合计与分组随之重算）。

    用途：一批票里混进一张不属于本次报销的票（比如开到别家所的），需要单独
    剔掉。直接删记录而不是重传整个任务——重传会把已确认的分组合并全部冲掉。
    """
    from django.core.exceptions import ObjectDoesNotExist

    service = _get_recognition_service()
    user = getattr(request, "user", None)
    try:
        # 删一行记录 + unlink 原件是毫秒级操作：按 test_db_pool_default_off 的口径走默认
        # thread_sensitive=True（thread_sensitive=False 是给 OCR 这类长任务用的，
        # 短 DB 操作配连接池会借走连接不归还）。
        filename = await sync_to_async(service.delete_record)(task_id, record_id, user=user)
    except ObjectDoesNotExist:
        raise HttpError(404, "任务或发票记录不存在") from None
    return {"success": True, "deleted": filename}


@router.get("/{task_id}/status")
def get_task_status(  # pragma: no cover
    request: Any,
    task_id: int,
) -> dict[str, Any]:
    """任务状态 + 发票记录列表"""
    from django.core.exceptions import ObjectDoesNotExist

    service = _get_recognition_service()
    try:
        data = service.get_task_status(task_id, user=getattr(request, "user", None))
    except ObjectDoesNotExist:
        raise HttpError(404, "任务不存在")

    def _serialize(obj: Any) -> Any:
        import datetime
        from decimal import Decimal

        if isinstance(obj, (datetime.datetime, datetime.date)):
            return str(obj)
        if isinstance(obj, Decimal):
            return str(obj)
        if isinstance(obj, dict):
            return {k: _serialize(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_serialize(item) for item in obj]
        return obj

    serialized = _serialize(data)
    assert isinstance(serialized, dict)
    return serialized


@router.get("/{task_id}/download")
@rate_limit_from_settings("EXPORT", by_user=True)
def download_invoices(  # pragma: no cover
    request: Any,
    task_id: int,
    scope: str,
    fmt: str = "zip",
    invoice_id: int | None = None,
    category: str | None = None,
) -> HttpResponseBase:
    """灵活下载：scope=single/category/all，fmt=pdf/zip"""
    from django.core.exceptions import ObjectDoesNotExist

    content_type_map: dict[str, str] = {
        "pdf": "application/pdf",
        "zip": "application/zip",
    }
    if fmt not in content_type_map:
        raise HttpError(400, "无效的 fmt 参数，允许值：pdf/zip")

    download_service = _get_download_service()
    user = getattr(request, "user", None)
    data: bytes = b""
    filename: str = ""

    try:
        if scope == "single":
            if invoice_id is None:
                raise HttpError(400, "scope=single 时必须提供 invoice_id")
            file_path, filename = download_service.download_single(invoice_id, task_id, user=user)
            # 单张返回的是磁盘上的发票原件，与 fmt 无关：Content-Type 按实际文件判定，
            # 走 build_range_file_response 流式下发（支持 Range，不整份读进内存）。
            actual_content_type = mimetypes.guess_type(filename)[0] or mimetypes.guess_type(str(file_path))[0]
            response = build_range_file_response(
                request,
                str(file_path),
                content_type=actual_content_type,
                as_attachment=True,
                filename=filename,
            )
            if response.status_code == 404:
                raise HttpError(404, "发票文件不存在（可能已被清理）")
            return response
        if scope == "category":
            if category is None:
                raise HttpError(400, "scope=category 时必须提供 category")
            data, filename = download_service.download_by_category(task_id, category, fmt, user=user)
        elif scope == "all":
            data, filename = download_service.download_all(task_id, fmt, user=user)
        else:
            raise HttpError(400, "无效的 scope 参数，允许值：single/category/all")
    except ObjectDoesNotExist:
        raise HttpError(404, "任务或发票不存在")
    except (FileNotFoundError, IsADirectoryError) as exc:
        # S40-01（2026-11-23 二轮审计）：原实现只捕 ObjectDoesNotExist，媒体文件被
        # 清理/未落盘（含 file_path="" 的校验失败记录）时 FileNotFoundError /
        # IsADirectoryError 落到全局兜底 → 500「系统错误」；语义应为 404，
        # 且需要与「记录不存在」区分开，告诉用户文件本身没了。
        raise HttpError(404, "发票文件不存在（可能已被清理）") from exc

    response = HttpResponse(data, content_type=content_type_map[fmt])
    # 解耦（2026-10-19）：裸拼改走统一 RFC 5987 实现（中文/特殊字符文件名安全转义）
    response["Content-Disposition"] = content_disposition(filename)
    return response


@router.get("/{task_id}/preview")
def preview_invoice(
    request: HttpRequest,
    task_id: int,
    invoice_id: int,
) -> HttpResponseBase:
    """在浏览器里单独预览一张发票（PDF / 图片 inline 返回，其余转下载）。

    与下载分开成独立路由：预览不该吃掉 ``/download`` 的导出限流额度，
    也要把“文件已被清理”“记录不属于本任务”翻成 404 而非 500。
    """
    from django.core.exceptions import ObjectDoesNotExist

    service = _get_download_service()
    user = getattr(request, "user", None)
    try:
        target = service.build_preview(invoice_id, task_id, user=user)
    except ObjectDoesNotExist:
        raise HttpError(404, "任务或发票不存在") from None
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise HttpError(404, "发票文件不存在（可能已被清理）") from exc

    # Range 支持：浏览器内置 PDF 阅读器会先发 Range 探测，没有 Accept-Ranges
    # 时大文件只能整份缓冲才能翻页。安全头（nosniff / 危险类型强制下载）也走同一入口。
    response = build_range_file_response(
        request,
        str(target.path),
        content_type=target.content_type,
        as_attachment=not target.inline,
        filename=target.filename,
    )
    if response.status_code == 404:
        raise HttpError(404, "发票文件不存在（可能已被清理）")
    return response
