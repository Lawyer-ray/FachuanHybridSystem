"""远程浏览器接管 API：会话生命周期、长轮询推帧、输入注入。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema
from ninja.errors import HttpError
from playwright.async_api import Error as _PWError

from apps.core.security.admin_access import get_request_user
from apps.core.services.browser.capabilities import get_browser_capabilities
from apps.core.services.browser.takeover import is_allowed_takeover_url
from apps.core.services.browser.takeover.manager import get_takeover_manager

logger = logging.getLogger("apps.core")

router = Router()

_FRAME_WAIT_TIMEOUT_SECONDS = 10.0


class BrowserTakeoverStartIn(Schema):
    url: str


class BrowserTakeoverStartOut(Schema):
    session_id: str
    status: str
    url: str


class BrowserTakeoverSessionOut(Schema):
    session_id: str
    status: str
    url: str
    title: str = ""
    frame_seq: int = 0
    frame_jpeg_base64: str | None = None
    width: int | None = None
    height: int | None = None
    created_at: str | None = None
    updated_at: str | None = None


class BrowserTakeoverInputIn(Schema):
    action: str
    x: float | None = None
    y: float | None = None
    button: str | None = None
    delta_y: float | None = None
    key: str | None = None
    text: str | None = None


class BrowserTakeoverInputOut(Schema):
    ok: bool
    frame_seq: int


class BrowserTakeoverListOut(Schema):
    sessions: list[BrowserTakeoverSessionOut]


def _require_user_id(request: HttpRequest) -> int:
    user = get_request_user(request)
    user_id = getattr(user, "id", None) if user is not None else None
    if user_id is None:
        raise HttpError(401, "未登录")
    try:
        return int(user_id)
    except (TypeError, ValueError):
        raise HttpError(401, "未登录") from None


def _session_to_out(snapshot: dict[str, Any]) -> BrowserTakeoverSessionOut:
    return BrowserTakeoverSessionOut(**snapshot)


def _session_for_user_or_404(user_id: int, session_id: str) -> Any:
    session = get_takeover_manager().get_for_user(user_id, session_id)
    if session is None:
        raise HttpError(404, "接管会话不存在")
    return session


@router.post("/sessions", response=BrowserTakeoverStartOut)
async def start_takeover_session(request: HttpRequest, payload: BrowserTakeoverStartIn) -> Any:
    """为当前用户启动无头 Chromium 接管会话；已有旧会话会先关闭。"""
    user_id = _require_user_id(request)
    url = (payload.url or "").strip()
    if not is_allowed_takeover_url(url):
        raise HttpError(400, "URL 不在允许接管的站点白名单内（仅 HTTPS 默认端口）")

    caps = await sync_to_async(get_browser_capabilities, thread_sensitive=False)()
    if not caps.get("takeover_available"):
        raise HttpError(503, "远程浏览器接管已关闭（BROWSER_TAKEOVER_ENABLED=false）")

    try:
        session = await sync_to_async(get_takeover_manager().start_for_user, thread_sensitive=False)(user_id, url)
    except ValueError as exc:
        logger.warning("browser_takeover_start_invalid user_id=%s", user_id)
        raise HttpError(400, str(exc)) from exc
    except (OSError, RuntimeError, TimeoutError, _PWError) as exc:
        logger.warning("browser_takeover_start_failed user_id=%s", user_id)
        raise HttpError(503, "浏览器启动失败，请稍后重试或检查服务端 Chromium 安装") from exc

    logger.info(
        "browser_takeover_started session_id=%s user_id=%s",
        session.session_id,
        user_id,
    )
    return BrowserTakeoverStartOut(session_id=session.session_id, status=session.status, url=session.url)


@router.get("/sessions", response=BrowserTakeoverListOut)
def list_takeover_sessions(request: HttpRequest) -> Any:
    """列出当前用户的活跃接管会话（不含帧数据）。"""
    user_id = _require_user_id(request)
    sessions = get_takeover_manager().list_for_user(user_id)
    out = [_session_to_out(s.snapshot(include_frame=False)) for s in sessions]
    return BrowserTakeoverListOut(sessions=out)


@router.get("/sessions/{session_id}", response=BrowserTakeoverSessionOut)
def get_takeover_session(request: HttpRequest, session_id: str) -> Any:
    """获取会话当前快照（含最新 JPEG 帧）。"""
    user_id = _require_user_id(request)
    session = _session_for_user_or_404(user_id, session_id)
    return _session_to_out(session.snapshot(include_frame=True))


@router.get("/sessions/{session_id}/frame", response=BrowserTakeoverSessionOut)
async def poll_takeover_frame(request: HttpRequest, session_id: str, after: int = 0) -> Any:
    """长轮询等待下一帧；超时返回空帧（frame_jpeg_base64=null 且 seq 不变）。"""
    user_id = _require_user_id(request)
    session = _session_for_user_or_404(user_id, session_id)
    snapshot = await asyncio.to_thread(session.wait_frame, after, _FRAME_WAIT_TIMEOUT_SECONDS)
    return _session_to_out(snapshot)


@router.post("/sessions/{session_id}/input", response=BrowserTakeoverInputOut)
def send_takeover_input(request: HttpRequest, session_id: str, payload: BrowserTakeoverInputIn) -> Any:
    """向接管会话注入鼠标/键盘输入。"""
    user_id = _require_user_id(request)
    session = _session_for_user_or_404(user_id, session_id)
    if getattr(session, "status", "") in ("closed", "closing"):
        raise HttpError(409, "接管会话已关闭")
    try:
        result = session.send_input(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HttpError(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HttpError(409, str(exc) or "接管会话已关闭") from exc
    except TimeoutError as exc:
        raise HttpError(409, "浏览器操作超时") from exc
    logger.info(
        "browser_takeover_input session_id=%s user_id=%s action=%s",
        session_id,
        user_id,
        payload.action,
    )
    return BrowserTakeoverInputOut(ok=True, frame_seq=int(result.get("frame_seq", 0)))


@router.post("/sessions/{session_id}/close")
def close_takeover_session(request: HttpRequest, session_id: str) -> dict[str, bool]:
    """关闭当前用户的接管会话（幂等）。"""
    user_id = _require_user_id(request)
    session = _session_for_user_or_404(user_id, session_id)
    try:
        session.close()
    except (OSError, RuntimeError, ValueError, TimeoutError):
        logger.debug("browser_takeover_close_api_error session_id=%s user_id=%s", session_id, user_id)
    logger.info("browser_takeover_closed session_id=%s user_id=%s", session_id, user_id)
    return {"ok": True}
