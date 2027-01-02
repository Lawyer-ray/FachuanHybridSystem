"""统一分诊中枢 REST API（挂载前缀：`/api/v1/inbox/triage`）。

四层架构约定：API 层只做鉴权/参数提取/响应装配，所有业务与持久化下沉到
``apps.message_hub.services.triage``。
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from ninja import Router, Schema

from apps.core.exceptions import NotFoundError
from apps.message_hub.services.inbox_access import can_view_message, visible_sources_qs
from apps.message_hub.services.inbox_query import get_message_or_none
from apps.message_hub.services.triage import (
    InboxTriageService,
    get_triage_job_or_none,
    list_visible_triage_jobs,
    serialize_triage_job,
)

router = Router()


class TriageReasonOut(Schema):
    text: str
    warn: bool = False


class TriageFollowUpOut(Schema):
    id: int
    kind: str
    status: str
    payload: dict[str, Any] = {}
    next_run_at: str | None = None


class TriageSampledPageOut(Schema):
    page: int
    label: str
    highlight_box: dict[str, Any] | None = None


class TriageJobOut(Schema):
    id: int
    inbox_message_id: int
    part_index: int
    filename: str
    page_count: int
    intent: str
    bucket: str
    status: str
    confidence: float
    is_conflict: bool
    conflict_flags: list[str] = []
    reason: str
    reasons: list[TriageReasonOut] = []
    target_kind: str
    case_id: int | None = None
    contract_id: int | None = None
    target_name: str
    candidates: list[dict[str, Any]] = []
    folder_path: str
    dest_paths: list[str] = []
    files: list[str] = []
    sampled_pages: list[TriageSampledPageOut] = []
    tracking_no: str = ""
    carrier: str = ""
    follow_ups: list[TriageFollowUpOut] = []
    received_label: str
    created_at: str


class TriageCountsOut(Schema):
    all: int = 0
    waiting_human: int = 0
    outbound: int = 0
    stamped: int = 0
    inbound: int = 0
    tracking_active: int = 0


class TriageJobListOut(Schema):
    items: list[TriageJobOut] = []
    counts: TriageCountsOut


class TriageDecideIn(Schema):
    action: str  # hybrid | raw | outbound | stamped | filing | ignore
    case_id: int | None = None
    contract_id: int | None = None
    tracking_no: str = ""
    carrier: str = ""


class TriageExpressTrackIn(Schema):
    tracking_no: str = ""
    carrier: str = ""


class TriageExpressTrackOut(Schema):
    ok: bool = True
    express_task_id: int
    carrier: str
    tracking_no: str


def _get_visible_job_or_404(request: HttpRequest, job_id: int) -> Any:
    job = get_triage_job_or_none(job_id)
    if job is None or not can_view_message(request.user, job.inbox_message):
        raise NotFoundError(f"分诊单 {job_id} 不存在")
    return job


@router.get("/jobs", response=TriageJobListOut)
def list_triage_jobs(
    request: HttpRequest,
    bucket: str = "all",
    include_bypass: bool = False,
    limit: int = 30,
) -> dict[str, Any]:
    """首页分诊中枢列表 + 4 桶统计计数（默认不含发票/法院直通项，避免与右侧待认领重叠）。"""
    rows, counts = list_visible_triage_jobs(
        visible_sources_qs(request.user),
        bucket=bucket or "all",
        include_bypass=include_bypass,
        limit=limit,
    )
    return {
        "items": [serialize_triage_job(r) for r in rows],
        "counts": counts,
    }


@router.get("/jobs/{job_id}", response=TriageJobOut)
def get_triage_job(request: HttpRequest, job_id: int) -> dict[str, Any]:
    """单条分诊单完整详情。"""
    job = _get_visible_job_or_404(request, job_id)
    return serialize_triage_job(job)


@router.post("/jobs/{job_id}/decide", response=TriageJobOut)
def decide_triage_job(request: HttpRequest, job_id: int, payload: TriageDecideIn) -> dict[str, Any]:
    """人工拍板或一键改判（立即同步执行对应剧本并返回更新后的分诊单）。"""
    from .message_source_api import _ensure_source_manageable

    job = _get_visible_job_or_404(request, job_id)
    _ensure_source_manageable(request, job.inbox_message.source)
    updated = InboxTriageService().decide_job(
        job,
        action=payload.action,
        user=request.user,
        case_id=payload.case_id,
        contract_id=payload.contract_id,
        tracking_no=payload.tracking_no,
        carrier=payload.carrier,
    )
    refreshed = get_triage_job_or_none(updated.pk) or updated
    return serialize_triage_job(refreshed)


@router.post("/jobs/{job_id}/track-express", response=TriageExpressTrackOut)
def track_triage_express(request: HttpRequest, job_id: int, payload: TriageExpressTrackIn) -> dict[str, Any]:
    """对寄出留痕任务立即触发顺丰/EMS 查件。"""
    from .message_source_api import _ensure_source_manageable

    job = _get_visible_job_or_404(request, job_id)
    _ensure_source_manageable(request, job.inbox_message.source)
    return InboxTriageService().trigger_express_followup(
        job,
        user=request.user,
        tracking_no=payload.tracking_no,
        carrier=payload.carrier,
    )


@router.post("/messages/{message_id}/run", response=TriageJobOut)
def run_triage_for_message(request: HttpRequest, message_id: int, force: bool = False) -> dict[str, Any]:
    """手动对指定收件箱消息执行（或重跑）一次统一分诊。"""
    from .message_source_api import _ensure_source_manageable

    msg = get_message_or_none(message_id)
    if msg is None or not can_view_message(request.user, msg):
        raise NotFoundError(f"消息 {message_id} 不存在")
    _ensure_source_manageable(request, msg.source)
    job = InboxTriageService().triage_message(msg, force=force)
    refreshed = get_triage_job_or_none(job.pk) or job
    return serialize_triage_job(refreshed)
