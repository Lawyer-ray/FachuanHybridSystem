"""金诚同达 OA 盖章申请 — Playwright 自动化全流程。"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from apps.core.services.browser import (
    BrowserProfile,
    BrowserSessionHandle,
    close_browser_session,
    create_browser_async,
    create_browser_async_manual,
)
from apps.oa_filing.services.invoice_prefill import OASessionMissingError
from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context

from ..auth.service import JtnAuthService
from ..case_dialog import (
    confirm_case_selection,
    poll_until,
    read_layui_layer_text,
    select_case_radio_in_frame,
    wait_for_frame,
    wait_for_save_feedback,
)
from .constants import (
    _POPUP_IFRAME_KEYWORD,
    DEFAULT_STAMP_COPIES,
    FILE_TYPE_SOUHAN,
    IFRAME_PROJECT_NO_SELECTOR,
    IFRAME_SEARCH_FN,
    POPUP_WAIT,
    SHORT_WAIT,
    STAMP_PAGE_URL,
    STAMP_TYPE_INDEX_DIANZI,
    STAMP_TYPE_INDEX_GONGZHANG,
    XPATH_FILE_TYPE,
    XPATH_SAVE_BTN,
    XPATH_SEARCH_CASE_BTN,
    XPATH_STAMP_COPIES,
)
from .stamp_models import StampFormData

logger = logging.getLogger("apps.oa_filing.jtn_stamp")

# 上传弹窗失败文案（出现即视为上传失败，不再按固定秒数盲等）
_UPLOAD_FAILURE_TOKENS = ("上传失败", "上传错误", "格式不正确", "超过限制")


async def _wait_upload_result(upload_frame: Any, filename: str, *, timeout: float = 30.0) -> str:
    """轮询上传 iframe 直到出现失败文案或文件名（步长 0.25s，上限 30s）。

    传完即过；超时返回当前文本，由调用方按失败文案/文件名缺失给出明确报错。
    """

    async def _settled() -> str | None:
        text = str(await upload_frame.evaluate("() => document.body ? document.body.innerText : ''") or "")
        if any(token in text for token in _UPLOAD_FAILURE_TOKENS) or filename in text:
            return text
        return None

    settled: str | None = await poll_until(_settled, timeout=timeout, interval=0.25)
    if settled is not None:
        return settled
    return str(await upload_frame.evaluate("() => document.body ? document.body.innerText : ''") or "")


# 有头浏览器 Profile（盖章需要用户扫码）
_HEADED_PROFILE = BrowserProfile(
    name="jtn_stamp",
    headless=False,
    anti_detection=True,
    timeout=60_000,
    navigation_timeout=60_000,
)


class PlaywrightStampMixin:  # pragma: no cover
    """Playwright 盖章申请全流程 mixin。"""

    _account: str
    _password: str
    _auth: JtnAuthService

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------

    async def _run_stamp_application(self: Any, form_data: StampFormData) -> None:
        """盖章申请 Playwright 全流程。"""
        async with create_browser_async(_HEADED_PROFILE) as (page, context):
            # 1. 登录（验活已落到盖章页时跳过二次 goto）
            already_on_target = await self._login_to_stamp(page, context)

            # 2. 导航到盖章页面
            if not already_on_target:
                await self._navigate_to_stamp_page(page)

            # 3. 搜索并选择案件
            await self._search_and_select_case(page, form_data.oa_case_number)

            # 4. 填写盖章表单
            await self._fill_stamp_form(page, form_data)

            # 5. 上传文件
            await self._upload_file(page, form_data.file_path)

            # 6. 保存
            await self._save_form(page)

            logger.info("盖章申请完成")

    # ------------------------------------------------------------------
    # 登录
    # ------------------------------------------------------------------

    async def _login_to_stamp(self: Any, page: Page, context: Any) -> bool:  # pragma: no cover
        """登录 OA：优先缓存/纯 HTTP 无感续期，失败才在当前页面 SSO 扫码。

        返回是否已停留在盖章目标页（True 时调用方跳过 _navigate_to_stamp_page 的二次 goto）。
        """
        from ..session_manager import fetch_headless_cookies

        cached = self._auth.load_cookies()
        if not cached:
            # 缓存不存在：先试纯 HTTP 无感刷新（飞连一键登录 + 账密），成功则直接注入免扫码
            refreshed = await fetch_headless_cookies(
                self._auth, account=self._account, password=self._password, probe_url=STAMP_PAGE_URL
            )
            if refreshed:
                cached = refreshed
                logger.info("纯 HTTP 无感刷新成功，直接注入盖章会话（免扫码）")
        if cached:
            logger.info("使用缓存 cookies 登录盖章页面")
            await inject_to_context(context, cached)
            # 验证 cookies 有效性（goto 已跟随重定向，落点 URL 即最终状态）
            await page.goto(STAMP_PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
            if "login" not in page.url.lower():
                logger.info("Cookies 有效，已进入盖章页面")
                return True
            logger.warning("缓存 cookies 已失效，尝试纯 HTTP 无感续期")
            refreshed = await fetch_headless_cookies(
                self._auth, account=self._account, password=self._password, probe_url=STAMP_PAGE_URL
            )
            if refreshed:
                await inject_to_context(context, refreshed)
                await page.goto(STAMP_PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
                if "login" not in page.url.lower():
                    logger.info("无感续期成功，已进入盖章页面")
                    return True
            logger.warning("无感续期失败，执行 SSO 扫码登录")

        # 在当前页面执行 SSO 扫码登录（复用现有浏览器窗口）
        cookies = await self._auth.perform_sso_login(page, context)
        await inject_to_context(context, cookies)
        return False

    # ------------------------------------------------------------------
    # 导航
    # ------------------------------------------------------------------

    async def _navigate_to_stamp_page(self: Any, page: Page) -> None:  # pragma: no cover
        """导航到盖章文书管理页面。"""
        logger.info("导航到盖章页面: %s", STAMP_PAGE_URL)
        await page.goto(STAMP_PAGE_URL, wait_until="domcontentloaded", timeout=60_000)

        if "login" in page.url.lower():
            logger.warning("当前在登录页，等待 SSO 扫码...")
            await page.wait_for_url("**/ims.jtn.com/projdoc/**", timeout=180_000)

        # 等盖章页主控件渲染完成（替代固定 sleep）
        await page.wait_for_selector(f"xpath={XPATH_SEARCH_CASE_BTN}", timeout=15_000)
        logger.info("已进入盖章页面: %s", page.url)

    # ------------------------------------------------------------------
    # 搜索并选择案件
    # ------------------------------------------------------------------

    async def _search_and_select_case(self: Any, page: Page, case_no: str) -> None:  # pragma: no cover
        """搜索案件并选择。"""
        logger.info("搜索案件: %s", case_no)

        # 1. 点击搜索按钮打开弹窗
        search_btn = page.locator(XPATH_SEARCH_CASE_BTN)
        await search_btn.first.click()

        # 2. 轮询 page.frames 找到弹窗 iframe（步长 0.15s、上限 10s）
        popup_frame = await wait_for_frame(
            page, lambda frame: _POPUP_IFRAME_KEYWORD in frame.url, timeout=10.0, interval=0.15
        )
        if popup_frame is None:
            raise RuntimeError("未找到案件搜索弹窗 iframe")

        # 3. 等待 iframe 内容加载完成，再操作 DOM
        await popup_frame.wait_for_selector("#project_no", timeout=10_000)
        await popup_frame.evaluate(
            """(caseNo) => {
                const el = document.getElementById("project_no");
                el.removeAttribute("readonly");
                el.value = caseNo;
            }""",
            case_no,
        )

        await popup_frame.evaluate(IFRAME_SEARCH_FN)

        # 4. 轮询等待搜索结果中出现目标案件编号并勾选（勾选校验与强制置位见
        #    case_dialog.select_case_radio_in_frame——查询异步重渲染会清选中态）
        found = await poll_until(
            lambda: select_case_radio_in_frame(popup_frame, case_no),
            timeout=30.0,
            interval=0.25,
        )
        if not found:
            raise RuntimeError(f"搜索结果中未找到案件: {case_no}")

        logger.info("已选择案件: %s", case_no)

        # 5. 点「选择」回填并验证弹窗真正关闭。行未勾上时 OA 弹「请选择对应的
        #    案件信息」且弹窗保持打开，静默失败会让后续 file_type 被遮罩挡住
        #    （2026-10-04 所函盖章实测踩坑）。
        await confirm_case_selection(page, case_no, self._find_popup_frame, wait_after_click=POPUP_WAIT)
        logger.info("案件已回填到主页面")

    async def _find_popup_frame(self: Any, page: Page) -> Any:  # pragma: no cover
        """查找案件搜索弹窗的 iframe。"""
        for frame in page.frames:
            if _POPUP_IFRAME_KEYWORD in frame.url:
                return frame
        return None

    # ------------------------------------------------------------------
    # 填写盖章表单
    # ------------------------------------------------------------------

    async def _fill_stamp_form(self: Any, page: Page, form_data: StampFormData) -> None:  # pragma: no cover
        """填写盖章表单：文档类型、盖章类型、份数（唯一填写口径，_open_page 也复用）。"""
        # 选择文档类型：所函走稳定 value，其余按中文标签选
        file_type = page.locator(XPATH_FILE_TYPE)
        if form_data.file_type == "所函":
            await file_type.first.select_option(value=FILE_TYPE_SOUHAN)
        else:
            await file_type.first.select_option(label=form_data.file_type)
        logger.info("文档类型: %s", form_data.file_type)

        # 勾选盖章类型：未知类型不能静默忽略（否则日志声称已勾选但实际未勾）
        stamp_type_map = {
            "公章": STAMP_TYPE_INDEX_GONGZHANG,
            "电子公章": STAMP_TYPE_INDEX_DIANZI,
        }
        unknown_types = [t for t in form_data.stamp_types if t not in stamp_type_map]
        if unknown_types:
            raise ValueError(f"不支持的盖章类型: {unknown_types}")
        stamp_type_indices = [stamp_type_map[t] for t in form_data.stamp_types]

        for idx in stamp_type_indices:
            label = page.locator(f'//*[@id="table_file_1"]/tbody/tr/td[2]/ul/li[{idx}]/label')
            await label.first.click()

        logger.info("盖章类型: %s", ", ".join(form_data.stamp_types))

        # 填写盖章份数
        copies_input = page.locator(XPATH_STAMP_COPIES)
        await copies_input.first.fill(str(form_data.stamp_copies))
        logger.info("盖章份数: %d", form_data.stamp_copies)

    # ------------------------------------------------------------------
    # 上传文件
    # ------------------------------------------------------------------

    async def _upload_file(self: Any, page: Page, file_path: str) -> None:  # pragma: no cover
        """上传文件到盖章表单。"""
        logger.info("上传文件: %s", Path(file_path).name)

        # 1. 点击"上传文件"按钮
        upload_btn = page.locator('//*[@id="table_file_1"]/tbody/tr/td[5]/button')
        await upload_btn.first.click()

        # 2. 轮询 page.frames 找到上传 iframe（URL 含 legalup/uploadfile，回退 layui 层）
        upload_frame = await wait_for_frame(
            page,
            lambda frame: "legalup" in frame.url.lower() or "uploadfile" in frame.url.lower(),
            timeout=10.0,
            interval=0.15,
        )
        if upload_frame is None:
            upload_frame = await wait_for_frame(
                page, lambda frame: "layui-layer-iframe" in (frame.name or ""), timeout=2.0, interval=0.15
            )

        if upload_frame is None:
            raise RuntimeError("未找到文件上传弹窗 iframe")

        logger.info("上传 iframe: %s", upload_frame.url[:100])

        # 3. 设置文件（frame 挂载时文档可能还没解析完，先等控件出现，
        #    否则 set_input_files 会因控件尚未入 DOM 而超时）
        try:
            await upload_frame.wait_for_selector('input[type="file"]', state="attached", timeout=15_000)
        except PlaywrightTimeoutError:
            raise RuntimeError("文件上传弹窗内未找到文件选择控件") from None

        file_input = upload_frame.locator('input[type="file"]')
        await file_input.first.set_input_files(file_path)
        # 给 webuploader 文件入队留短抖动容错（之后点击上传按钮）
        await asyncio.sleep(SHORT_WAIT)
        logger.info("文件已选择")

        # 4. 点击"开始上传"
        #    按钮是 <div class="uploadBtn disabled">，set_input_files 后 webuploader
        #    应移除 disabled class，但有时有延迟。先等一下，再 JS 兜底。
        upload_btn = upload_frame.locator(".uploadBtn")
        if await upload_btn.count() > 0:
            await upload_frame.evaluate(
                "() => {"
                "  const btn = document.querySelector('.uploadBtn');"
                "  if (btn) {"
                "    btn.classList.remove('disabled', 'state-pedding');"
                "    btn.click();"
                "  }"
                "}"
            )
            logger.info("文件上传中...")
        else:
            # 极端回退：在 layui 层找
            await page.evaluate(
                "() => {"
                "  const layers = document.querySelectorAll('.layui-layer');"
                "  for (const layer of layers) {"
                "    for (const a of layer.querySelectorAll('a, button, span, div')) {"
                "      if (a.innerText && a.innerText.trim() === '开始上传') { a.click(); return; }"
                "    }"
                "  }"
                "}"
            )
            logger.info("文件上传中...（通过 layui 层）")

        # 4.1 轮询上传结果（步长 0.25s、上限 30s）：出现失败文案或文件名即返回
        upload_text = await _wait_upload_result(upload_frame, Path(file_path).name)
        if any(token in upload_text for token in _UPLOAD_FAILURE_TOKENS):
            raise RuntimeError(f"文件上传失败: {upload_text.strip()[:200]}")
        if Path(file_path).name not in upload_text:
            raise RuntimeError(f"文件未出现在上传列表中，疑似未上传成功: {Path(file_path).name}")

        # 5. 点击"确定"关闭上传弹窗（弹窗是 iframe：先在 frame 内找，再回退主页面逻辑）
        clicked = await upload_frame.evaluate(
            "() => {"
            "  for (const a of document.querySelectorAll('a, button, span, div')) {"
            "    if (a.innerText && a.innerText.trim() === '确定') { a.click(); return true; }"
            "  }"
            "  return false;"
            "}"
        )
        if not clicked:
            clicked = await page.evaluate(
                "() => {"
                "  const layers = document.querySelectorAll('.layui-layer');"
                "  for (const layer of layers) {"
                "    for (const a of layer.querySelectorAll('a, button, span')) {"
                "      if (a.innerText && a.innerText.trim() === '确定') { a.click(); return true; }"
                "    }"
                "  }"
                "  return false;"
                "}"
            )
        if not clicked:
            raise RuntimeError("未找到上传弹窗「确定」按钮，上传未确认")
        logger.info("文件上传完成")

    # ------------------------------------------------------------------
    # 保存
    # ------------------------------------------------------------------

    async def _save_form(self: Any, page: Page) -> None:  # pragma: no cover
        """点击保存按钮提交盖章申请，并校验 OA 校验弹窗/提示。"""
        logger.info("保存盖章申请...")
        dialog_messages: list[str] = []

        async def _handle_dialog(dialog: Any) -> None:
            dialog_messages.append(str(dialog.message or ""))
            await dialog.accept()

        page.on("dialog", _handle_dialog)
        try:
            save_btn = page.locator(XPATH_SAVE_BTN)
            initial_url = page.url
            await save_btn.first.click()
            await wait_for_save_feedback(page, dialog_messages, initial_url)
            layer_text = await read_layui_layer_text(page)
        finally:
            page.remove_listener("dialog", _handle_dialog)

        failure_tokens = ("失败", "错误", "请选择", "不能为空", "必须")
        messages = [*dialog_messages, str(layer_text or "")]
        if any(token in message for message in messages for token in failure_tokens):
            raise RuntimeError(f"OA 保存校验未通过: {' | '.join(m for m in messages if m)}"[:300])
        logger.info("盖章申请已提交")

    # ------------------------------------------------------------------
    # 打开页面并填写（不上传、不保存）
    # ------------------------------------------------------------------

    async def prepare_stamp_page(
        self: Any,
        page: Any,
        context: Any,
        *,
        oa_case_number: str = "",
        already_on_target: bool = False,
    ) -> None:
        """在外部传入的 page/context 上完成：进用印页 → 搜案 → 填表（不点保存、不上传）。

        供无头接管会话使用，也被 ``_open_page`` 复用（同一套填写口径，避免两套漂移）。
        登录态失效直接抛 ``OASessionMissingError``（无头会话绝不阻塞等 180s 扫码）。
        表单口径与 :meth:`_fill_stamp_form` 完全一致：文档类型=所函、公章+电子公章、
        份数 DEFAULT_STAMP_COPIES；保存按钮留给律师在接管里核对后自己点。
        """
        if not already_on_target:
            if "login" in str(getattr(page, "url", "") or "").lower():
                raise OASessionMissingError()
            await page.goto(STAMP_PAGE_URL, wait_until="domcontentloaded", timeout=30_000)
            if "login" in str(getattr(page, "url", "") or "").lower():
                raise OASessionMissingError()
            await page.wait_for_selector(f"xpath={XPATH_SEARCH_CASE_BTN}", timeout=15_000)

        if oa_case_number:
            await self._search_and_select_case(page, oa_case_number)
            await self._fill_stamp_form(
                page,
                StampFormData(
                    oa_case_number=oa_case_number,
                    file_path="",
                    file_type="所函",
                    stamp_types=["公章", "电子公章"],
                    stamp_copies=DEFAULT_STAMP_COPIES,
                ),
            )

        logger.info("盖章表单已填写完成")

    async def _open_page(self: Any, oa_case_number: str) -> BrowserSessionHandle:
        """打开盖章页面，登录→搜索案件→填表，返回浏览器会话句柄（长生命周期）。"""
        session = await create_browser_async_manual("jtn")
        page = session.page
        # 浏览器关闭后的回收由 adapter.wait_open_browsers_closed 负责（调度器压住
        # 事件循环直到用户关掉浏览器）；脚本执行中途的异常路径在下方 except 里
        # 通过工厂的 close_browser_session 显式回收。

        try:
            already_on_target = await self._login_to_stamp(page, session.context)
            if not already_on_target:
                await self._navigate_to_stamp_page(page)

            await self.prepare_stamp_page(
                page,
                session.context,
                oa_case_number=oa_case_number,
                already_on_target=True,
            )

            logger.info("盖章页面已打开并填写完成")
            return session

        except Exception:
            await close_browser_session(session)
            raise
