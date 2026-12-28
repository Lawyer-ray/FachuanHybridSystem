"""办案洞察（insight）Ninja API 端点。

挂载前缀：``/api/v1/insight``（见 ``apiSystem/apiSystem/api.py``）。
严格遵守四层架构：本文件只做参数提取与 Service 委派，无 ``Model.objects``，无 ``try/except``。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ninja import Query, Router

from apps.core.security.auth import JWTOrSessionAuth

from .schemas import (
    ActivityEventListOut,
    ActivitySummaryOut,
    CapturedSourceIn,
    CapturedSourceOut,
    ClientEventBatchIn,
    ClientEventBatchOut,
    NudgeListOut,
)
from .services import activity_service, capture_service, nudge_service

router = Router(auth=JWTOrSessionAuth(), tags=["办案洞察"])


def _current_lawyer_id(request: Any) -> int:
    auth = getattr(request, "auth", None)
    auth_pk = getattr(auth, "pk", None) or getattr(auth, "id", None)
    if isinstance(auth_pk, int) and auth_pk > 0:
        return auth_pk
    return int(request.user.pk)


def _current_lawyer(request: Any) -> Any:
    """当前认证用户对象（用于可选案卷文件夹同步的同源访问权校验）。"""
    return getattr(request, "auth", None) or getattr(request, "user", None)


@router.post("/events", response=ClientEventBatchOut, summary="批量上报前端焦点与路由事件")
def ingest_client_events(request: Any, payload: ClientEventBatchIn) -> dict[str, int]:
    accepted = activity_service.record_client_events(
        lawyer_id=_current_lawyer_id(request),
        events=[item.model_dump() for item in payload.events],
    )
    return {"accepted": accepted}


@router.get("/events", response=ActivityEventListOut, summary="查询当前律师的办案事件时间线")
def list_events(
    request: Any,
    case_id: int | None = Query(default=None),
    contract_id: int | None = Query(default=None),
    source: str | None = Query(default=None),
    since: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    ascending: bool = Query(default=False),
) -> dict[str, Any]:
    items = activity_service.list_lawyer_events(
        lawyer_id=_current_lawyer_id(request),
        case_id=case_id,
        contract_id=contract_id,
        source=source,
        since=since,
        limit=limit,
        ascending=ascending,
    )
    return {"items": items, "count": len(items)}


@router.get("/summary", response=ActivitySummaryOut, summary="查询当前律师近 N 小时事件汇总")
def get_activity_summary(
    request: Any,
    hours: int = Query(default=24, ge=1, le=720),
) -> dict[str, Any]:
    return activity_service.summarize_lawyer_activity(
        lawyer_id=_current_lawyer_id(request),
        hours=hours,
    )


@router.post("/captures", response=CapturedSourceOut, summary="保存网页一键固证快照（幂等去重）")
def create_capture(request: Any, payload: CapturedSourceIn) -> dict[str, Any]:
    return capture_service.create_captured_source(
        lawyer_id=_current_lawyer_id(request),
        payload=payload.model_dump(),
        user=_current_lawyer(request),
    )


@router.get("/nudges", response=NudgeListOut, summary="查询当前律师的主动态势提醒（纯规则、零 LLM）")
def list_nudges(request: Any) -> dict[str, Any]:
    items = nudge_service.list_lawyer_nudges(lawyer_id=_current_lawyer_id(request))
    return {"items": items, "count": len(items)}
