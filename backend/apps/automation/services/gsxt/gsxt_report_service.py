"""国家企业信用信息公示系统报告申请服务（独立模式）。

仅用于直接登录成功后需要 Playwright 完成报告申请的场景。
正常流程（手动验证码登录）已合并到 gsxt_login_service.py 的一体化流程中。

使用 CloakBrowser 管理浏览器生命周期，所有反检测由底层 C++ 引擎处理。
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from django.utils import timezone

from apps.core.infrastructure.sync_async_bridge import run_coro_sync
from apps.core.services.browser import create_browser_async

logger = logging.getLogger("apps.automation")

GSXT_SEARCH_URL = "https://shiming.gsxt.gov.cn/corp-query-homepage.html"
CAPTCHA_TIMEOUT = 180


class GsxtReportError(Exception):
    """报告申请失败异常。"""


async def _wait_captcha_success(
    page: Any, captcha_selector: str, timeout: int = CAPTCHA_TIMEOUT
) -> bool:  # pragma: no cover
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(2)
        try:
            done = await page.evaluate(f"""(() => {{
                const el = document.querySelector('{captcha_selector}');
                return el ? el.className.includes('geetest_lock_success') : false;
            }})()""")
            if done:
                return True
        except Exception:
            logger.debug("检测验证码通过状态失败（已忽略）", exc_info=True)
            return False
    return False


async def _click_company_detail(page: Any, company_name: str, context: Any) -> Any:  # pragma: no cover
    """点击搜索结果中的企业链接，返回详情页 Page。

    gsxt 搜索结果页的每个结果是一个 ``a.search_list_item`` ，企业名称在 ``h1`` 中。
    链接 ``target="_blank"`` 所以详情页会在新标签页打开。
    注意：不能通过直接导航到详情页 URL（会被 WAF 拦截），必须点击链接进入。
    """
    await asyncio.sleep(2)

    link_info = await page.evaluate(
        """(keyword) => {
            const items = document.querySelectorAll('a.search_list_item');
            for (const item of items) {
                const h1 = item.querySelector('h1');
                if (!h1) continue;
                const name = h1.innerText.trim();
                if (name === keyword || name.includes(keyword)) {
                    return { href: item.href, name: name };
                }
            }
            const normalized = keyword.replace(/[()（）\\s]/g, '');
            for (const item of items) {
                const h1 = item.querySelector('h1');
                if (!h1) continue;
                const name = h1.innerText.trim();
                const normName = name.replace(/[()（）\\s]/g, '');
                if (normName.includes(normalized) || normalized.includes(normName)) {
                    return { href: item.href, name: name };
                }
            }
            return null;
        }""",
        company_name,
    )

    if not link_info:
        raise GsxtReportError(f"搜索结果中未找到企业：{company_name}")

    logger.info("找到企业链接: %s", link_info["name"])

    new_page = None

    async def _on_new_page(p: Any) -> None:
        nonlocal new_page
        new_page = p

    context.on("page", _on_new_page)

    try:
        clicked = await page.evaluate(
            """(keyword) => {
                const items = document.querySelectorAll('a.search_list_item');
                for (const item of items) {
                    const h1 = item.querySelector('h1');
                    if (!h1) continue;
                    const name = h1.innerText.trim();
                    if (name === keyword || name.includes(keyword)) {
                        item.click();
                        return true;
                    }
                }
                const normalized = keyword.replace(/[()（）\\s]/g, '');
                for (const item of items) {
                    const h1 = item.querySelector('h1');
                    if (!h1) continue;
                    const name = h1.innerText.trim();
                    const normName = name.replace(/[()（）\\s]/g, '');
                    if (normName.includes(normalized) || normalized.includes(normName)) {
                        item.click();
                        return true;
                    }
                }
                return false;
            }""",
            company_name,
        )
        if clicked:
            await asyncio.sleep(8)
        else:
            logger.warning("JS 点击失败，回退到直接导航")
            await page.goto(link_info["href"], wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(3)
    except Exception as e:
        raise GsxtReportError(f"点击企业链接失败: {e}") from e
    finally:
        context.remove_listener("page", _on_new_page)

    if new_page and not new_page.is_closed():
        try:
            await new_page.wait_for_url("**/*gsxt.gov.cn**", timeout=15000)
        except Exception:
            logger.warning("新标签页等待 URL 超时，当前 URL: %s", new_page.url)
        try:
            await new_page.wait_for_load_state("domcontentloaded", timeout=30000)
        except Exception:
            logger.debug("等待新标签页加载状态超时（已忽略）", exc_info=True)
            pass
        return new_page

    for _attempt in range(5):
        for p in context.pages:
            try:
                url = p.url
                if not p.is_closed() and "gsxt.gov.cn" in url and "search" not in url and "homepage" not in url:
                    try:
                        await p.wait_for_load_state("domcontentloaded", timeout=30000)
                    except Exception:
                        logger.debug("等待候选页面加载状态超时（已忽略）", exc_info=True)
                        pass
                    return p
            except Exception:
                logger.debug("读取候选页面 URL 失败（已忽略）", exc_info=True)
                continue
        await asyncio.sleep(2)

    raise GsxtReportError("详情页未打开，可能被 WAF 拦截")


async def _run_full_flow(task_id: int) -> None:  # pragma: no cover
    """独立报告流程（直接登录成功后，需要 Playwright 搜索+申请报告）。"""
    from asgiref.sync import sync_to_async

    from apps.automation.models.gsxt_report import GsxtReportStatus, GsxtReportTask

    get_task = sync_to_async(GsxtReportTask.objects.select_related("client").get)

    def _save(t: GsxtReportTask, fields: list[str]) -> None:
        t.save(update_fields=fields)

    save_task = sync_to_async(_save)

    task = await get_task(pk=task_id)
    company_name: str = task.company_name
    credit_code: str = task.credit_code or ""

    task.status = GsxtReportStatus.WAITING_CAPTCHA
    task.error_message = f"正在搜索：{company_name}，请完成验证码"
    await save_task(task, ["status", "error_message"])

    async with create_browser_async("gsxt", session_id="gsxt") as (page, context):
        # 导航到搜索页
        await page.goto(GSXT_SEARCH_URL, wait_until="domcontentloaded", timeout=60000)
        logger.info("已导航到搜索页: %s", page.url)

        detail_page = None

        try:
            await asyncio.sleep(2)
            await page.fill("#keyword", company_name)
            await asyncio.sleep(0.5)
            await page.click("#btn_query")

            logger.info("已点击搜索，等待用户完成验证码...")

            search_deadline = time.monotonic() + CAPTCHA_TIMEOUT
            while time.monotonic() < search_deadline:
                await asyncio.sleep(2)
                try:
                    if "corp-query-search-1" in page.url:
                        break
                except Exception:
                    logger.debug("读取搜索结果页 URL 失败（已忽略）", exc_info=True)
                    pass

            task.error_message = "已找到搜索结果，正在进入详情页"
            await save_task(task, ["error_message"])

            try:
                detail_page = await _click_company_detail(page, company_name, context)
            except GsxtReportError:
                if not credit_code:
                    raise
                logger.info("改用信用代码搜索: %s", credit_code)
                await page.fill("#keyword", credit_code)
                await page.click("#btn_query")
                await asyncio.sleep(5)
                detail_page = await _click_company_detail(page, company_name, context)

            task.error_message = "已进入详情页，请完成发送报告验证码"
            await save_task(task, ["error_message"])

            target = detail_page or page
            # 详情页改版后，"发送报告"按钮藏在"更多"下拉菜单中
            # 流程：点击 #moreActionsToggle → 显示 #moreActionsMenu → 点击 #btn_send_pdf
            try:
                await target.wait_for_selector("#moreActionsToggle", timeout=30000)
                # 用 force=True 绕过可能的遮挡层（如透明 overlay）
                await target.click("#moreActionsToggle", force=True)
                logger.info("已点击'更多'按钮，等待下拉菜单显示...")
                # 等待下拉菜单实际可见（而非固定 sleep）
                await target.wait_for_selector("#moreActionsMenu", state="visible", timeout=10000)
                await asyncio.sleep(0.5)
            except Exception:
                logger.warning("未找到'更多'按钮或下拉菜单未展开，尝试直接点击 #btn_send_pdf")

            try:
                await target.wait_for_selector("#btn_send_pdf", state="visible", timeout=15000)
            except Exception:
                raise GsxtReportError("详情页未找到发送报告按钮，可能页面未完全加载")

            await target.click("#btn_send_pdf", force=True)

            done = await _wait_captcha_success(
                target,
                ".geetest_captcha.geetest_bind.geetest_lock_success",
                CAPTCHA_TIMEOUT,
            )
            if not done:
                raise GsxtReportError(f"等待发送报告验证码超时（{CAPTCHA_TIMEOUT}秒）")

            await target.wait_for_selector("#send_pdf_dialog", state="visible", timeout=10000)
            await target.click("#send_pdf_dialog div[onclick*='sendPdf']")

            dialog_msg = ""

            async def handle_dialog(dialog: object) -> None:
                nonlocal dialog_msg
                dialog_msg = getattr(dialog, "message", "")
                await dialog.accept()  # type: ignore[attr-defined]

            target.on("dialog", handle_dialog)
            await asyncio.sleep(5)
            target.remove_listener("dialog", handle_dialog)
            logger.info("发送报告结果: %s", dialog_msg)

            # S09-04（2026-11-23 二轮审计）：原实现抓到 dialog 文本却不判失败，无条件写
            # WAITING_EMAIL，于是页面明确提示「发送失败」时任务仍记为「已发送待收邮件」，
            # 30 分钟后才落 FAILED 且 GSXT 给的失败原因丢失（只在 stdout 日志里）。
            # 现在与 gsxt_login_service 的同段流程对齐：dialog 报错即抛，由外层异常分支落 FAILED。
            if dialog_msg and ("失败" in dialog_msg or "error" in dialog_msg.lower()):
                raise GsxtReportError(f"发送报告失败：{dialog_msg}")

            task.status = GsxtReportStatus.WAITING_EMAIL
            task.error_message = "报告已发送到邮箱，正在自动轮询收取…"
            await save_task(task, ["status", "error_message"])
            logger.info("任务 %d：报告申请成功，启动邮件轮询", task_id)

            from datetime import timedelta

            from apps.core.tasking import ScheduleQueryService

            def _schedule_email_check() -> None:  # pragma: no cover
                ScheduleQueryService().create_once_schedule(
                    func="apps.automation.tasks.gsxt_tasks.check_gsxt_report_email",
                    args=f"{task_id},{task.company_name!r}",
                    name=f"gsxt_email_first_{task_id}",
                    next_run=timezone.now() + timedelta(seconds=60),
                )

            await sync_to_async(_schedule_email_check)()

        except Exception as e:
            task.status = GsxtReportStatus.FAILED
            task.error_message = str(e)
            await save_task(task, ["status", "error_message"])
            logger.exception("任务 %d 失败: %s", task_id, e)


def start_report_flow(task_id: int) -> None:  # pragma: no cover
    """非阻塞入口。"""

    def _run() -> None:
        run_coro_sync(_run_full_flow(task_id))

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    logger.info("报告申请后台线程已启动，task_id=%d", task_id)


class GsxtReportService:
    """Class-based facade for GSXT report workflow."""

    def start_report_flow(self, task_id: int) -> None:  # pragma: no cover
        start_report_flow(task_id)
