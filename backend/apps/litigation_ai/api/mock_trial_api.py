"""模拟庭审 REST API."""

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Status

from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.auth import JWTOrSessionAuth

from .mock_trial_schemas import (
    CreateMockTrialSessionRequest,
    ErrorResponse,
    MockTrialReportResponse,
    MockTrialSessionDetailResponse,
    MockTrialSessionListResponse,
    MockTrialSessionResponse,
)

logger = logging.getLogger(__name__)

router = Router(tags=["模拟庭审"], auth=JWTOrSessionAuth())


async def _ensure_case_access(request: HttpRequest, case_id: int) -> None:
    """校验当前用户对案件的访问权（安全审计：会话创建/导出无案件归属校验）。

    S44-02（2026-11-23 二轮审计）：原实现在本文件里自带 ``sync_to_async(...)`` 桥接，
    同一段在 5 个端点文件里逐字复制；现在统一调 ``CaseAccessPolicy.aensure_access_ctx``。
    """
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy
    from apps.core.security import get_request_access_context

    ctx = get_request_access_context(request)
    await CaseAccessPolicy().aensure_access_ctx(case_id=case_id, ctx=ctx)


def _get_service() -> Any:
    from apps.litigation_ai.services import LitigationConversationService

    return LitigationConversationService()


@router.post(
    "/sessions",
    response={200: MockTrialSessionDetailResponse, 400: ErrorResponse, 403: ErrorResponse},
)
@rate_limit_from_settings("TASK", by_user=True)
async def create_session(request: HttpRequest, payload: CreateMockTrialSessionRequest) -> Any:  # pragma: no cover
    # 安全审计：先校验案件归属，防止对他人案件创建会话
    await _ensure_case_access(request, payload.case_id)
    user = getattr(request, "user", None)
    session = await sync_to_async(_get_service().create_session)(
        case_id=payload.case_id,
        user_id=user.id if user else None,
        session_type="mock_trial",
    )
    return {
        "session_id": str(session.session_id),
        "case_id": session.case_id,
        "session_type": "mock_trial",
        "status": session.status,
        "metadata": session.metadata,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "messages": [],
    }


@router.get("/sessions", response={200: MockTrialSessionListResponse, 403: ErrorResponse})
async def list_sessions(
    request: HttpRequest, case_id: int | None = None, page: int = 1, page_size: int = 20
) -> Any:  # pragma: no cover
    service = _get_service()
    user = getattr(request, "user", None)
    return await sync_to_async(service.list_sessions)(
        user_id=user.id if user else None,
        case_id=case_id,
        session_type="mock_trial",
        page=page,
        page_size=page_size,
    )


@router.get(
    "/sessions/{session_id}",
    response={200: MockTrialSessionDetailResponse, 404: ErrorResponse},
)
async def get_session(request: HttpRequest, session_id: str) -> Any:  # pragma: no cover
    service = _get_service()
    user = getattr(request, "user", None)
    session = await sync_to_async(service.get_session)(session_id, user=user)
    messages = await sync_to_async(service.get_messages)(session_id)
    return {
        "session_id": session.session_id,
        "case_id": session.case_id,
        "session_type": "mock_trial",
        "status": session.status,
        "metadata": session.metadata,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "messages": [
            {"id": m.id, "role": m.role, "content": m.content, "metadata": m.metadata, "created_at": m.created_at}
            for m in messages
        ],
    }


@router.get(
    "/sessions/{session_id}/report",
    response={200: MockTrialReportResponse, 404: ErrorResponse},
)
async def get_report(request: HttpRequest, session_id: str) -> Any:  # pragma: no cover
    from apps.litigation_ai.services.mock_trial.report_service import MockTrialReportService

    user = getattr(request, "user", None)
    await sync_to_async(_get_service().get_session)(session_id, user=user)

    report_data = await MockTrialReportService().get_report(session_id)
    return {
        "session_id": session_id,
        "mode": report_data.get("mode", ""),
        "report": report_data,
    }


@router.delete(
    "/sessions/{session_id}",
    response={204: None, 404: ErrorResponse},
)
async def delete_session(request: HttpRequest, session_id: str) -> Any:  # pragma: no cover
    service = _get_service()
    user = getattr(request, "user", None)
    await sync_to_async(service.delete_session)(session_id, user)
    return Status(204, None)


@router.get(
    "/sessions/{session_id}/export",
    response={200: None, 404: ErrorResponse, 500: ErrorResponse},
)
@rate_limit_from_settings("EXPORT", by_user=True)
async def export_report(request: HttpRequest, session_id: str) -> Any:  # pragma: no cover
    """导出模拟庭审报告为Word文档."""
    from pathlib import Path

    from asgiref.sync import sync_to_async

    from apps.litigation_ai.services.mock_trial.export_service import MockTrialExportService
    from apps.litigation_ai.services.mock_trial.report_service import MockTrialReportService

    # 会话归属校验（IDOR）
    user = getattr(request, "user", None)
    session = await sync_to_async(_get_service().get_session)(session_id, user=user)

    # 安全审计：导出前校验案件归属（会话属主校验之外补案件访问校验，
    # 置于报告生成/案件读取之前，越权请求不触达后续数据）
    await _ensure_case_access(request, session.case_id)

    # 获取报告数据（get_report 无数据时返回 status="no_data" 的非空 dict）
    report_data = await MockTrialReportService().get_report(session_id)
    if not report_data or report_data.get("status") == "no_data":
        return Status(404, {"message": "报告不存在"})

    # 获取案件信息
    from apps.litigation_ai.services.flow.session_repository import LitigationSessionRepository

    repo = LitigationSessionRepository()
    session = await sync_to_async(repo.get_session_sync, thread_sensitive=False)(session_id)
    if not session:
        return Status(404, {"message": "会话不存在"})

    from apps.litigation_ai.services.wiring import get_case_service

    case_dto = await sync_to_async(get_case_service().get_case, thread_sensitive=False)(session.case_id)
    if not case_dto:
        return Status(404, {"message": "案件不存在"})

    case_name = case_dto.name or ""
    case_info = {
        "case_name": case_name,
        "cause_of_action": case_dto.cause_of_action or "",
    }

    # 生成导出文件
    export_service = MockTrialExportService()
    try:
        file_path = await sync_to_async(export_service.export_to_docx, thread_sensitive=False)(
            session_id=session_id,
            report_data=report_data,
            case_info=case_info,
        )

        # 读取文件并返回（复用 documents 的下载响应工厂：quote 编码文件名，
        # 防止案件名含引号/非 ASCII 时破坏 Content-Disposition 头）
        from apps.documents.api.download_response_factory import build_download_response

        content = await sync_to_async(Path(file_path).read_bytes, thread_sensitive=False)()
        return build_download_response(
            content=content,
            filename=f"模拟庭审报告_{case_name}.docx",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    except Exception as e:
        logger.exception("导出报告失败: %s", e)
        return Status(500, {"message": f"导出失败: {e}"})
