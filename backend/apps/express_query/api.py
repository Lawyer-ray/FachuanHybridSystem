"""快递查询 API（/api/v1/express-query）。

- ``GET  /tasks``          任务列表（管理员全量，其余仅本人）
- ``GET  /sessions``       当前用户两个承运商的登录态摘要
- ``POST /login-takeover`` 启动无头扫码登录接管（5090 弹窗内扫码）
- ``POST /tasks``          建手动查询任务（校验单号 + 登录态后入队）
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.client.utils.media import resolve_media_url
from apps.core.security.admin_access import get_request_user
from apps.core.security.auth import JWTOrSessionAuth
from apps.core.services.browser.capabilities import get_browser_capabilities
from apps.express_query.models import ExpressCarrierType
from apps.express_query.services.express_takeover import ExpressTakeoverError, start_express_login_takeover
from apps.express_query.services.session_service import get_or_create_session
from apps.express_query.services.task_service import (
    create_and_enqueue_manual,
    ensure_express_login_ready,
    list_session_summaries,
    list_visible_tasks,
    validate_tracking_number,
)

logger = logging.getLogger("apps.express_query")

router = Router(auth=JWTOrSessionAuth())


class ExpressQueryTaskOut(Schema):
    id: int
    task_id: int | None = None
    title: str
    status: str
    carrier_type: str
    tracking_number: str
    result_pdf: str | None = None
    result_url: str | None = None
    error_message: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ExpressSessionOut(Schema):
    carrier_type: str
    status: str
    status_display: str
    has_storage_state: bool
    last_login_at: datetime | None = None


class ExpressLoginTakeoverIn(Schema):
    carrier_type: str


class ExpressLoginTakeoverOut(Schema):
    session_id: str
    url: str
    carrier_type: str


class ExpressTaskCreateIn(Schema):
    carrier_type: str
    tracking_number: str
    title: str = ""


def _task_out(task: Any) -> ExpressQueryTaskOut:
    result_name = str(getattr(getattr(task, "result_pdf", None), "name", "") or "")
    return ExpressQueryTaskOut(
        id=task.id,
        task_id=task.id,
        title=str(getattr(task, "title", "") or ""),
        status=str(task.status),
        carrier_type=str(task.carrier_type),
        tracking_number=str(task.tracking_number or ""),
        result_pdf=result_name or None,
        result_url=resolve_media_url(result_name) if result_name else None,
        error_message=str(getattr(task, "error_message", "") or ""),
        created_at=getattr(task, "created_at", None),
        updated_at=getattr(task, "updated_at", None),
    )


def _require_user(request: HttpRequest) -> Any:
    user = get_request_user(request)
    if user is None or getattr(user, "id", None) is None:
        raise HttpError(401, "未登录")
    return user


@router.get("/tasks", response=list[ExpressQueryTaskOut])
def list_tasks(request: HttpRequest) -> Any:  # pragma: no cover
    """获取快递查询任务列表（管理员/超管全量，其余仅返回本人创建的任务）"""
    user: Any = request.auth  # type: ignore[attr-defined]
    return [_task_out(task) for task in list_visible_tasks(user)]


@router.get("/sessions", response=list[ExpressSessionOut])
def list_sessions(request: HttpRequest) -> Any:  # pragma: no cover
    """当前用户在顺丰/EMS 两个承运商下的登录态摘要。"""
    user = _require_user(request)
    return [ExpressSessionOut(**row) for row in list_session_summaries(user)]


@router.post("/login-takeover", response=ExpressLoginTakeoverOut)
async def login_takeover(request: HttpRequest, payload: ExpressLoginTakeoverIn) -> Any:  # pragma: no cover
    """为当前用户启动无头扫码登录接管会话（律师在 5090 弹窗内完成扫码）。"""
    user = _require_user(request)
    carrier = str(payload.carrier_type or "").strip().lower()
    if carrier not in {ExpressCarrierType.SF, ExpressCarrierType.EMS}:
        raise HttpError(400, "不支持的承运商，仅支持顺丰(sf)与 EMS(ems)")

    caps = await sync_to_async(get_browser_capabilities, thread_sensitive=False)()
    if not caps.get("takeover_available"):
        raise HttpError(503, "远程浏览器接管已关闭（BROWSER_TAKEOVER_ENABLED=false）")

    session = await sync_to_async(get_or_create_session)(user, carrier)
    profile_key = str(session.profile_key)
    express_session_id = int(session.id)
    user_id = int(getattr(user, "id", 0))

    try:
        takeover = await sync_to_async(start_express_login_takeover, thread_sensitive=False)(
            user_id=user_id,
            carrier_type=carrier,
            profile_key=profile_key,
            express_session_id=express_session_id,
        )
    except ExpressTakeoverError as exc:
        raise HttpError(503, str(exc)) from exc
    except ValueError as exc:
        logger.warning("express_login_takeover_invalid user_id=%s", user_id)
        raise HttpError(400, str(exc)) from exc
    except (OSError, RuntimeError, TimeoutError) as exc:
        logger.warning("express_login_takeover_start_failed user_id=%s", user_id)
        raise HttpError(503, "浏览器启动失败，请稍后重试或检查服务端 Chromium 安装") from exc

    logger.info(
        "express_login_takeover_started session_id=%s user_id=%s carrier=%s",
        takeover.session_id,
        user_id,
        carrier,
    )
    return ExpressLoginTakeoverOut(
        session_id=str(takeover.session_id),
        url=str(getattr(takeover, "url", "") or ""),
        carrier_type=carrier,
    )


@router.post("/tasks", response=ExpressQueryTaskOut)
def create_task(request: HttpRequest, payload: ExpressTaskCreateIn) -> Any:
    """手动输入运单号建快递查询任务（要求登录态 active 且 storage_state 已落盘）。"""
    user = _require_user(request)
    carrier = str(payload.carrier_type or "").strip().lower()
    tracking_number = validate_tracking_number(carrier, payload.tracking_number)
    ensure_express_login_ready(user, carrier)
    task = create_and_enqueue_manual(
        title=str(payload.title or "").strip(),
        carrier_type=carrier,
        tracking_number=tracking_number,
        user=user,
    )
    return _task_out(task)
