"""图片自动旋转 API"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import weakref
from types import SimpleNamespace
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.core.files.uploadedfile import UploadedFile
from django.http import HttpRequest
from ninja import Router

from apps.core.infrastructure.db_workers import parallel_db
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.admin_access import is_admin_user
from apps.core.security.auth import JWTOrSessionAuth
from apps.image_rotation.services.ocr_policy import DEFAULT_OCR_PROVIDER, ocr_service_kwargs, resolve_ocr_provider

logger = logging.getLogger("apps.image_rotation")

router = Router(tags=["图片旋转"], auth=JWTOrSessionAuth())

# 安全审计 151-be-image_rotation-3：单请求批处理条目硬上限，
# 防一次请求放大为数百次 OCR/LLM 外发调用（绕过按请求计数的限流）。
_MAX_BATCH_ITEMS = 20

# 解耦（2026-10-19）：校验统一改走扩展名白名单（客户端自报 content_type 可伪造），
# 与原 MIME 白名单一一对应（tiff 兼容 .tif/.tiff 两种写法）
_ALLOWED_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"})
_MAX_UPLOAD_SIZE = 20 * 1024 * 1024  # 20MB

# 并发上限（每进程）：uvicorn 四 worker 时总配额是 4×8，不是全局 8
_IMAGE_MAX_CONCURRENCY = 8
# S27-16（2026-11-23 二轮审计）：原实现是模块级 `_IMAGE_SEM = asyncio.Semaphore(8)`，
# 首个事件循环上争夺后即绑定该 loop——pytest-asyncio（每用例一个新 loop）或
# `asyncio.run()` 驱动的调用会报 "... is bound to a different event loop"（500）。
# 现在按当前事件循环惰性取一份信号量（每 loop 一个），语义不变。
_IMAGE_SEM_BY_LOOP: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _image_sem() -> asyncio.Semaphore:
    """取当前事件循环对应的图片处理信号量（每 loop 一份，详见上方 S27-16）。"""
    loop = asyncio.get_running_loop()
    sem = _IMAGE_SEM_BY_LOOP.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_IMAGE_MAX_CONCURRENCY)
        _IMAGE_SEM_BY_LOOP[loop] = sem
    return sem


def _validate_image_file(file_obj: UploadedFile) -> None:
    """验证上传的图片文件类型和大小（解耦（2026-10-19）：委托 storage_service.validate_upload）。"""
    from apps.core.services.storage_service import validate_upload

    validate_upload(
        file_obj,
        allowed_extensions=_ALLOWED_IMAGE_EXTENSIONS,
        max_size_bytes=_MAX_UPLOAD_SIZE,
    )


def _validate_batch_size(items: list[Any], *, field: str = "items") -> None:
    """批处理数组入参硬上限（超限 400，不进入 OCR/LLM）。"""
    from apps.core.exceptions import ValidationException

    if len(items) > _MAX_BATCH_ITEMS:
        raise ValidationException(
            message=f"{field} 数量超过上限 {_MAX_BATCH_ITEMS}",
            code="BATCH_TOO_LARGE",
            errors={"max": _MAX_BATCH_ITEMS, "actual": len(items)},
        )


def _body(request: HttpRequest) -> dict[str, Any]:
    """解析 JSON 请求体；格式非法时按 400 拒绝而非裸抛 500。"""
    from apps.core.exceptions import ValidationException

    try:
        return cast(dict[str, Any], json.loads(request.body or b"{}"))
    except json.JSONDecodeError as exc:
        raise ValidationException(f"请求体不是合法 JSON：{exc.msg}", code="INVALID_JSON") from exc


def _decode_image_data(data: str) -> bytes:
    """从 Base64 字符串（可带 data URL 前缀）解码为字节数据。"""
    if "," in data:
        data = data.split(",", 1)[1]
    return base64.b64decode(data)


def _read_and_encode(file_obj: UploadedFile) -> str:
    """同步读取上传文件并 Base64 编码；async 视图经 asyncio.to_thread 调用。"""
    return base64.b64encode(file_obj.read()).decode("utf-8")


def _get_pdf_service() -> Any:
    from apps.image_rotation.services.pdf_extraction_service import PDFExtractionService

    return PDFExtractionService()


def _get_rotation_service() -> Any:
    from apps.image_rotation.services.facade import ImageRotationService

    return ImageRotationService()


def _get_rename_service() -> Any:
    from apps.image_rotation.services.auto_rename_service import AutoRenameService

    return AutoRenameService()


@router.post("/extract-pdf-fast")
@rate_limit_from_settings("UPLOAD", by_user=True)
async def extract_pdf_fast(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    payload = _body(request)
    filename: str = payload.get("filename", "file.pdf")
    data: str = payload.get("data", "")
    if not data:
        from apps.core.exceptions import ValidationException

        # 与同 router 的 detect_page_orientation 一致：缺参走 ValidationException(400)，
        # 不再把参数化失败伪装成 200 + success:false
        raise ValidationException("缺少 data 参数", code="MISSING_DATA")
    from apps.core.exceptions import ExternalServiceError

    try:
        service = _get_pdf_service()
        return cast(
            dict[str, Any],
            await sync_to_async(service.extract_pages)(data, filename),
        )
    except Exception as exc:
        # 不得把 str(exc) 回显给客户端（内部异常细节外泄）；交全局异常体系返回真实失败
        logger.exception("extract_pdf_fast 失败: %s", exc)
        raise ExternalServiceError("PDF 页面提取失败，请稍后重试", code="PDF_EXTRACT_FAILED") from exc


@router.post("/detect-page-orientation")
@rate_limit_from_settings("OCR", by_user=True)
async def detect_page_orientation(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    payload = _body(request)
    data: str = payload.get("data", "")
    if not data:
        from apps.core.exceptions import ValidationException

        raise ValidationException("缺少 data 参数", code="MISSING_DATA")
    from apps.core.exceptions import ExternalServiceError

    try:
        t0 = time.perf_counter()
        service = _get_pdf_service()
        result = cast(
            dict[str, Any],
            await sync_to_async(service.detect_single_page_orientation)(data),
        )
    except Exception as exc:
        # 检测失败不能回退成 {rotation: 0}：那等于谎报「确认无需旋转」，
        # 错误会静默固化进导出产物。交给全局异常体系返回真实失败。
        logger.exception("detect_page_orientation 失败: %s", exc)
        raise ExternalServiceError(
            "页面方向检测失败，请稍后重试或手动确认方向", code="ORIENTATION_DETECT_FAILED"
        ) from exc
    if result.get("error") or result.get("method") == "error":
        # PDFExtractionService 内部兜底会返回 rotation=0 + error 标记，这里不能再当成功吞掉
        logger.error("detect_page_orientation 服务内部失败: %s", result.get("error"))
        raise ExternalServiceError("页面方向检测失败，请稍后重试或手动确认方向", code="ORIENTATION_DETECT_FAILED")
    result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return result


@router.post("/detect-orientation")
@rate_limit_from_settings("OCR", by_user=True)
async def detect_orientation(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    payload = _body(request)
    images: list[dict[str, Any]] = payload.get("images", [])
    method: str = payload.get("method", "onnx")  # "onnx" | "ocr_voting"
    if not images:
        return {"success": False, "results": []}
    _validate_batch_size(images, field="images")
    total_start = time.perf_counter()

    async def _process_image(img: dict[str, Any]) -> dict[str, Any]:
        async with _image_sem():
            try:
                image_bytes = _decode_image_data(img.get("data", ""))
                t0 = time.perf_counter()
                if method == "ocr_voting":
                    from apps.image_rotation.services.orientation.service import OrientationDetectionService

                    result = await sync_to_async(OrientationDetectionService().detect_orientation_with_text)(
                        image_bytes
                    )
                else:
                    from apps.image_rotation.services.orientation.onnx_service import get_onnx_orientation_service

                    result = await sync_to_async(get_onnx_orientation_service().detect_orientation)(image_bytes)
                result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                result["filename"] = img.get("filename", "")
                return result
            except Exception as exc:
                logger.exception("detect_orientation 失败: %s", exc)
                return {
                    "filename": img.get("filename", ""),
                    "rotation": 0,
                    "confidence": 0,
                    "ocr_text": "",
                    "elapsed_ms": 0,
                    # 显式失败标记：区分「检测结果为 0 度」与「检测失败回退 0」
                    "error": str(exc),
                }

    results = await asyncio.gather(*[_process_image(img) for img in images])
    total_elapsed_ms = round((time.perf_counter() - total_start) * 1000, 1)
    return {"success": True, "results": list(results), "total_elapsed_ms": total_elapsed_ms}


@router.post("/extract-text")
@rate_limit_from_settings("OCR", by_user=True)
async def extract_text(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """提取图片文字（不检测方向），用于 OCR 重命名。"""
    payload = _body(request)
    images: list[dict[str, Any]] = payload.get("images", [])
    if not images:
        return {"success": True, "results": []}
    _validate_batch_size(images, field="images")
    # 安全审计 151-be-image_rotation-1：provider 不再任意透传，只认白名单；
    # 本地模式开关强制 local，非管理员请求云端降级为 local（fail-safe）。
    provider = resolve_ocr_provider(payload.get("provider", DEFAULT_OCR_PROVIDER), user=_actor(request))

    from apps.automation.services.ocr.ocr_service import OCRService

    ocr = OCRService(**ocr_service_kwargs(provider))

    async def _extract_one(img: dict[str, Any]) -> dict[str, Any]:
        async with _image_sem():
            try:
                image_bytes = _decode_image_data(img.get("data", ""))
                # OCR 会读取系统配置；parallel_db 归还连接并保留 Semaphore(8)+gather 的并发。
                # 默认值会把所有调用串到单一共享线程（PaddleOCR 路径内部
                # time.sleep 轮询最长 120s，会造成进程级队头阻塞）。
                text_result = await parallel_db(ocr.extract_text)(image_bytes)
                return {
                    "filename": img.get("filename", ""),
                    "ocr_text": text_result.text,
                    "raw_texts": text_result.raw_texts,
                }
            except Exception as exc:
                logger.exception("extract_text 失败: %s", exc)
                return {
                    "filename": img.get("filename", ""),
                    "ocr_text": "",
                    "raw_texts": [],
                    # 显式失败标记：空文本可能是「无文字」也可能是「识别失败」
                    "error": str(exc),
                }

    results = await asyncio.gather(*[_extract_one(img) for img in images])
    return {"success": True, "results": list(results)}


@router.post("/suggest-rename")
@rate_limit_from_settings("LLM", by_user=True)
async def suggest_rename(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    payload = _body(request)
    items: list[dict[str, Any]] = payload.get("items", [])
    if not items:
        return {"success": True, "suggestions": []}
    _validate_batch_size(items, field="items")
    try:
        service = _get_rename_service()
        requests = []
        for i in items:
            ns = SimpleNamespace(
                filename=i["filename"],
                ocr_text=i.get("ocr_text", ""),
            )
            # 可选的高精度 OCR 参数
            image_data_b64: str = i.get("image_data", "")
            if image_data_b64:
                try:
                    ns.image_data = base64.b64decode(image_data_b64)
                    ns.rotation = int(i.get("rotation", 0))
                except (TypeError, ValueError):
                    logger.warning("image_data Base64 解码失败: %s", i.get("filename", ""))
            requests.append(ns)
        suggestions = await sync_to_async(service.suggest_rename_batch)(requests)
        return {
            "success": True,
            "suggestions": [
                {
                    "original_filename": s.original_filename,
                    "suggested_filename": s.suggested_filename,
                    "date": s.date,
                    "amount": s.amount,
                    "success": s.success,
                    "error": getattr(s, "error", None),
                }
                for s in suggestions
            ],
        }
    except Exception as exc:
        logger.exception("suggest_rename 失败: %s", exc)
        return {"success": False, "message": str(exc), "suggestions": []}


def _resolve_export_job_id(request: HttpRequest, raw_job_id: Any) -> str | None:
    """导出时把文件绑定到指定任务（必须属当前用户），防导出 URL 无归属/可别名。"""
    if raw_job_id in (None, ""):
        return None
    job = _get_job_service().get_job(str(raw_job_id), user=_actor(request))
    return str(job.id)


@router.post("/export-pdf")
@rate_limit_from_settings("EXPORT", by_user=True)
async def export_pdf(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    content_type = request.content_type or ""

    if "multipart/form-data" in content_type:
        return await _handle_multipart_export_pdf_async(request)
    else:
        payload = _body(request)
        pages: list[dict[str, Any]] = payload.get("pages", [])
        paper_size: str = payload.get("paper_size", "original")
        if not pages:
            return {"success": False, "message": "没有页面数据"}
        try:
            job_id = _resolve_export_job_id(request, payload.get("job_id"))
            return cast(
                dict[str, Any],
                await asyncio.to_thread(_get_rotation_service().export_as_pdf, pages, paper_size, job_id),
            )
        except Exception as exc:
            logger.exception("export_pdf 失败: %s", exc)
            return {"success": False, "message": str(exc)}


async def _handle_multipart_export_pdf_async(request: HttpRequest) -> dict[str, Any]:
    """异步处理 multipart/form-data 格式的 PDF 导出请求"""
    try:
        paper_size = request.POST.get("paper_size", "original")
        job_id = _resolve_export_job_id(request, request.POST.get("job_id"))

        pages = []
        for key in request.FILES:
            if key.startswith("page_"):
                idx = key.split("_")[1]
                file_obj: UploadedFile = request.FILES[key]  # type: ignore[assignment]
                _validate_image_file(file_obj)
                filename = request.POST.get(f"filename_{idx}", file_obj.name)

                image_data = await asyncio.to_thread(_read_and_encode, file_obj)
                rotation = int(request.POST.get(f"rotation_{idx}", "0") or "0")
                pages.append(
                    {
                        "filename": filename,
                        "data": image_data,
                        "rotation": rotation,
                    }
                )

        if not pages:
            return {"success": False, "message": "没有页面数据"}

        return cast(
            dict[str, Any],
            await asyncio.to_thread(_get_rotation_service().export_as_pdf, pages, paper_size, job_id),
        )
    except Exception as exc:
        logger.exception("multipart export-pdf 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.post("/export")
@rate_limit_from_settings("EXPORT", by_user=True)
def export_images(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    content_type = request.content_type or ""

    if "multipart/form-data" in content_type:
        return _handle_multipart_export(request)
    else:
        payload = _body(request)
        images: list[dict[str, Any]] = payload.get("images", [])
        paper_size: str = payload.get("paper_size", "original")
        rename_map: dict[str, str] | None = payload.get("rename_map")
        if not images:
            return {"success": False, "message": "没有图片数据"}
        try:
            job_id = _resolve_export_job_id(request, payload.get("job_id"))
            return cast(dict[str, Any], _get_rotation_service().export_images(images, paper_size, rename_map, job_id))
        except Exception as exc:
            logger.exception("export_images 失败: %s", exc)
            return {"success": False, "message": str(exc)}


def _handle_multipart_export(request: HttpRequest) -> dict[str, Any]:
    """处理 multipart/form-data 格式的导出请求"""
    try:
        paper_size = request.POST.get("paper_size", "original")
        job_id = _resolve_export_job_id(request, request.POST.get("job_id"))
        rename_map_json = request.POST.get("rename_map")
        rename_map = json.loads(rename_map_json) if rename_map_json else None

        images = []
        for key in request.FILES:
            if key.startswith("image_"):
                idx = key.split("_")[1]
                file_obj: UploadedFile = request.FILES[key]  # type: ignore[assignment]
                _validate_image_file(file_obj)
                filename = request.POST.get(f"filename_{idx}", file_obj.name)
                format_type = request.POST.get(f"format_{idx}", "jpeg")

                image_data = _read_and_encode(file_obj)
                rotation = int(request.POST.get(f"rotation_{idx}", "0") or "0")
                images.append(
                    {
                        "filename": filename,
                        "data": image_data,
                        "format": format_type,
                        "rotation": rotation,
                    }
                )

        if not images:
            return {"success": False, "message": "没有图片数据"}

        return cast(dict[str, Any], _get_rotation_service().export_images(images, paper_size, rename_map, job_id))
    except Exception as exc:
        logger.exception("multipart 导出失败: %s", exc)
        return {"success": False, "message": str(exc)}


# ---------------------------------------------------------------------------
# 历史任务端点
# ---------------------------------------------------------------------------


def _get_job_service() -> Any:
    """历史任务服务（模块级函数集合）。

    2026-11-23 审计修复：原 `ImageRotationJobService` 是**空类**（静态方法棘轮下沉后
    方法全部搬到模块级，类体只剩注释），而这里 `return ImageRotationJobService()`
    再调用 `.list_jobs()/.get_job()/.delete_job()` —— 8 个 `/jobs*` 端点必然
    `AttributeError` 500，且全部带 `# pragma: no cover` 所以测试与覆盖率都看不见。
    现在直接返回模块，与 apps/oa_filing、apps/pdf_splitting 等「模块级纯函数」范式一致。
    """
    from apps.image_rotation.services import job_service

    return job_service


def _actor(request: HttpRequest) -> Any:
    """归属过滤用的操作者；未登录返回 None（服务层仅在传入 user 时按属主收敛）。"""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return user


def _serialize_job(job: Any) -> dict[str, Any]:
    return {
        "id": str(job.id),
        "name": job.name,
        "display_name": job.name or "未命名任务",
        "status": job.status,
        "total_pages": job.total_pages,
        "has_export_zip": bool(job.export_zip_url),
        "has_export_pdf": bool(job.export_pdf_url),
        "created_at": job.created_at.isoformat() if job.created_at else "",
    }


def _serialize_page(page: Any) -> dict[str, Any]:
    return {
        "id": str(page.id),
        "original_filename": page.original_filename,
        "source_image_url": page.source_image.url if page.source_image else "",
        "page_number": page.page_number,
        "detected_rotation": page.detected_rotation,
        "onnx_rotation": getattr(page, "onnx_rotation", 0),
        "detection_confidence": round(page.detection_confidence, 4),
        "ocr_text": page.ocr_text,
        "suggested_filename": page.suggested_filename,
        "source_type": page.source_type,
    }


@router.post("/jobs")
def create_job(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """创建历史任务（multipart: name + pages JSON + source_N 文件）"""
    try:
        name = request.POST.get("name", "").strip()
        pages_json = request.POST.get("pages", "[]")
        pages_meta: list[dict[str, Any]] = json.loads(pages_json)

        if not pages_meta:
            return {"success": False, "message": "没有页面数据"}

        source_files = []
        for idx in range(len(pages_meta)):
            key = f"source_{idx}"
            if key in request.FILES:
                file_obj = cast(UploadedFile, request.FILES[key])
                _validate_image_file(file_obj)
                source_files.append(file_obj)
            else:
                return {"success": False, "message": f"缺少 {key} 文件"}

        service = _get_job_service()
        job = service.create_job(
            name=name,
            pages_meta=pages_meta,
            source_files=source_files,
            created_by=request.user if request.user.is_authenticated else None,
        )
        page_ids = [str(p.id) for p in job.pages.all()]
        return {"success": True, "job_id": str(job.id), "display_name": job.name or "未命名任务", "page_ids": page_ids}
    except Exception as exc:
        logger.exception("create_job 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.get("/jobs")
def list_jobs(request: HttpRequest, page: int = 1, page_size: int = 20) -> dict[str, Any]:  # pragma: no cover
    """分页列出历史任务（标准信封 items/total/page/page_size/total_pages）"""
    try:
        result = _get_job_service().list_jobs(page=page, page_size=page_size, user=_actor(request))
        return {
            "items": [_serialize_job(j) for j in result["items"]],
            "total": result["total"],
            "page": result["page"],
            "page_size": result["page_size"],
            "total_pages": result["total_pages"],
        }
    except Exception as exc:
        logger.exception("list_jobs 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.get("/jobs/{job_id}")
def get_job_detail(request: HttpRequest, job_id: str) -> dict[str, Any]:  # pragma: no cover
    """获取任务详情"""
    try:
        service = _get_job_service()
        job, pages = service.get_job_detail(job_id, user=_actor(request))
        job_data = _serialize_job(job)
        job_data["export_zip_url"] = job.export_zip_url
        job_data["export_pdf_url"] = job.export_pdf_url
        return {
            "success": True,
            "job": job_data,
            "pages": [_serialize_page(p) for p in pages],
        }
    except Exception as exc:
        logger.exception("get_job_detail 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.post("/jobs/{job_id}/ocr")
@rate_limit_from_settings("OCR", by_user=True)
async def run_job_ocr(request: HttpRequest, job_id: str) -> dict[str, Any]:  # pragma: no cover
    """对任务所有页面重跑 OCR"""
    payload = _body(request)
    user = _actor(request)
    # provider 策略在 try 外判定：非法值必须 400 拒绝，不能被下方的通用 except 吞成 200
    provider: str = resolve_ocr_provider(payload.get("provider", DEFAULT_OCR_PROVIDER), user=user)
    try:
        service = _get_job_service()

        pages = await service.arun_ocr(job_id, provider=provider, user=user)
        pages_data = [_serialize_page(p) for p in pages]
        return {
            "success": True,
            "pages": pages_data,
        }
    except Exception as exc:
        logger.exception("run_job_ocr 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.patch("/jobs/{job_id}/pages")
def update_job_pages(request: HttpRequest, job_id: str) -> dict[str, Any]:  # pragma: no cover
    """批量更新页面旋转角度和文件名"""
    try:
        payload = _body(request)
        updates: list[dict[str, Any]] = payload.get("pages", [])
        if not updates:
            return {"success": True}

        job = _get_job_service().get_job(job_id, user=_actor(request))
        pages_map = {str(p.id): p for p in job.pages.all()}

        for upd in updates:
            page = pages_map.get(upd.get("page_id", ""))
            if not page:
                continue
            changed = False
            if "detected_rotation" in upd:
                page.detected_rotation = upd["detected_rotation"]
                changed = True
            if "suggested_filename" in upd:
                page.suggested_filename = upd["suggested_filename"]
                changed = True
            if "ocr_text" in upd:
                page.ocr_text = upd["ocr_text"]
                changed = True
            if changed:
                page.save(update_fields=["detected_rotation", "suggested_filename", "ocr_text", "updated_at"])

        return {"success": True}
    except Exception as exc:
        logger.exception("update_job_pages 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.post("/jobs/{job_id}/save-export-url")
def save_export_url(request: HttpRequest, job_id: str) -> dict[str, Any]:  # pragma: no cover
    """保存导出文件 URL 到任务（只接受绑定本任务的导出路径）"""
    try:
        payload = _body(request)
        file_type: str = payload.get("file_type", "")
        media_url: str = payload.get("media_url", "")
        if not file_type or not media_url:
            return {"success": False, "message": "缺少 file_type 或 media_url"}
        if file_type not in ("zip", "pdf"):
            return {"success": False, "message": f"不支持的 file_type: {file_type}"}
        # 安全审计 151-2 / 152-1：不再接受任意 image_rotation 前缀路径（可别名到他人导出），
        # 只接受 image_rotation/jobs/{job_id}/exports/<文件名>，且文件必须存在于 MEDIA_ROOT。
        from pathlib import Path

        from django.conf import settings

        resolved = _expected_job_export_rel(job_id, media_url)
        expected_ext = ".zip" if file_type == "zip" else ".pdf"
        if resolved is None or resolved[1] != expected_ext:
            return {"success": False, "message": "无效的导出文件 URL"}
        rel = resolved[0]
        media_root = Path(str(settings.MEDIA_ROOT)).resolve()
        file_path = (media_root / rel).resolve()
        export_root = (media_root / f"image_rotation/jobs/{job_id}/exports").resolve()
        if not file_path.is_relative_to(export_root) or file_path.suffix.lower() != expected_ext:
            return {"success": False, "message": "无效的导出文件 URL"}
        if not file_path.is_file():
            return {"success": False, "message": "导出文件不存在"}
        job = _get_job_service().get_job(job_id, user=_actor(request))
        if file_type == "zip":
            job.export_zip_url = media_url
            job.save(update_fields=["export_zip_url", "updated_at"])
        else:
            job.export_pdf_url = media_url
            job.save(update_fields=["export_pdf_url", "updated_at"])
        return {"success": True}
    except Exception as exc:
        logger.exception("save_export_url 失败: %s", exc)
        return {"success": False, "message": str(exc)}


def _expected_job_export_rel(job_id: str, media_url: str) -> tuple[str, str] | None:
    """校验 media_url 属于本任务的导出目录；返回 (rel_path, 期望扩展名) 或 None。"""
    from django.conf import settings

    media_prefix = settings.MEDIA_URL or "/media/"
    if not media_prefix.endswith("/"):
        media_prefix += "/"
    expected_ext = ".zip" if media_url.endswith(".zip") else ".pdf" if media_url.endswith(".pdf") else ""
    if not expected_ext or ".." in media_url or "\\" in media_url:
        return None
    if not media_url.startswith(media_prefix):
        return None
    rel = media_url[len(media_prefix) :]
    prefix = f"image_rotation/jobs/{job_id}/exports/"
    if not rel.startswith(prefix):
        return None
    filename = rel[len(prefix) :]
    if not filename or "/" in filename or filename in (".", ".."):
        return None
    return rel, expected_ext


@router.get("/jobs/{job_id}/download/{file_type}")
def download_job_export(request: HttpRequest, job_id: str, file_type: str) -> Any:  # pragma: no cover
    """下载任务导出文件（仅限本任务专属导出目录，旧 flat 导出仅管理员可读）"""
    from pathlib import Path

    from django.conf import settings
    from django.http import FileResponse

    from apps.core.exceptions import NotFoundError, PermissionDenied

    if file_type not in ("zip", "pdf"):
        raise NotFoundError(message="导出文件不存在", code="EXPORT_NOT_FOUND", errors={})
    job = _get_job_service().get_job(job_id, user=_actor(request))
    media_url = job.export_zip_url if file_type == "zip" else job.export_pdf_url

    if not media_url:
        raise NotFoundError(message="导出文件不存在", code="EXPORT_NOT_FOUND", errors={})

    media_root = Path(str(settings.MEDIA_ROOT)).resolve()
    resolved = _expected_job_export_rel(job_id, media_url)
    if resolved is None:
        # 旧版 flat 导出（image_rotation/{filename}）无法安全归属任务，仅管理员可读；
        # 其他情况一律拒绝（防 save-export-url 别名劫持后经本端点绕过 /media ACL）。
        if not is_admin_user(_actor(request)):
            raise PermissionDenied(message="无效的导出文件路径", code="INVALID_EXPORT_PATH", errors={})
        rel = media_url.removeprefix(str(settings.MEDIA_URL))
        file_path = media_root / rel
        if not file_path.resolve().is_relative_to(media_root):
            raise PermissionDenied(message="无效的导出文件路径", code="INVALID_EXPORT_PATH", errors={})
    else:
        rel, expected_ext = resolved
        if expected_ext != f".{file_type}":
            raise NotFoundError(message="导出文件不存在", code="EXPORT_NOT_FOUND", errors={})
        file_path = media_root / rel
        export_root = (media_root / f"image_rotation/jobs/{job_id}/exports").resolve()
        if not file_path.resolve().is_relative_to(export_root):
            raise PermissionDenied(message="无效的导出文件路径", code="INVALID_EXPORT_PATH", errors={})

    if not file_path.exists():
        raise NotFoundError(message="导出文件已被删除", code="EXPORT_FILE_GONE", errors={})

    content_type = "application/zip" if file_type == "zip" else "application/pdf"
    return FileResponse(
        open(file_path, "rb"),
        as_attachment=True,
        filename=f"image_rotation_{job_id}.{file_type}",
        content_type=content_type,
    )


@router.patch("/jobs/{job_id}")
def update_job_name(request: HttpRequest, job_id: str) -> dict[str, Any]:  # pragma: no cover
    """更新任务名称"""
    try:
        payload = _body(request)
        new_name: str = payload.get("name", "").strip()
        job = _get_job_service().get_job(job_id, user=_actor(request))
        job.name = new_name
        job.save(update_fields=["name", "updated_at"])
        return {"success": True, "display_name": job.name or "未命名任务"}
    except Exception as exc:
        logger.exception("update_job_name 失败: %s", exc)
        return {"success": False, "message": str(exc)}


@router.delete("/jobs/{job_id}")
def delete_job(request: HttpRequest, job_id: str) -> dict[str, str]:  # pragma: no cover
    """删除任务"""
    _get_job_service().delete_job(job_id, user=_actor(request))
    return {"status": "deleted"}
