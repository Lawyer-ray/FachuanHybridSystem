"""金诚同达 OA 归档材料提交 — Playwright 自动化全流程。"""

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
from .archive_models import ArchiveFormData
from .constants import (
    _POPUP_IFRAME_KEYWORD,
    ARCHIVE_PAGE_URL,
    DESCRIPTION_SELECTOR,
    IFRAME_PROJECT_NO_SELECTOR,
    IFRAME_SEARCH_FN,
    MEDIUM_WAIT,
    POPUP_WAIT,
    PROJCLOSE_APP_URL_TEMPLATE,
    SAVE_BTN_ID,
)

logger = logging.getLogger("apps.oa_filing.jtn_archive")

_HEADED_PROFILE = BrowserProfile(
    name="jtn_archive",
    headless=False,
    anti_detection=True,
    timeout=60_000,
    navigation_timeout=60_000,
)


class PlaywrightArchiveMixin:  # pragma: no cover
    """Playwright 归档材料提交全流程 mixin。"""

    _account: str
    _password: str
    _auth: JtnAuthService

    async def _run_archive_submission(self: Any, form_data: ArchiveFormData) -> None:
        """归档材料提交 Playwright 全流程。"""
        # 案号先经纯 HTTP 预解析 GUID，唯一命中则登录验活直接落到带 keyid 的申请页
        project_id = await self._resolve_project_id(form_data.oa_case_number)
        target_url = PROJCLOSE_APP_URL_TEMPLATE.format(project_id=project_id) if project_id else ARCHIVE_PAGE_URL
        async with create_browser_async(_HEADED_PROFILE) as (page, context):
            # 1. 登录（验活直接访问最终目标页，已到达时免二次 goto）
            already_on_target = await self._login(page, context, target_url=target_url)

            # 2. 导航到归档页面
            if not already_on_target:
                await self._navigate(page, project_id=project_id)

            # 3. 搜索并选择案件（预解析失败/不唯一时回退弹窗搜案）
            if not project_id:
                await self._search_and_select_case(page, form_data.oa_case_number)

            # 4. 填写案件小结
            await self._fill_description(page, form_data.description)

            # 5. 上传归档文件
            await self._upload_files(page, form_data.file_paths)

            # 6. 保存
            await self._save(page)

            logger.info("归档材料提交完成")

    async def _login(self: Any, page: Page, context: Any, target_url: str | None = None) -> bool:  # pragma: no cover
        """登录 OA：优先缓存/纯 HTTP 无感续期，失败才在当前页面 SSO 扫码。

        target_url 为本次最终目标页（列表页或带 keyid 的归档申请页），验活直接访问
        它，避免先白跑一次列表页再二次 goto。返回是否已停留在目标页。
        """
        from ..session_manager import fetch_headless_cookies

        probe_url = target_url or ARCHIVE_PAGE_URL
        cached = self._auth.load_cookies()
        if not cached:
            refreshed = await fetch_headless_cookies(
                self._auth, account=self._account, password=self._password, probe_url=probe_url
            )
            if refreshed:
                cached = refreshed
                logger.info("纯 HTTP 无感刷新成功，直接注入归档会话（免扫码）")
        if cached:
            logger.info("使用缓存 cookies 登录归档页面")
            await inject_to_context(context, cached)
            await page.goto(probe_url, wait_until="domcontentloaded", timeout=60_000)
            if "login" not in page.url.lower():
                logger.info("Cookies 有效，已进入归档页面")
                return True
            logger.warning("缓存 cookies 已失效，尝试纯 HTTP 无感续期")
            refreshed = await fetch_headless_cookies(
                self._auth, account=self._account, password=self._password, probe_url=probe_url
            )
            if refreshed:
                await inject_to_context(context, refreshed)
                await page.goto(probe_url, wait_until="domcontentloaded", timeout=60_000)
                if "login" not in page.url.lower():
                    logger.info("无感续期成功，已进入归档页面")
                    return True
            logger.warning("无感续期失败，执行 SSO 扫码登录")

        # 在当前页面执行 SSO 扫码登录（复用现有浏览器窗口）
        cookies = await self._auth.perform_sso_login(page, context)
        await inject_to_context(context, cookies)
        return False

    async def _navigate(self: Any, page: Page, project_id: str | None = None) -> None:  # pragma: no cover
        """导航到结案归档页面。

        project_id（律所ID/GUID）非空时直达归档申请页（keyid 定位案件，
        跳过弹窗查案件）；否则进结案归档管理列表页（由调用方再走弹窗搜案）。
        """
        target_url = PROJCLOSE_APP_URL_TEMPLATE.format(project_id=project_id) if project_id else ARCHIVE_PAGE_URL
        logger.info("导航到归档页面: %s", target_url)
        await page.goto(target_url, wait_until="domcontentloaded", timeout=60_000)

        if "login" in page.url.lower():
            logger.warning("当前在登录页，等待 SSO 扫码...")
            await page.wait_for_url("**/ims.jtn.com/projclose/**", timeout=180_000)

        logger.info("已进入归档页面: %s", page.url)

    async def _search_and_select_case(self: Any, page: Page, case_no: str) -> None:  # pragma: no cover
        """搜索案件并选择（与盖章共用搜索弹窗模式）。"""
        logger.info("搜索案件: %s", case_no)

        # 1. 通过 JS 点击"案件编号"行的搜索图标打开弹窗
        await page.evaluate("""() => {
            const tds = document.querySelectorAll('td');
            for (const td of tds) {
                if (td.textContent.trim().startsWith('案件编号')) {
                    const row = td.closest('tr');
                    if (row) { const img = row.querySelector('img'); if (img) { img.click(); return; } }
                }
            }
        }""")

        # 2. 轮询 page.frames 找到弹窗 iframe（步长 0.15s、上限 10s）
        popup_frame = await wait_for_frame(
            page, lambda frame: _POPUP_IFRAME_KEYWORD in frame.url, timeout=10.0, interval=0.15
        )
        if popup_frame is None:
            raise RuntimeError("未找到案件搜索弹窗 iframe")

        # 3. 等待 iframe 内容加载完成，再操作 DOM
        await popup_frame.wait_for_selector("#project_no", timeout=10_000)

        # 3.5 优先：目标案件已出现在弹窗初始列表时，直接选中，跳过"查找"。
        #     个别案件一打开弹窗就已带出（且可能被系统默认选中），此时再执行
        #     查询会重置选中状态，导致后续点"选择"时提示"请选择对应的案件信息"。
        if await self._select_case_in_current_list(popup_frame, case_no):
            logger.info("目标案件已在选择弹窗列表，直接选中（跳过查询）: %s", case_no)
        else:
            # 填号并执行查询
            await popup_frame.evaluate(
                """(caseNo) => {
                    const el = document.getElementById("project_no");
                    el.removeAttribute("readonly");
                    el.value = caseNo;
                }""",
                case_no,
            )
            await popup_frame.evaluate(IFRAME_SEARCH_FN)

            # 4. 轮询等待搜索结果中出现目标案件编号，校验后选择匹配行
            found = await poll_until(
                lambda: self._select_case_in_current_list(popup_frame, case_no),
                timeout=30.0,
                interval=0.25,
            )
            if not found:
                raise RuntimeError(f"搜索结果中未找到案件: {case_no}")

        logger.info("已选择案件: %s", case_no)

        # 5. 点「选择」回填并验证弹窗真正关闭。行未勾上时 OA 弹「请选择对应的
        #    案件信息」且弹窗保持打开，静默失败会让后续表单控件被遮罩挡住。
        await confirm_case_selection(page, case_no, self._find_popup_frame, wait_after_click=POPUP_WAIT)
        logger.info("案件已回填到主页面")

    async def _select_case_in_current_list(self: Any, popup_frame: Any, case_no: str) -> bool:
        """若目标案件已出现在弹窗当前列表中，选中其 radio 并返回 True，否则返回 False。

        逻辑在 jtn.case_dialog.select_case_radio_in_frame（盖章/归档共用）：
        勾选后校验 checked，未生效则强制设置并派发 change 事件。
        """
        return await select_case_radio_in_frame(popup_frame, case_no)

    async def _find_popup_frame(self: Any, page: Page) -> Any:  # pragma: no cover
        """查找案件搜索弹窗的 iframe。"""
        for frame in page.frames:
            if _POPUP_IFRAME_KEYWORD in frame.url:
                return frame
        return None

    async def _resolve_project_id(self: Any, case_no: str) -> str | None:
        """纯 HTTP 预解析案号 → GUID（对话框 GET 搜索），仅唯一命中才采用。

        任何不明确/失败情形都回退弹窗搜案（返回 None），保证行为只增不改：
        - 查询异常（缓存会话失效且仅扫码账号等）→ 弹窗链路里有 SSO 扫码兜底；
        - 0 命中或多命中 → 弹窗按行精确匹配案号，多候选时仍能选对。
        """
        if not case_no:
            return None
        from ..case_guid import JtnCaseGuidScript

        try:
            guids = await JtnCaseGuidScript(account=self._account, password=self._password).lookup_case_guids(case_no)
        except Exception:
            logger.warning("案号查 GUID 预解析失败，回退弹窗搜案: %s", case_no, exc_info=True)
            return None
        if len(guids) == 1:
            logger.info("案号预解析出唯一 GUID，直达归档申请页（跳过弹窗）: %s", case_no)
            return guids[0]
        logger.info("案号预解析命中 %d 条（非唯一），回退弹窗搜案: %s", len(guids), case_no)
        return None

    async def _fill_description(self: Any, page: Page, description: str) -> None:  # pragma: no cover
        """填写案件小结（readonly textarea，需 JS 去除 readonly）。"""
        logger.info("填写案件小结: %s", description)
        result = await page.evaluate(
            """({ sel, value }) => {
                const ta = document.querySelector(sel);
                if (!ta) return 'textarea not found';
                ta.readOnly = false;
                ta.removeAttribute('readonly');
                ta.value = value;
                ta.dispatchEvent(new Event('input', { bubbles: true }));
                ta.dispatchEvent(new Event('change', { bubbles: true }));
                return 'ok';
            }""",
            {"sel": DESCRIPTION_SELECTOR, "value": description},
        )
        if result != "ok":
            raise RuntimeError(f"填写案件小结失败: {result}")

    async def _upload_files(self: Any, page: Page, file_paths: list[str]) -> None:  # pragma: no cover
        """上传归档文件到归档文件区域。

        归档文件区域在 #tblFiles 表格中（无 thead，tbody 首列为表头）：
        - 第 2 行（tbody/tr[2]，案件业务卷宗，F001 必传）：首个 file input
          （即 //*[@id="tblFiles"]/tbody/tr[2]/td[2]/input）
        - 第 3 行（tbody/tr[3]，请选择）：附加文件行，可选

        注意：
        - 页面顶层有一个隐藏的 file input（display:none），必须用
          #tblFiles input[type=file] 限定范围，跳过隐藏的。
        - #tblFiles 由案件选择成功后 AJAX 异步渲染，上传前必须先等待其出现，
          否则 count() 会因时序问题误判为 0。
        """
        if not file_paths:
            raise RuntimeError("没有要上传的文件")

        # 等待归档文件上传区域（#tblFiles）及其 file input 渲染完成
        try:
            await page.wait_for_selector('#tblFiles input[type="file"]', timeout=30_000)
        except PlaywrightTimeoutError:
            raise RuntimeError("等待归档文件上传区域 (#tblFiles) 超时，请确认案件是否已成功选择") from None

        # 限定在 #tblFiles 表格中，避免匹配到页面顶层的隐藏 file input
        file_inputs = page.locator('#tblFiles input[type="file"]')
        input_count = await file_inputs.count()

        # 每个上传框只能承载一个文件；OA 不自动增加行时宁可失败，也不能
        # 只上传前 2 个却照常保存并记「归档材料提交完成」
        if len(file_paths) > input_count:
            raise RuntimeError(
                f"归档文件数（{len(file_paths)}）超过页面可用上传框数（{input_count}），拒绝丢弃其余文件"
            )

        for index, file_path in enumerate(file_paths):
            target = "案件业务卷宗" if index == 0 else "请选择行"
            logger.info("上传文件: %s → %s", Path(file_path).name, target)
            await file_inputs.nth(index).set_input_files(file_path)
            await asyncio.sleep(MEDIUM_WAIT)

    async def _save(self: Any, page: Page) -> None:  # pragma: no cover
        """点击保存按钮提交归档申请，并校验 OA 校验弹窗/提示。"""
        logger.info("保存归档申请...")
        dialog_messages: list[str] = []

        async def _handle_dialog(dialog: Any) -> None:
            dialog_messages.append(str(dialog.message or ""))
            await dialog.accept()

        page.on("dialog", _handle_dialog)
        try:
            save_btn = page.locator(f"#{SAVE_BTN_ID}")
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
        logger.info("归档申请已提交")

    async def _click_delete_button(self: Any, page: Page) -> None:
        """点击删除按钮（清除默认附件行）。"""
        btn = page.locator('//*[@id="tblFiles"]/tbody/tr[3]/td[3]')
        count = await btn.count()
        if count == 0:
            logger.warning("未找到删除按钮")
            return
        await btn.first.click()
        await asyncio.sleep(MEDIUM_WAIT)
        logger.info("删除按钮已点击")

    async def prepare_archive_page(
        self: Any,
        page: Any,
        context: Any,
        *,
        oa_case_number: str = "",
        description: str = "详见卷宗",
        file_paths: list[str] | None = None,
        project_id: str | None = None,
        already_on_target: bool = False,
    ) -> None:
        """在外部传入的 page/context 上完成：直达/搜案 → 填小结 → （尝试）上传（不点保存）。

        供无头接管会话使用，也被 ``_open_page`` 复用（同一套填充口径，避免两套漂移）。
        绝不在这里弹有头窗口或阻塞等 180s 扫码：登录态失效直接抛
        ``OASessionMissingError``，前端提示先扫码登录 OA 后重试。

        ``already_on_target=True`` 表示调用方（``_open_page`` 的 ``_login``）已把页面
        导航到目标页，这里不再重复 goto。
        """
        project_id_value = str(project_id or "").strip()
        file_list = list(file_paths or [])

        if not already_on_target:
            if "login" in str(getattr(page, "url", "") or "").lower():
                raise OASessionMissingError()
            if not project_id_value and oa_case_number:
                # 纯 HTTP 预解析案号 → GUID，唯一命中即与显式传入 project_id 同路直达
                project_id_value = str(await self._resolve_project_id(oa_case_number) or "")
            target_url = (
                PROJCLOSE_APP_URL_TEMPLATE.format(project_id=project_id_value)
                if project_id_value
                else ARCHIVE_PAGE_URL
            )
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            if "login" in str(getattr(page, "url", "") or "").lower():
                raise OASessionMissingError()

        if not project_id_value and oa_case_number:
            await self._search_and_select_case(page, oa_case_number)
        elif not project_id_value and not oa_case_number:
            logger.info("未提供案件编号与律所ID，仅打开归档页面")

        await self._fill_description(page, description)
        await self._click_delete_button(page)

        if file_list:
            try:
                await self._upload_files(page, file_list)
            except (RuntimeError, OSError, TimeoutError, ValueError):
                # 接管模式下上传失败不阻塞：页面已填好，律师可在接管里手补附件后保存
                logger.warning("归档小结已填但自动上传归档材料失败（留给律师在页面内手补）", exc_info=True)

        logger.info("归档页面已就绪并填写完成")

    async def _open_page(
        self: Any,
        oa_case_number: str,
        description: str = "详见卷宗",
        file_paths: list[str] | None = None,
        project_id: str | None = None,
    ) -> BrowserSessionHandle:
        """打开归档页面，填写案件编号和小结，若提供 file_paths 则在最后一步将对应文件上传到"案件业务卷宗"，返回浏览器会话句柄（长生命周期）。

        project_id（律所ID/GUID）非空时直达带 keyid 的归档申请页（案件已定位，
        跳过弹窗查案件，后续小结/附件填充逻辑不变）；否则按 oa_case_number
        弹窗搜索选择案件（备用方案）。
        """
        session = await create_browser_async_manual("jtn")
        page = session.page
        # 浏览器关闭后的回收由 adapter.wait_open_browsers_closed 负责（调度器压住
        # 事件循环直到用户关掉浏览器）；脚本执行中途的异常路径在下方 except 里
        # 通过工厂的 close_browser_session 显式回收。

        try:
            if not project_id and oa_case_number:
                # 纯 HTTP 预解析案号 → GUID，唯一命中即与显式传入 project_id 同路直达
                project_id = await self._resolve_project_id(oa_case_number)

            target_url = PROJCLOSE_APP_URL_TEMPLATE.format(project_id=project_id) if project_id else ARCHIVE_PAGE_URL
            already_on_target = await self._login(page, session.context, target_url=target_url)
            if not already_on_target:
                await self._navigate(page, project_id=project_id)

            await self.prepare_archive_page(
                page,
                session.context,
                oa_case_number=oa_case_number,
                description=description,
                file_paths=file_paths,
                project_id=project_id,
                already_on_target=True,
            )

            logger.info("归档页面已打开并填写完成")
            return session

        except Exception:
            await close_browser_session(session)
            raise
