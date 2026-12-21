"""金诚同达 OA 利益冲突信息预检 — Playwright 自动化。

复用 JtnAuthService 的 cookie 持久化复用机制（登录态有效时不再重新登录），
打开"利益冲突信息预检"页面，填入当事人名称并搜索，保持浏览器打开供律师查看。
"""

from __future__ import annotations

import logging
from typing import Any

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from apps.core.services.browser import BrowserSessionHandle, close_browser_session, create_browser_async_manual
from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context

from ..auth.service import JtnAuthService
from .constants import CONFLICT_CHECK_URL, KEYWORD_SELECTOR, SEARCH_BTN_SELECTOR

logger = logging.getLogger("apps.oa_filing.jtn_conflict_check")


class PlaywrightConflictCheckMixin:
    """Playwright 利冲检查页面自动化 mixin。"""

    _account: str
    _password: str
    _auth: JtnAuthService

    async def _open_page(self: Any, keyword: str) -> BrowserSessionHandle:
        """打开利冲检查页面，填入当事人名称并搜索，返回浏览器会话句柄（长生命周期）。"""
        session = await create_browser_async_manual("jtn")
        page, context = session.page, session.context
        # 浏览器关闭后的回收由 adapter.wait_open_browsers_closed 负责（调度器压住
        # 事件循环直到用户关掉浏览器）；脚本执行中途的异常路径在下方 except 里
        # 通过工厂的 close_browser_session 显式回收。

        try:
            # ── 登录（优先复用缓存 cookies，失效则 SSO 扫码） ──
            already_on_target = await self._login(page, context)

            # ── 导航到利冲预检页面（验活已到达目标页时跳过二次 goto） ──
            if not already_on_target:
                await self._navigate(page)

            # ── 填入当事人名称并搜索 ──
            await self._search_by_name(page, keyword)

            logger.info("利冲检查页面已打开: %s", page.url)
            return session

        except Exception:
            await close_browser_session(session)
            raise

    async def _login(self: Any, page: Page, context: Any) -> bool:  # pragma: no cover
        """登录 OA：优先缓存/纯 HTTP 无感续期，失败才在当前页面 SSO 扫码。

        返回是否已停留在利冲预检目标页（True 时调用方跳过 _navigate 的二次 goto）。
        """
        from ..session_manager import fetch_headless_cookies

        cached = self._auth.load_cookies()
        if not cached:
            refreshed = await fetch_headless_cookies(
                self._auth, account=self._account, password=self._password, probe_url=CONFLICT_CHECK_URL
            )
            if refreshed:
                cached = refreshed
                logger.info("纯 HTTP 无感刷新成功，直接注入利冲检查会话（免扫码）")
        if cached:
            logger.info("使用缓存 cookies 登录利冲检查页面")
            await inject_to_context(context, cached)
            await page.goto(CONFLICT_CHECK_URL, wait_until="domcontentloaded", timeout=60_000)
            if "login" not in page.url.lower():
                logger.info("Cookies 有效，已进入利冲检查页面")
                return True
            logger.warning("缓存 cookies 已失效，尝试纯 HTTP 无感续期")
            refreshed = await fetch_headless_cookies(
                self._auth, account=self._account, password=self._password, probe_url=CONFLICT_CHECK_URL
            )
            if refreshed:
                await inject_to_context(context, refreshed)
                await page.goto(CONFLICT_CHECK_URL, wait_until="domcontentloaded", timeout=60_000)
                if "login" not in page.url.lower():
                    logger.info("无感续期成功，已进入利冲检查页面")
                    return True
            logger.warning("无感续期失败，执行 SSO 扫码登录")

        cookies = await self._auth.perform_sso_login(page, context)
        await inject_to_context(context, cookies)
        return False

    async def _navigate(self: Any, page: Page) -> None:  # pragma: no cover
        """导航到利冲信息预检页面。"""
        logger.info("导航到利冲预检页面: %s", CONFLICT_CHECK_URL)
        await page.goto(CONFLICT_CHECK_URL, wait_until="domcontentloaded", timeout=60_000)

        if "login" in page.url.lower():
            logger.warning("当前在登录页，等待 SSO 扫码...")
            await page.wait_for_url("**/ims.jtn.com/projflw/**", timeout=180_000)

        # 等关键词输入框渲染完成（替代固定 sleep）
        await page.wait_for_selector(KEYWORD_SELECTOR, timeout=15_000)
        logger.info("已进入利冲预检页面: %s", page.url)

    async def _search_by_name(self: Any, page: Page, keyword: str) -> None:  # pragma: no cover
        """在关键词输入框填入当事人名称并点击搜索。

        该输入框是 OA 联想组件（readonly + _ims_acprev），playwright fill() 拒绝写只读元素，
        需用 JS 移除 readonly 后写入 value 并派发 input/change 事件。
        """
        logger.info("利冲预检关键词: %s", keyword)
        found = await page.evaluate(
            """({ sel, value }) => {
                const el = document.querySelector(sel);
                if (!el) return false;
                el.removeAttribute("readonly");
                el.value = value;
                el.dispatchEvent(new Event("input", { bubbles: true }));
                el.dispatchEvent(new Event("change", { bubbles: true }));
                return true;
            }""",
            {"sel": KEYWORD_SELECTOR, "value": keyword},
        )
        if not found:
            raise RuntimeError(f"未找到利冲预检关键词输入框: {KEYWORD_SELECTOR}")
        await page.wait_for_selector(SEARCH_BTN_SELECTOR, timeout=10_000)
        # 等搜索的 POST 回包（替代固定 sleep(4)）；无回包时保留页面交人工查看
        try:
            async with page.expect_response(
                lambda resp: "projconfictfirst" in resp.url.lower() and resp.request.method == "POST",
                timeout=12_000,
            ):
                await page.click(SEARCH_BTN_SELECTOR)
        except PlaywrightTimeoutError:
            logger.warning("利冲预检搜索 12 秒内未收到 POST 回包，结果可能仍在渲染，请人工查看页面")
        logger.info("利冲预检搜索已完成")
