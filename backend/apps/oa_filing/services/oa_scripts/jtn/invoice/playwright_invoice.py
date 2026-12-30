"""金诚同达 OA 发票申请 — Playwright 自动化。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

from playwright.async_api import Page

from apps.core.exceptions import ValidationException
from apps.core.services.browser import BrowserSessionHandle, close_browser_session, create_browser_async_manual

from ..auth.service import JtnAuthService, inject_to_context

logger = logging.getLogger("apps.oa_filing.jtn_invoice")

_INVOICE_URL = (
    "https://ims.jtn.com/invoice/ProjectFapiaoRequest.aspx"
    "?FirstModel=FINANCE&SecondModel=FINANCE002&ThirdModel=FINANCE002-04"
)
# 开票申请页（ProjectID=律所ID/GUID 直达，跳过列表页搜案号）；表单元素 id 带页面前缀，
# 统一用 `[id$="_<后缀>"]` 后缀选择器定位，不依赖前缀变化。
_FAPIAO_FORM_URL = (
    "https://ims.jtn.com/invoice/FapiaoRequestReg.aspx?ProjectID={project_id}"
    "&FirstModel=FINANCE&SecondModel=FINANCE002&ThirdModel=FINANCE002-04"
)
# 发票类型：1=普票（第三方开票可能移除 0/4，1 实测始终在；找不到 1 取首个非空 option）。
_INVOICE_TYPE_GENERAL = "1"
# 预填脚本：页面是 jQuery + 内联 onchange（getbillamt 重算律师费/税金/大写），必须走
# 原生 value setter 并派发 input/change 事件，否则 onchange 不触发。顺序固定为
# 发票类型 → 金额 → 备注（类型为空时 getbillamt 会 alert 并把金额重置 0）。
# 只预填，绝对不点保存/不提交表单，留给律师核对后自己提交。
_FILL_FAPIAO_JS = """({typeVal, amt, memo}) => {
    const q = s => document.querySelector(`[id$="_${s}"]`);
    const setVal = (el, v) => {
        const proto = el.tagName === 'TEXTAREA'
            ? HTMLTextAreaElement.prototype
            : (el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype);
        const d = Object.getOwnPropertyDescriptor(proto, 'value');
        if (d && d.set) d.set.call(el, v);
        else el.value = v;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    const sel = q('fp_Addtype');
    if (sel) {
        const opts = Array.from(sel.options).filter(o => o.value);
        const t = opts.find(o => o.value === typeVal) || opts[0];
        if (t) setVal(sel, t.value);
    }
    const a = q('fp_sum_amt1');
    if (a && amt) setVal(a, amt);
    const m = q('fp_memo1');
    if (m && memo) setVal(m, memo);
    return {
        type: sel ? sel.value : null,
        amt: a ? a.value : null,
        memo: m ? m.value : null,
        fee: q('fp_amount1') ? q('fp_amount1').value : null,
        tax: q('fp_tax_amt1') ? q('fp_tax_amt1').value : null,
    };
}"""
_CASE_NO_INPUT = "#ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_project_no"
_SEARCH_BTN_XP = '//*[@id="wrap"]/div[1]/div[2]/div/div[4]/div[2]/table/tbody/tr[5]/td[3]/div/a'

# 查找后轮询目标案件行的步数与次数（0.25s × 48 ≈ 12s，行出现即停）
_ROW_POLL_INTERVAL = 0.25
_ROW_POLL_ATTEMPTS = 48


def _fapiao_form_url(project_id: str) -> str:
    """开票申请页直达 URL（ProjectID 为合同上的律所 OA 案件 GUID）。"""
    return _FAPIAO_FORM_URL.format(project_id=quote(project_id, safe=""))


def _should_prefill(amount: str | None, memo: str, project_id: str) -> bool:
    """是否需要预填：只有带新参数（直达或显式金额/备注）才跑 evaluate，旧调用行为不变。"""
    return bool(project_id or amount or memo)


OA_SESSION_MISSING_MESSAGE = "OA 登录态失效，请先扫码登录 OA 后再试"


class InvoicePrepareError(ValidationException):
    """开票接管预填阶段的可读业务失败（HTTP 400，前端直接展示文案）。"""

    def __init__(self, message: str = "无法自动进入 OA 开票申请页，请稍后重试") -> None:
        super().__init__(message=message, code="INVOICE_PREPARE_FAILED")


class OASessionMissingError(ValidationException):
    """OA 登录态缺失/失效：不在无头会话里阻塞等扫码，直接让前端提示先扫码。"""

    def __init__(self, message: str = OA_SESSION_MISSING_MESSAGE) -> None:
        super().__init__(message=message, code="OA_SESSION_MISSING")


class PlaywrightInvoiceMixin:
    """Playwright 发票页面自动化 mixin。"""

    _account: str
    _password: str
    _auth: JtnAuthService

    async def _open_page(
        self: Any,
        oa_case_number: str,
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
    ) -> BrowserSessionHandle:
        """打开开票申请页并预填 普票/金额/备注，返回浏览器会话句柄（长生命周期，留给律师核对提交）。

        project_id（律所ID/GUID）非空时登录后直达 `FapiaoRequestReg.aspx?ProjectID=...`；
        为空时沿用「输入案件编号→搜索→行级定位→点申请入口」的备用链路。不点保存/不提交。
        """
        project_id = str(project_id or "").strip()
        session = await create_browser_async_manual("jtn")
        page, context = session.page, session.context
        # 浏览器关闭后的回收由 adapter.wait_open_browsers_closed 负责（调度器压住
        # 事件循环直到用户关掉浏览器）；脚本执行中途的异常路径在下方 except 里
        # 通过工厂的 close_browser_session 显式回收。

        try:
            # ── 登录 ──
            from ..session_manager import fetch_headless_cookies

            cached = self._auth.load_cookies()
            already_on_target = False
            if not cached:
                refreshed = await fetch_headless_cookies(
                    self._auth, account=self._account, password=self._password, probe_url=_INVOICE_URL
                )
                if refreshed:
                    cached = refreshed
                    logger.info("纯 HTTP 无感刷新成功，直接注入发票页会话（免扫码）")
            if cached:
                logger.info("使用缓存 cookies 登录发票页面")
                await inject_to_context(context, cached)
                await page.goto(_INVOICE_URL, wait_until="domcontentloaded", timeout=60_000)
                if "login" not in page.url.lower():
                    logger.info("Cookies 有效，已进入发票页面")
                    already_on_target = True
                else:
                    logger.warning("缓存 cookies 已失效，尝试纯 HTTP 无感续期")
                    refreshed = await fetch_headless_cookies(
                        self._auth, account=self._account, password=self._password, probe_url=_INVOICE_URL
                    )
                    if refreshed:
                        await inject_to_context(context, refreshed)
                        await page.goto(_INVOICE_URL, wait_until="domcontentloaded", timeout=60_000)
                    if "login" in page.url.lower():
                        logger.warning("无感续期失败，执行 SSO 扫码登录")
                        cookies = await self._auth.perform_sso_login(page, context)
                        await inject_to_context(context, cookies)
                    else:
                        already_on_target = True
            else:
                logger.info("无缓存 cookies，执行 SSO 扫码登录")
                # 在当前页面执行 SSO 扫码，复用已有浏览器窗口
                cookies = await self._auth.perform_sso_login(page, context)
                await inject_to_context(context, cookies)

            # ── 导航到发票页面（登录验活已到达目标页则跳过二次 goto） ──
            if not already_on_target:
                await page.goto(_INVOICE_URL, wait_until="domcontentloaded", timeout=60_000)

            if "login" in page.url.lower():
                logger.warning("当前在登录页，等待 SSO 扫码...")
                await page.wait_for_url("**/ims.jtn.com/invoice/**", timeout=180_000)

            logger.info("已进入发票管理页面: %s", page.url)

            # ── 直达开票申请页（有律所ID/GUID 时跳过列表页搜索） ──
            if project_id:
                await page.goto(_fapiao_form_url(project_id), wait_until="domcontentloaded", timeout=60_000)
                if "login" in page.url.lower():
                    logger.warning("直达开票申请页仍在登录页，等待 SSO 扫码...")
                    await page.wait_for_url("**/ims.jtn.com/invoice/**", timeout=180_000)
                await page.wait_for_load_state("domcontentloaded", timeout=15_000)
                await self._prefill_fapiao(page, amount, memo)
                return session

            # ── 输入案件编号 ──
            if oa_case_number:
                entered = await self._search_and_open_fapiao_form(page, oa_case_number)
                if entered and _should_prefill(amount, memo, project_id):
                    await self._prefill_fapiao(page, amount, memo)

            logger.info("开票页面已打开")
            return session

        except Exception:
            await close_browser_session(session)
            raise

    async def _search_and_open_fapiao_form(self: Any, page: Page, oa_case_number: str) -> bool:
        """列表页输入案件编号 → 查找 → 行级定位 → 点申请入口；返回是否进入表单页。

        必须命中目标案件所在行：查找静默失败时点首行会打开别的案件的申请页
        （业务错误比报错更糟），因此未命中不兜底点击。
        """
        logger.info("输入案件编号: %s", oa_case_number)
        await page.wait_for_selector(_CASE_NO_INPUT, state="attached", timeout=30_000)
        case_input_id = _CASE_NO_INPUT.lstrip("#")
        await page.evaluate(
            """({ inputId, value }) => {
                const el = document.getElementById(inputId);
                if (el) {
                    el.removeAttribute('readonly');
                    el.removeAttribute('disabled');
                    el.value = value;
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }
            }""",
            {"inputId": case_input_id, "value": oa_case_number},
        )

        # ── 点击查找 ──
        logger.info("点击查找按钮")
        search_btn = page.locator(f"xpath={_SEARCH_BTN_XP}")
        count = await search_btn.count()
        if count > 0:
            await search_btn.click(timeout=10_000)
        else:
            logger.warning("XPath 未找到查找按钮，跳过")

        row_xpath = f'//tr[contains(., "{oa_case_number}")]'
        row = page.locator(f"xpath={row_xpath}")
        row_found = False
        for _ in range(_ROW_POLL_ATTEMPTS):
            if await row.count() > 0:
                row_found = True
                break
            await asyncio.sleep(_ROW_POLL_INTERVAL)

        if not row_found:
            logger.warning(
                "查找结果中未出现案件 %s，不点「申请对外开票」，请人工在已打开页面操作",
                oa_case_number,
            )
            return False
        apply_link = page.locator(f'xpath={row_xpath}//a[contains(., "申请") or contains(., "开票")]')
        if await apply_link.count() == 0:
            logger.warning("案件 %s 行内未找到申请入口，请人工在已打开页面操作", oa_case_number)
            return False
        await apply_link.first.click(timeout=10_000)
        # 等开票申请页加载完成（替代固定 sleep(2)）
        await page.wait_for_load_state("domcontentloaded", timeout=15_000)
        logger.info("已跳转到开票页面: %s", page.url)
        return True

    async def prepare_invoice_page(
        self: Any,
        page: Any,
        context: Any,
        *,
        oa_case_number: str = "",
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
        inject_cookies: Any = None,
    ) -> None:
        """在外部传入的 page/context 上完成：注入登录态 → 直达/案号搜索 → 预填（不点保存）。

        供无头接管会话使用：绝不在这里弹有头窗口或阻塞等 180s 扫码；登录态失效
        直接抛 ``OASessionMissingError``，前端提示先扫码登录 OA 后重试。
        """
        project_id = str(project_id or "").strip()
        if inject_cookies is not None:
            await inject_cookies(context)

        if "login" in str(getattr(page, "url", "") or "").lower():
            raise OASessionMissingError()

        if project_id:
            await page.goto(_fapiao_form_url(project_id), wait_until="domcontentloaded", timeout=60_000)
            if "login" in str(getattr(page, "url", "") or "").lower():
                raise OASessionMissingError()
            await page.wait_for_load_state("domcontentloaded", timeout=15_000)
            await self._prefill_fapiao(page, amount, memo)
            return

        if oa_case_number:
            entered = await self._search_and_open_fapiao_form(page, oa_case_number)
            if not entered:
                raise InvoicePrepareError(
                    f"未在 OA 查找结果中定位到案件 {oa_case_number}，无法自动进入开票申请页；请核对 OA 案号或补律所ID后重试"
                )
            if "login" in str(getattr(page, "url", "") or "").lower():
                raise OASessionMissingError()
            if _should_prefill(amount, memo, project_id):
                await self._prefill_fapiao(page, amount, memo)

    async def _prefill_fapiao(self: Any, page: Page, amount: str | None, memo: str) -> None:
        """预填开票申请页：发票类型=普票，金额/备注按参数填（不点保存/不提交）。"""
        await page.evaluate(
            _FILL_FAPIAO_JS,
            {"typeVal": _INVOICE_TYPE_GENERAL, "amt": amount or "", "memo": memo or ""},
        )
        # 日志不记录 memo 内容（含案件名称），只记布尔摘要
        logger.info(
            "开票申请页已打开并预填（类型=普票，金额已填=%s，备注已填=%s）",
            bool(amount),
            bool(memo),
        )
