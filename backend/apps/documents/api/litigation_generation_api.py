"""
诉讼文书生成 API

提供起诉状和答辩状的生成接口.
"""

import logging
import time
from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router, Schema
from pydantic import Field

from apps.core.exceptions import ValidationException
from apps.core.infrastructure.db_workers import parallel_db
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.auth import JWTOrSessionAuth

logger = logging.getLogger("apps.documents.api")
router = Router(auth=JWTOrSessionAuth())


def _get_litigation_generation_service() -> Any:
    """工厂函数:创建 LitigationGenerationService 实例"""
    from apps.documents.services.generation.litigation_generation_service import LitigationGenerationService

    return LitigationGenerationService()


class ComplaintRequest(Schema):
    """起诉状生成请求"""

    cause_of_action: str = Field(max_length=200)
    plaintiff: str = Field(max_length=200)
    defendant: str = Field(max_length=200)
    litigation_request: str = Field(max_length=20000)
    facts_and_reasons: str = Field(max_length=50000)
    case_id: int | None = None


class DefenseRequest(Schema):
    """答辩状生成请求"""

    cause_of_action: str = Field(max_length=200)
    plaintiff: str = Field(max_length=200)
    defendant: str = Field(max_length=200)
    defense_opinion: str = Field(max_length=20000)
    defense_reasons: str = Field(max_length=50000)
    case_id: int | None = None


@router.post("/litigation/complaint/generate", response=dict[str, Any])
@rate_limit_from_settings("LLM", by_user=True)
async def generate_complaint(request: Any, data: ComplaintRequest) -> Any:  # pragma: no cover
    """
    生成起诉状

    使用统一 LLM 结构化链生成起诉状文书.

    Args:
        data: 起诉状生成请求数据

    Returns:
        起诉状生成结果(JSON 格式)

    Requirements: 7.1, 2.3, 4.4
    """
    start_time = time.time()
    service = _get_litigation_generation_service()

    case_data = {
        "cause_of_action": data.cause_of_action,
        "plaintiff": data.plaintiff,
        "defendant": data.defendant,
        "litigation_request": data.litigation_request,
        "facts_and_reasons": data.facts_and_reasons,
    }
    result = await parallel_db(service.generate_complaint)(case_data)

    duration_ms = int((time.time() - start_time) * 1000)
    logger.info(
        "complaint_generated",
        extra={"case_id": data.case_id, "duration_ms": duration_ms, "cause_of_action": data.cause_of_action},
    )
    return {"success": True, "data": result.model_dump(), "duration_ms": duration_ms}


@router.post("/litigation/defense/generate", response=dict[str, Any])
@rate_limit_from_settings("LLM", by_user=True)
async def generate_defense(request: Any, data: DefenseRequest) -> Any:  # pragma: no cover
    """
    生成答辩状

    使用统一 LLM 结构化链生成答辩状文书.

    Args:
        data: 答辩状生成请求数据

    Returns:
        答辩状生成结果(JSON 格式)

    Requirements: 7.1, 2.3, 4.4
    """
    start_time = time.time()
    service = _get_litigation_generation_service()

    case_data = {
        "cause_of_action": data.cause_of_action,
        "plaintiff": data.plaintiff,
        "defendant": data.defendant,
        "defense_opinion": data.defense_opinion,
        "defense_reasons": data.defense_reasons,
    }
    result = await parallel_db(service.generate_defense)(case_data)
    duration_ms = int((time.time() - start_time) * 1000)
    logger.info(
        "defense_generated",
        extra={"case_id": data.case_id, "duration_ms": duration_ms, "cause_of_action": data.cause_of_action},
    )
    return {"success": True, "data": result.model_dump(), "duration_ms": duration_ms}


async def _ensure_case_access(request: Any, case_id: int) -> None:
    """校验当前用户对案件的访问权（安全审计 A-05/A-06）。"""
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy
    from apps.core.security import get_request_access_context

    ctx = get_request_access_context(request)
    await sync_to_async(CaseAccessPolicy().ensure_access_ctx)(case_id=case_id, ctx=ctx)


@router.get("/cases/{case_id}/litigation/{litigation_type}/preview")
async def preview_litigation_context(request: Any, case_id: int, litigation_type: str) -> Any:  # pragma: no cover
    await _ensure_case_access(request, case_id)
    service = _get_litigation_generation_service()
    context = await sync_to_async(service.get_preview_context)(case_id, litigation_type)
    return {"success": True, "data": context}


@router.post("/cases/{case_id}/litigation/{litigation_type}/download")
@rate_limit_from_settings("EXPORT", by_user=True)
async def download_litigation_document(request: Any, case_id: int, litigation_type: str) -> Any:  # pragma: no cover
    """
    生成并下载诉讼文档

    Args:
        case_id: 案件 ID
        litigation_type: 诉讼类型 (complaint=起诉状, defense=答辩状)

    Returns:
        文档文件下载

    Requirements: 7.1, 2.3, 4.4
    """
    from .download_response_factory import build_download_response

    await _ensure_case_access(request, case_id)
    start_time = time.time()
    service = _get_litigation_generation_service()
    if litigation_type == "complaint":
        filename, doc_bytes = await parallel_db(service.generate_complaint_document)(case_id, skip_llm=False)
    elif litigation_type == "defense":
        filename, doc_bytes = await parallel_db(service.generate_defense_document)(case_id, skip_llm=False)
    else:
        raise ValidationException(
            message="不支持的诉讼类型: %(t)s" % {"t": litigation_type}, code="INVALID_LITIGATION_TYPE"
        )

    duration_ms = int((time.time() - start_time) * 1000)
    logger.info(
        "litigation_document_generated",
        extra={"case_id": case_id, "litigation_type": litigation_type, "duration_ms": duration_ms},
    )
    return build_download_response(
        content=doc_bytes,
        filename=filename,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
