"""案件材料整理 API"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.auth import JWTOrSessionAuth

logger = logging.getLogger("apps.finance_doc_sorting")

router = Router(tags=["案件材料整理"], auth=JWTOrSessionAuth())


def _body(request: HttpRequest) -> dict[str, Any]:
    """解析 JSON 请求体；格式非法时按 400 拒绝而非裸抛 500。"""
    from apps.core.exceptions import ValidationException

    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError as exc:
        raise ValidationException(f"请求体不是合法 JSON：{exc.msg}", code="INVALID_JSON") from exc
    # B277-27：合法 JSON 但顶层不是对象（[]/"x"/123/null）时若放行，调用方 .get 会抛
    # AttributeError → 500；统一在入口按非法请求体 400 拒绝。
    if not isinstance(data, dict):
        raise ValidationException(f"请求体 JSON 顶层必须是对象（实际 {type(data).__name__}）", code="INVALID_JSON")
    return data


@router.post("/classify")
async def classify_images(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """OCR + 关键词分类"""
    payload = _body(request)
    images: list[dict[str, Any]] = payload.get("images", [])
    if not images:
        return {"success": False, "message": "没有图片"}

    from apps.finance_doc_sorting.services.classifier import ClassifierService

    svc = ClassifierService()

    result = await svc.classify_images_async(images)

    return {
        "success": True,
        "images": [
            {
                "filename": img.filename,
                "category": img.category,
                "ocr_text": img.ocr_text,
                "date": img.date,
                "amount": img.amount,
                "signed": img.signed,
                "confidence": img.confidence,
                "rotation": img.rotation,
            }
            for img in result.images
        ],
        "errors": result.errors,
    }


@router.post("/parse-statement")
async def parse_statement(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """LLM 解析对账单"""
    payload = _body(request)
    ocr_text: str = payload.get("ocr_text", "")
    backend: str | None = payload.get("backend")
    model: str | None = payload.get("model")

    if not ocr_text:
        return {"success": False, "message": "缺少 ocr_text"}

    from apps.finance_doc_sorting.services.reconciler import ReconcilerService

    svc = ReconcilerService()

    info = await svc.parse_statement_async(ocr_text, backend=backend, model=model)

    return {
        "success": True,
        "month": info.month,
        "total_amount": info.total_amount,
        "signed": info.signed,
        "line_items": [{"date": li.date, "amount": li.amount, "description": li.description} for li in info.line_items],
    }


@router.post("/reconcile")
async def reconcile(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """交叉比对"""
    payload = _body(request)
    statements: list[dict[str, Any]] = payload.get("statements", [])
    deliveries: list[dict[str, Any]] = payload.get("deliveries", [])
    receipts: list[dict[str, Any]] = payload.get("receipts", [])
    others: list[dict[str, Any]] = payload.get("others", [])
    backend: str | None = payload.get("backend")
    model: str | None = payload.get("model")

    from apps.finance_doc_sorting.services.reconciler import ReconcilerService

    svc = ReconcilerService()

    result = await svc.reconcile_async(
        statements=statements,
        deliveries=deliveries,
        receipts=receipts,
        others=others,
        backend=backend,
        model=model,
    )

    return {
        "success": True,
        "month_groups": [
            {
                "month": g.month,
                "folder_name": g.folder_name,
                "issues": g.issues,
                "statement": (
                    {
                        "filename": g.statement.filename,
                        "month": g.statement.month,
                        "total_amount": g.statement.total_amount,
                        "signed": g.statement.signed,
                        "line_items_count": len(g.statement.line_items),
                    }
                    if g.statement
                    else None
                ),
                "deliveries": [
                    {
                        "filename": d.filename,
                        "date": d.date,
                        "amount": d.amount,
                        "match_status": d.match_status,
                        "remark": d.remark,
                    }
                    for d in g.deliveries
                ],
            }
            for g in result.month_groups
        ],
        "unsigned_statements": [
            {
                "filename": s.filename,
                "month": s.month,
                "total_amount": s.total_amount,
            }
            for s in result.unsigned_statements
        ],
        "receipts_count": len(result.receipts),
        "others_count": len(result.others),
        "unmatched_deliveries": [
            {"filename": d.filename, "date": d.date, "amount": d.amount} for d in result.unmatched_deliveries
        ],
    }


@router.post("/export")
@rate_limit_from_settings("EXPORT", by_user=True)
async def export_zip(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """导出 ZIP"""
    payload = _body(request)
    statements = payload.get("statements", [])
    deliveries = payload.get("deliveries", [])
    receipts = payload.get("receipts", [])
    others = payload.get("others", [])
    backend: str | None = payload.get("backend")
    model: str | None = payload.get("model")

    from apps.finance_doc_sorting.services.exporter import ExporterService
    from apps.finance_doc_sorting.services.reconciler import ReconcilerService

    reconciler = ReconcilerService()

    result = await reconciler.reconcile_async(
        statements=statements,
        deliveries=deliveries,
        receipts=receipts,
        others=others,
        backend=backend,
        model=model,
    )

    exporter = ExporterService()
    return await sync_to_async(exporter.export_zip)(result)


@router.get("/llm-options")
@rate_limit_from_settings("LLM", by_user=True)
async def llm_options(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """获取可用的 LLM 后端和模型列表（仅列出已启用的后端）"""
    from apps.core.llm import get_llm_service
    from apps.core.llm.config import LLMConfig
    from apps.core.llm.model_list_service import ModelListService

    llm = get_llm_service()
    backends: list[dict[str, Any]] = []

    # 2026-09 Ollama 下线：只探测已启用的后端，本地后端默认不再出现
    # B277-204：get_backend_configs 内部会同步读 SystemConfig / LLMProvider（ORM），
    # 直接在事件循环线程调用既违反 async 禁同步 ORM，又让 _get_system_config 走
    # settings 回退忽略 SystemConfig 的禁用设置 → 交给 sync_to_async 在同步线程执行。
    backend_configs = await sync_to_async(LLMConfig.get_backend_configs)()

    async def _check_openai_compatible() -> dict[str, Any] | None:
        try:
            oc_backend = await sync_to_async(llm.get_backend)("openai_compatible")
            model_svc = ModelListService()
            is_available, default_model, model_result = await asyncio.gather(
                sync_to_async(oc_backend.is_available)(),
                sync_to_async(oc_backend.get_default_model)(),
                sync_to_async(model_svc.get_result)(),
            )
            return {
                "name": "openai_compatible",
                "label": "在线模型",
                "available": is_available,
                "default_model": default_model,
                "models": model_result.models,
                "models_fallback": model_result.is_fallback,
                "models_error": model_result.error_message,
            }
        except Exception:
            # S01-07（2026-11-23 二轮审计）：原实现把探测异常记成 logger.debug 后整条后端消失
            # （前端只看到「没有在线模型」，日志里一个字都没有）→ 现在提为 warning + exc_info，
            # 「后端列表少了在线模型」必经告警面；降级行为本身不变（仍不展示该后端）。
            logger.warning("探测 openai_compatible 后端可用性失败（已忽略，不展示该后端）", exc_info=True)
            return None

    jobs: list[Any] = []
    oc_config = backend_configs.get("openai_compatible")
    if oc_config is None or oc_config.enabled:
        jobs.append(_check_openai_compatible())
    results = await asyncio.gather(*jobs) if jobs else []
    for b in results:
        if b is not None:
            backends.append(b)

    return {"success": True, "backends": backends}
