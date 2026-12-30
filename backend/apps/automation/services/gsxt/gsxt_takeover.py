"""GSXT 企业信用报告 —— 无头浏览器接管 + 后台推进协程。

链路：律师在 5090 接管弹窗里手动过极验滑块/点发送报告，后端在同一个无头会话里
``asyncio.Task`` 推进：登录成功 → 进搜索页填企业名并点查询 → 点结果进详情（新标签页
自动切推流）→ 打开「更多」→ 点发送报告 → 等极验通过 → 点弹窗发送 → 收弹窗结果 →
置 ``WAITING_EMAIL`` 并调度邮件轮询。

设计约束：
- ``prepare(page, context)`` 只做「填账号密码 + 点登录」后立刻返回（不 await 全流程），
  这样 ``TakeoverSession._start_coro`` 先开启推流，接管者第一帧就是已填好的登录页。
- 推进协程在 ``start_for_user`` 返回后通过 ``session.add_background(...)`` 挂到会话
  loop 上，会话 close 时由 ``TakeoverSession._shutdown_coro`` 统一取消。
- 所有 task 状态写库走 ``_set_task_status``（``sync_to_async`` 默认 thread_sensitive），
  不把堆栈写进 DB 的 ``error_message``。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from asgiref.sync import sync_to_async
from django.utils import timezone
from playwright.async_api import Error as _PWError

from apps.automation.services.gsxt.gsxt_login_service import (
    GSXT_LOGIN_URL,
    GSXT_SEARCH_URL,
    GsxtReportError,
    _click_company_detail,
)

logger = logging.getLogger("apps.automation")

# 各阶段等待上限（秒）
LOGIN_WAIT_TIMEOUT = 480.0
SEARCH_WAIT_TIMEOUT = 480.0
SEND_CAPTCHA_TIMEOUT = 480.0
POLL_INTERVAL = 1.0

# 详情页元素等待（毫秒，对齐旧 `_run_full_flow` 的 selector 与等待语义）
DETAIL_LOAD_TIMEOUT_MS = 30000
MORE_TOGGLE_TIMEOUT_MS = 60000
MORE_MENU_TIMEOUT_MS = 10000
SEND_PDF_BTN_TIMEOUT_MS = 15000
SEND_DIALOG_TIMEOUT_MS = 10000

# 弹窗发送后的 alert 等待 / 完成后保留接管的缓冲（让律师看清结果）
DIALOG_WAIT_SECONDS = 8.0
FINISH_HOLD_SECONDS = 15.0
ACTIVE_PAGE_WAIT_SECONDS = 15.0
RETRY_SEARCH_WAIT_SECONDS = 5.0

STATUS_WAITING_CAPTCHA = "waiting_captcha"
STATUS_WAITING_EMAIL = "waiting_email"
STATUS_FAILED = "failed"

_GEETEST_SELECTOR = ".geetest_captcha.geetest_bind.geetest_lock_success"
_GEETEST_JS = (
    "(() => { const el = document.querySelector('.geetest_captcha.geetest_bind.geetest_lock_success');"
    " return el ? String(el.className || '').includes('geetest_lock_success') : false; })()"
)


class GsxtTakeoverError(Exception):
    """GSXT 远程接管启动/推进失败。"""


def _failure_message(exc: BaseException) -> str:
    """把异常收敛为可写进 DB 的可读短语（不写堆栈）。"""
    if isinstance(exc, GsxtReportError):
        return str(exc) or "报告申请失败"
    if isinstance(exc, TimeoutError):
        return "页面响应超时，请重新发起获取企业信用报告"
    if isinstance(exc, _PWError):
        return "浏览器页面操作失败，请重新发起获取企业信用报告"
    return "页面操作失败，请重新发起获取企业信用报告"


async def _sleep(seconds: float) -> None:
    """单点可打桩的 sleep（测试替换它，避免 patch 全局 asyncio.sleep）。"""
    await asyncio.sleep(seconds)


async def _set_task_status(task_id: int, status: str, message: str) -> None:
    """更新任务状态与可读提示（ORM 走 sync_to_async 默认 thread_sensitive）。"""

    def _update() -> None:
        from apps.automation.models.gsxt_report import GsxtReportTask

        GsxtReportTask.objects.filter(pk=task_id).update(
            status=status,
            error_message=message,
            updated_at=timezone.now(),
        )

    await sync_to_async(_update)()


async def _mark_login_success(credential: Any) -> None:
    """记录凭证最近登录成功时间（无凭证对象时跳过）。"""
    if credential is None or not callable(getattr(credential, "save", None)):
        return

    def _save() -> None:
        credential.last_login_success_at = timezone.now()
        credential.save(update_fields=["last_login_success_at"])

    await sync_to_async(_save)()


async def _schedule_email_check(task_id: int, company_name: str) -> None:
    """调度 60 秒后开始的邮件轮询（与旧 `_run_full_flow` 同口径）。"""
    from datetime import timedelta

    def _schedule() -> None:
        from apps.core.tasking import ScheduleQueryService

        ScheduleQueryService().create_once_schedule(
            func="apps.automation.tasks.gsxt_tasks.check_gsxt_report_email",
            args=f"{task_id},{company_name!r}",
            name=f"gsxt_email_first_{task_id}",
            next_run=timezone.now() + timedelta(seconds=60),
        )

    await sync_to_async(_schedule)()


def _current_url(page: Any) -> str:
    try:
        return str(getattr(page, "url", "") or "")
    except (RuntimeError, ValueError, AttributeError):
        return ""


async def _wait_url(page: Any, predicate: Any, *, timeout: float) -> str:
    """轮询 page.url 直到 predicate 为真；返回命中的 URL，超时返回空串。"""
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        url = _current_url(page)
        if url and predicate(url):
            return url
        if time.monotonic() >= deadline:
            return ""
        await _sleep(POLL_INTERVAL)


async def _wait_geetest_success(page: Any, *, timeout: float) -> bool:
    """每 POLL_INTERVAL 秒检查极验滑块是否通过（class 含 geetest_lock_success）。"""
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        try:
            done = await page.evaluate(_GEETEST_JS)
        except (_PWError, RuntimeError, OSError, ValueError, TypeError, AttributeError):
            # 页面导航/关闭期间的 evaluate 异常按未通过处理
            logger.debug("gsxt_takeover_captcha_evaluate_failed", exc_info=True)
            done = False
        if bool(done):
            return True
        if time.monotonic() >= deadline:
            return False
        await _sleep(POLL_INTERVAL)


async def _wait_active_page(session: Any, target: Any, *, timeout: float) -> None:
    """等接管会话把推流/输入切到详情页（新标签页自动跟随有短暂延迟）。"""
    getter = getattr(session, "current_page", None)
    if not callable(getter):
        return
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if getter() is target:
            return
        if time.monotonic() >= deadline:
            return
        await _sleep(POLL_INTERVAL)


async def _open_detail_actions(detail: Any) -> None:
    """详情页打开「更多」菜单 → 等「发送报告」按钮可见（对齐旧流程 selector）。"""
    try:
        await detail.wait_for_load_state("domcontentloaded", timeout=DETAIL_LOAD_TIMEOUT_MS)
    except (_PWError, TimeoutError, RuntimeError, OSError, ValueError):
        logger.warning("gsxt_takeover_detail_load_timeout")
    await _sleep(3)
    logger.info("gsxt_takeover_detail_url url=%s", _current_url(detail)[:120])

    try:
        await detail.wait_for_selector("#moreActionsToggle", timeout=MORE_TOGGLE_TIMEOUT_MS)
        await detail.click("#moreActionsToggle", force=True)
        logger.info("gsxt_takeover_more_clicked")
        await detail.wait_for_selector("#moreActionsMenu", state="visible", timeout=MORE_MENU_TIMEOUT_MS)
        await _sleep(0.5)
    except (_PWError, TimeoutError, RuntimeError, OSError, ValueError):
        logger.warning("gsxt_takeover_more_menu_unavailable")

    try:
        await detail.wait_for_selector("#btn_send_pdf", state="visible", timeout=SEND_PDF_BTN_TIMEOUT_MS)
    except (_PWError, TimeoutError, RuntimeError, OSError, ValueError) as exc:
        raise GsxtReportError("详情页未找到发送报告按钮，可能页面未完全加载") from exc
    await detail.click("#btn_send_pdf", force=True)
    logger.info("gsxt_takeover_send_pdf_clicked")


async def _send_and_read_dialog(detail: Any) -> str:
    """点弹窗发送按钮并读取 alert message（监听先于点击，避免错过 alert）。"""
    dialog_msg = ""
    dialog_event = asyncio.Event()

    async def _on_dialog(dialog: Any) -> None:
        nonlocal dialog_msg
        dialog_msg = str(getattr(dialog, "message", "") or "")
        accept = getattr(dialog, "accept", None)
        if callable(accept):
            try:
                result = accept()
                if hasattr(result, "__await__"):
                    await result
            except (RuntimeError, OSError, ValueError, TypeError):
                logger.debug("gsxt_takeover_dialog_accept_failed", exc_info=True)
        dialog_event.set()

    detail.on("dialog", _on_dialog)
    try:
        try:
            await detail.wait_for_selector("#send_pdf_dialog", state="visible", timeout=SEND_DIALOG_TIMEOUT_MS)
        except (_PWError, TimeoutError, RuntimeError, OSError, ValueError) as exc:
            raise GsxtReportError("发送报告弹窗未出现") from exc
        await detail.click("#send_pdf_dialog div[onclick*='sendPdf']")
        try:
            await asyncio.wait_for(dialog_event.wait(), timeout=DIALOG_WAIT_SECONDS)
        except TimeoutError:
            logger.info("gsxt_takeover_dialog_timeout")
    finally:
        remove = getattr(detail, "remove_listener", None)
        if callable(remove):
            try:
                remove("dialog", _on_dialog)
            except (RuntimeError, ValueError):
                logger.debug("gsxt_takeover_remove_dialog_listener_failed", exc_info=True)
    return dialog_msg


async def _resolve_detail_page(page: Any, context: Any, company_name: str, credit_code: str) -> Any:
    """搜索结果页点击企业名进入详情；名称匹配失败且有信用代码时改用信用代码搜索。"""
    try:
        return await _click_company_detail(page, company_name, context, allow_any_result=True)
    except GsxtReportError:
        if not credit_code:
            raise
        logger.info("gsxt_takeover_retry_with_credit_code")
        await page.fill("#keyword", credit_code)
        await _sleep(0.5)
        await page.click("#btn_query")
        await _sleep(RETRY_SEARCH_WAIT_SECONDS)
        return await _click_company_detail(page, company_name, context)


async def run_flow(
    session: Any,
    page: Any,
    context: Any,
    *,
    task_id: int,
    company_name: str,
    credit_code: str = "",
    credential: Any = None,
) -> None:
    """后台推进协程：登录 → 搜索 → 详情 → 发送报告 → WAITING_EMAIL。"""
    try:
        await _set_task_status(task_id, STATUS_WAITING_CAPTCHA, "请在远程接管窗口内完成登录验证码")

        # ── 阶段 1：等律师在接管弹窗里过登录极验 ──
        login_url = await _wait_url(page, lambda url: "rllogin" not in url, timeout=LOGIN_WAIT_TIMEOUT)
        if not login_url:
            await _set_task_status(task_id, STATUS_FAILED, f"等待登录验证码超时（{int(LOGIN_WAIT_TIMEOUT)}秒）")
            logger.warning("gsxt_takeover_login_timeout task_id=%s", task_id)
            return
        logger.info("gsxt_takeover_login_ok task_id=%s url=%s", task_id, login_url[:120])
        try:
            await _mark_login_success(credential)
        except (RuntimeError, ValueError, OSError):
            logger.warning("gsxt_takeover_mark_login_success_failed task_id=%s", task_id, exc_info=True)

        # ── 阶段 2：搜索企业 ──
        await _set_task_status(task_id, STATUS_WAITING_CAPTCHA, f"正在搜索：{company_name}，请完成验证码")
        await page.goto(GSXT_SEARCH_URL, wait_until="domcontentloaded", timeout=60000)
        await _sleep(2)
        await page.fill("#keyword", company_name)
        await _sleep(0.5)
        await page.click("#btn_query")
        logger.info("gsxt_takeover_search_submitted task_id=%s", task_id)

        search_url = await _wait_url(page, lambda url: "corp-query-search-1" in url, timeout=SEARCH_WAIT_TIMEOUT)
        if not search_url:
            await _set_task_status(task_id, STATUS_FAILED, f"等待搜索结果超时（{int(SEARCH_WAIT_TIMEOUT)}秒）")
            logger.warning("gsxt_takeover_search_timeout task_id=%s", task_id)
            return

        await _set_task_status(task_id, STATUS_WAITING_CAPTCHA, "已找到搜索结果，正在进入详情页")
        detail_page = await _resolve_detail_page(page, context, company_name, credit_code)

        # ── 阶段 3：详情页 → 更多 → 发送报告 → 极验 → 弹窗发送 ──
        await _set_task_status(task_id, STATUS_WAITING_CAPTCHA, "已进入详情页，请完成发送报告验证码")
        await _wait_active_page(session, detail_page, timeout=ACTIVE_PAGE_WAIT_SECONDS)
        await _open_detail_actions(detail_page)

        captcha_ok = await _wait_geetest_success(detail_page, timeout=SEND_CAPTCHA_TIMEOUT)
        if not captcha_ok:
            await _set_task_status(task_id, STATUS_FAILED, f"等待发送报告验证码超时（{int(SEND_CAPTCHA_TIMEOUT)}秒）")
            logger.warning("gsxt_takeover_send_captcha_timeout task_id=%s", task_id)
            return

        dialog_msg = await _send_and_read_dialog(detail_page)
        logger.info("gsxt_takeover_dialog_result task_id=%s message=%s", task_id, dialog_msg[:120])
        if dialog_msg and ("失败" in dialog_msg or "error" in dialog_msg.lower()):
            raise GsxtReportError(f"发送报告失败：{dialog_msg}")

        # ── 阶段 4：收尾 → 邮件轮询 → 留 15s 后关闭会话 ──
        await _set_task_status(task_id, STATUS_WAITING_EMAIL, "报告已发送到邮箱，正在自动轮询收取…")
        await _schedule_email_check(task_id, company_name)
        logger.info("gsxt_takeover_waiting_email task_id=%s", task_id)
        await _sleep(FINISH_HOLD_SECONDS)
        close = getattr(session, "close", None)
        if callable(close):
            close()
    except asyncio.CancelledError:
        logger.info("gsxt_takeover_cancelled task_id=%s", task_id)
        raise
    except (
        GsxtReportError,
        _PWError,
        TimeoutError,
        RuntimeError,
        OSError,
        ValueError,
        AttributeError,
        KeyError,
    ) as exc:
        logger.exception("gsxt_takeover_failed task_id=%s error=%s", task_id, exc)
        try:
            await _set_task_status(task_id, STATUS_FAILED, _failure_message(exc))
        except (RuntimeError, OSError, ValueError, AttributeError):
            logger.warning("gsxt_takeover_mark_failed_error task_id=%s", task_id, exc_info=True)


async def _prepare_login(page: Any, context: Any, *, credential: Any, holder: dict[str, Any]) -> None:
    """prepare 钩子：只填账号密码并点登录，立刻返回以先开启推流。"""
    holder["page"] = page
    holder["context"] = context
    await page.fill("#UserName", str(getattr(credential, "account", "") or ""))
    await page.fill("#gsxtp", str(getattr(credential, "password", "") or ""))
    await page.click("button:has-text('登录')")
    logger.info("gsxt_takeover_login_submitted")


def start_gsxt_takeover(
    *,
    user_id: int,
    credential: Any,
    task_id: int,
    company_name: str,
    credit_code: str = "",
) -> Any:
    """为当前律师启动 GSXT 无头接管会话并把推进协程挂到会话 loop 上。

    Returns:
        ``TakeoverSession``（含 ``session_id`` / ``url`` / ``status``）。
    """
    from apps.core.services.browser.takeover.manager import get_takeover_manager

    holder: dict[str, Any] = {}

    async def prepare(page: Any, context: Any) -> None:
        await _prepare_login(page, context, credential=credential, holder=holder)

    session = get_takeover_manager().start_for_user(int(user_id), GSXT_LOGIN_URL, prepare=prepare)
    page = holder.get("page") or (session.current_page() if callable(getattr(session, "current_page", None)) else None)
    context = holder.get("context") or getattr(session, "context", None)
    if page is None:
        close = getattr(session, "close", None)
        if callable(close):
            close()
        raise GsxtTakeoverError("登录页未就绪，请重试")
    coro = run_flow(
        session,
        page,
        context,
        task_id=task_id,
        company_name=company_name,
        credit_code=credit_code,
        credential=credential,
    )
    try:
        session.add_background(coro)
    except (RuntimeError, TimeoutError, OSError) as exc:
        coro_close = getattr(coro, "close", None)
        if callable(coro_close):
            coro_close()
        logger.warning("gsxt_takeover_add_background_failed task_id=%s", task_id, exc_info=True)
        raise GsxtTakeoverError("远程接管推进任务挂载失败，请重新发起") from exc
    return session


__all__ = [
    "GsxtTakeoverError",
    "run_flow",
    "start_gsxt_takeover",
]
