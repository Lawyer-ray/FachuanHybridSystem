"""快递（EMS/顺丰）扫码登录 —— 无头远程接管 + 后台登录态监听。

链路：律师在 5090 的接管弹窗里扫码 → 后台协程每 2s 探测是否已登录 →
成功则把 ``context.storage_state()`` 原子落盘到 ``storage_state.json``，
标记 ``ExpressSession`` 为 active，等 3 秒让律师看到已登录后关闭接管会话。
后续查询任务由 ``query_and_save_pdf`` 以 storage_state 无头运行（不再弹任何窗口）。

DB 只在 ``sync_to_async`` 里按 id 更新；启动函数本身不触库（入参已含 user_id /
profile_key / express_session_id），可直接用 ``thread_sensitive=False`` 调用。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from asgiref.sync import sync_to_async
from playwright.async_api import Error as _PWError

from apps.express_query.services.browser_query.browser_utils import click_first
from apps.express_query.services.browser_query.ems_auth_handler import ems_click_login_button
from apps.express_query.services.browser_query.ems_query_handler import EMS_QUERY_URL
from apps.express_query.services.browser_query.sf_query_handler import SF_HOME_URL, is_sf_logged_in

logger = logging.getLogger("apps.express_query")

#: 等待扫码上限（秒）与轮询间隔
LOGIN_WAIT_TIMEOUT_SECONDS = 600.0
POLL_INTERVAL_SECONDS = 2.0
#: 登录成功后保留接管的缓冲（让律师在弹窗里看清已登录）
FINISH_HOLD_SECONDS = 3.0

_SF_LOGIN_SELECTORS = [
    "button:has-text('登录')",
    "a:has-text('登录')",
    ".login-btn",
]


class ExpressTakeoverError(Exception):
    """快递登录远程接管启动/监听失败。"""


def _login_url(carrier_type: str) -> str:
    if carrier_type == "sf":
        return SF_HOME_URL
    if carrier_type == "ems":
        return EMS_QUERY_URL
    raise ValueError(f"Unsupported carrier: {carrier_type}")


async def _sleep(seconds: float) -> None:
    """单点可打桩的 sleep（测试替换它，避免 patch 全局 asyncio.sleep）。"""
    await asyncio.sleep(seconds)


async def _is_logged_in(page: Any, carrier_type: str) -> bool:
    if carrier_type == "sf":
        return bool(await is_sf_logged_in(page))
    from apps.express_query.services.browser_query.ems_auth_handler import is_ems_logged_in

    return bool(await is_ems_logged_in(page))


async def _mark_login_success_by_id(session_id: int) -> None:
    from apps.express_query.services.session_service import mark_login_success_by_id

    await sync_to_async(mark_login_success_by_id)(session_id)


async def _mark_login_expired_by_id(session_id: int, reason: str) -> None:
    from apps.express_query.services.session_service import mark_login_expired_by_id

    await sync_to_async(mark_login_expired_by_id)(session_id, reason)


async def _save_storage_state(profile_key: str, state: dict[str, Any]) -> None:
    from apps.express_query.services.session_service import save_session_storage_state

    await sync_to_async(save_session_storage_state)(profile_key, state)


async def _prepare_login(page: Any, context: Any, *, carrier_type: str) -> None:
    """prepare 钩子：只打开登录入口/点登录按钮，立刻返回以先开启推流。"""
    if carrier_type == "sf":
        try:
            if not await is_sf_logged_in(page):
                await click_first(page, _SF_LOGIN_SELECTORS)
        except (_PWError, RuntimeError, OSError, ValueError, AttributeError):
            logger.debug("sf_prepare_login_failed", exc_info=True)
        return

    # EMS：点登录按钮让扫码弹窗出现；协议由律师在接管弹窗里自己勾选/同意（不自动点）
    try:
        await ems_click_login_button(page)
    except (_PWError, RuntimeError, OSError, ValueError, AttributeError):
        logger.debug("ems_prepare_login_failed", exc_info=True)


def _failure_message(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "等待扫码超时"
    if isinstance(exc, _PWError):
        return "浏览器页面操作失败，请重试"
    return "登录失败，请重试"


async def watch_login(
    page: Any,
    context: Any,
    *,
    profile_key: str,
    carrier_type: str,
    express_session_id: int,
    takeover_session: Any = None,
    timeout_seconds: float = LOGIN_WAIT_TIMEOUT_SECONDS,
) -> None:
    """后台协程：每 2s 判登录成功 → 落盘 storage_state → 标记 active → 关会话。"""
    deadline = asyncio.get_running_loop().time() + max(0.0, float(timeout_seconds))
    try:
        while True:
            if await _is_logged_in(page, carrier_type):
                break
            if asyncio.get_running_loop().time() >= deadline:
                await _mark_login_expired_by_id(express_session_id, "等待扫码超时")
                logger.warning(
                    "express_takeover_login_timeout session_id=%s carrier=%s",
                    express_session_id,
                    carrier_type,
                )
                return
            await _sleep(POLL_INTERVAL_SECONDS)

        state = await context.storage_state()
        await _save_storage_state(profile_key, state)
        await _mark_login_success_by_id(express_session_id)
        logger.info(
            "express_takeover_login_success session_id=%s carrier=%s",
            express_session_id,
            carrier_type,
        )
        await _sleep(FINISH_HOLD_SECONDS)
        # 在会话 loop 内调用 close 已支持不死锁（TakeoverSession.close 检测 in_loop_thread）
        close = getattr(takeover_session, "close", None)
        if callable(close):
            close()
    except asyncio.CancelledError:
        logger.info("express_takeover_watch_cancelled session_id=%s", express_session_id)
        raise
    except (_PWError, TimeoutError, RuntimeError, OSError, ValueError, AttributeError, TypeError, KeyError) as exc:
        logger.exception("express_takeover_watch_failed session_id=%s", express_session_id)
        try:
            await _mark_login_expired_by_id(express_session_id, _failure_message(exc))
        except (RuntimeError, OSError, ValueError, AttributeError):
            logger.warning("express_takeover_mark_expired_failed session_id=%s", express_session_id, exc_info=True)


def start_express_login_takeover(
    *,
    user_id: int,
    carrier_type: str,
    profile_key: str,
    express_session_id: int,
) -> Any:
    """为当前律师启动快递扫码登录的无头接管会话并挂上登录监听协程。

    不触库（入参已备齐）；``prepare`` 只点登录入口立刻返回，让推流先开起来。
    """
    if carrier_type not in {"sf", "ems"}:
        raise ValueError(f"Unsupported carrier: {carrier_type}")

    from apps.core.services.browser.takeover.manager import get_takeover_manager

    login_url = _login_url(carrier_type)

    async def prepare(page: Any, context: Any) -> None:
        await _prepare_login(page, context, carrier_type=carrier_type)

    session = get_takeover_manager().start_for_user(int(user_id), login_url, prepare=prepare)
    page = session.current_page() if callable(getattr(session, "current_page", None)) else None
    context = getattr(session, "context", None)
    if page is None or context is None:
        close = getattr(session, "close", None)
        if callable(close):
            close()
        raise ExpressTakeoverError("登录页未就绪，请重试")
    coro = watch_login(
        page,
        context,
        profile_key=profile_key,
        carrier_type=carrier_type,
        express_session_id=int(express_session_id),
        takeover_session=session,
    )
    try:
        session.add_background(coro)
    except (RuntimeError, TimeoutError, OSError) as exc:
        coro_close = getattr(coro, "close", None)
        if callable(coro_close):
            coro_close()
        logger.warning("express_takeover_add_background_failed user_id=%s", user_id, exc_info=True)
        raise ExpressTakeoverError("远程接管推进任务挂载失败，请重新发起") from exc
    return session


__all__ = [
    "ExpressTakeoverError",
    "LOGIN_WAIT_TIMEOUT_SECONDS",
    "POLL_INTERVAL_SECONDS",
    "start_express_login_takeover",
    "watch_login",
]
