"""金诚同达 OA 立案脚本 —— Playwright 立案全流程。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from playwright.async_api import Frame, Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from apps.core.services.browser import BrowserProfile, create_browser_async
from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context

from ..case_dialog import poll_until, wait_for_frame, wait_for_save_feedback
from .constants import (
    _FILING_URL,
    _MEDIUM_WAIT,
    _SHORT_WAIT,
    _XPATH_ADD_CLIENT_BTN,
    _XPATH_NAME_INPUT,
    _XPATH_PERSONAL_TAB,
    _XPATH_SEARCH_BTN,
)
from .filing_models import CaseInfo, ClientInfo, ConflictPartyInfo, ContractInfo
from .submit_result import is_submit_success_text

logger = logging.getLogger("apps.oa_filing.jtn")

_HEADED_PROFILE = BrowserProfile(
    name="jtn_filing",
    headless=False,
    anti_detection=True,
    timeout=60_000,
    navigation_timeout=60_000,
)


class PlaywrightFilingMixin:  # pragma: no cover
    """Playwright 立案全流程 mixin。"""

    _account: str
    _password: str
    _page: Page | None
    _context: Any  # BrowserContext | None

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------

    async def _run_via_playwright(  # pragma: no cover
        self: Any,
        *,
        clients: list[ClientInfo],
        case_info: CaseInfo | None,
        conflict_parties: list[ConflictPartyInfo] | None,
        contract_info: ContractInfo | None,
    ) -> None:
        """Playwright 全量兜底流程。"""
        async with create_browser_async(_HEADED_PROFILE) as (page, context):
            self._page = page
            self._context = context

            await self._login()
            await self._navigate_to_filing()

            # ── Tab 0: 客户信息 ──
            for client in clients:
                await self._add_client(client)

            # ── Tab 1: 案件信息 ──
            if case_info is not None:
                await self._click_next_tab()
                await self._fill_case_info(case_info)

            # ── Tab 2: 利益冲突信息 ──
            if conflict_parties is not None:
                await self._click_next_tab()
                await self._fill_conflict_info(conflict_parties)

            # ── Tab 3: 承办律师信息（跳过） ──
            await self._click_next_tab()

            # ── Tab 4: 委托合同信息 ──
            if contract_info is not None:
                await self._click_next_tab()
                await self._fill_contract_info(contract_info)

            # ── 存草稿 ──
            await self._save_draft()
            logger.info("Playwright 立案流程完成")

    # ------------------------------------------------------------------
    # 登录 / 导航
    # ------------------------------------------------------------------

    async def _login(self: Any) -> None:  # pragma: no cover
        """登录：优先使用缓存 cookies，过期则走 SSO 扫码流程。"""
        assert self._context is not None

        # 优先尝试缓存 cookies
        cached = self._auth.load_cookies()
        if cached is not None:
            await inject_to_context(self._context, cached)
            # 验证 cookies 是否有效
            await self._page.goto(_FILING_URL, wait_until="domcontentloaded", timeout=60_000)
            if "login" not in self._page.url.lower():
                logger.info("Playwright 登录成功（使用缓存 cookies）")
                return
            logger.info("缓存 cookies 已失效，重新登录")

        # 走 SSO 扫码 + 凭证登录（复用当前浏览器窗口）
        logger.info("SSO 登录（需要扫码）")
        await self._auth.perform_sso_login(self._page, self._context)
        # 将新 cookies 注入 Playwright context
        new_cookies = self._auth.load_cookies()
        if new_cookies is None:
            raise RuntimeError("SSO 登录后未获取到 cookies")
        await inject_to_context(self._context, new_cookies)
        logger.info("Playwright 登录成功（SSO 扫码完成）")

    async def _navigate_to_filing(self: Any) -> None:  # pragma: no cover
        """导航到立案页面（如果尚未在立案页）。"""
        page = self._page
        assert page is not None

        current = page.url
        if "ProjectAppRegNew" in current:
            logger.info("已在立案页面，跳过导航")
            return

        logger.info("导航到立案页: %s", _FILING_URL)
        await page.goto(_FILING_URL, wait_until="domcontentloaded")
        # 等主页面框架渲染完成（替代固定 sleep(_MEDIUM_WAIT)）
        await page.wait_for_selector("#wrap a", timeout=30_000)
        logger.info("已进入立案页面")

    # ------------------------------------------------------------------
    # 客户操作
    # ------------------------------------------------------------------

    async def _add_client(self: Any, client: ClientInfo) -> None:  # pragma: no cover
        """添加一个委托方。"""
        page = self._page
        assert page is not None

        logger.info("添加委托方: client_type=%s", client.client_type)

        add_btn = page.locator(f"xpath={_XPATH_ADD_CLIENT_BTN}")
        if await add_btn.count() == 0:
            # 绝对路径对 DOM 层级变化敏感，回退到按文案定位。
            # 注意：不能用 '#wrap >> a:has-text(...)' 这类 >> 链式选择器——humanize
            # 层在隔离世界里只用原生 DOM API 解析选择器，遇 >> 会直接抛错。
            alt = page.locator('#wrap a:has-text("委托")')
            if await alt.count() == 0:
                raise RuntimeError("无法定位「添加委托方」按钮")
            logger.warning("绝对路径未命中，回退到文案定位「添加委托方」按钮")
            add_btn = alt.first

        # 点击触发弹窗可能偶发失效（事件未及时绑定），弹窗 iframe 未出现则重试点击
        iframe_xpath: str | None = None
        for attempt in range(2):
            await add_btn.click()
            iframe_xpath = await self._find_latest_client_iframe(page)
            if iframe_xpath is not None:
                break
            logger.warning("第 %d 次点击后客户弹窗未出现，重试点击", attempt + 1)
        if iframe_xpath is None:
            raise RuntimeError("多次点击「添加委托方」后仍未出现客户搜索弹窗，请检查 OA 页面状态")
        iframe: Frame = await self._resolve_client_frame(page, iframe_xpath)

        is_natural: bool = client.client_type == "natural"

        if is_natural:
            await iframe.locator(f"xpath={_XPATH_PERSONAL_TAB}").click()

        await iframe.locator(f"xpath={_XPATH_NAME_INPUT}").fill(client.name)

        await iframe.locator(f"xpath={_XPATH_SEARCH_BTN}").click()
        # 轮询等搜索结果表格渲染（上限 3s，与原 _AJAX_WAIT=2.5s 同量级；出现即停）
        await poll_until(
            lambda: iframe.locator('xpath=//*[@id="form1"]/div[5]/div[2]/div[2]/table/tbody/tr/td[4]/div').count(),
            timeout=3.0,
            interval=0.25,
        )

        # S21-b-34（2026-11-23 二轮审计）：必须把 client 传下去，由 _try_select_client
        # 按名称精确匹配结果行，而不是无差则取第一条
        found = await self._try_select_client(page, iframe, client)

        if not found:
            logger.info("未找到客户，进入创建流程")
            await self._create_new_client(iframe, client)

    # ------------------------------------------------------------------
    # 案件信息
    # ------------------------------------------------------------------

    async def _set_select_chosen(self: Any, page: Page, element_id: str, value: str) -> bool:  # pragma: no cover
        """设置主页面上 Chosen.js 下拉框的值并刷新 UI，返回是否成功选中目标值。

        OA 立案页的 category/stage/which_side/kindtype* 均带 chosenselect 类，
        由 Chosen.js 接管渲染。仅发 change 事件不会重绘选中项（UI 仍显示
        “请选择”），服务端取到的也可能因 Chosen 缓存而为空，故必须
        trigger 'chosen:updated'。
        """
        matched = bool(
            await page.evaluate(
                """(payload) => {
                const el = document.getElementById(payload.id);
                if (!el) return false;
                el.value = payload.val;
                if (window.jQuery && window.jQuery.fn && window.jQuery.fn.chosen) {
                    window.jQuery(el).trigger('chosen:updated');
                }
                el.dispatchEvent(new Event('change', {bubbles: true}));
                return el.value === payload.val;
            }""",
                {"id": element_id, "val": value},
            )
        )
        if value and not matched:
            logger.warning("下拉框 %s 设置值 %s 未生效（选项可能未加载或值不在列表中）", element_id, value)
        return matched

    async def _fill_case_contact(self: Any, info: CaseInfo) -> None:  # pragma: no cover
        """填写客户本案联系人（必填，缺失填 "/"）。

        联系人 input（pro_pl_name_<gid>）由 layui 模板异步渲染，切到案件信息
        标签后才有；渲染未完成时先等表格出现再赋值，避免静默漏填。
        """
        page = self._page
        assert page is not None
        try:
            await page.wait_for_selector('#divLinker input[name*="pro_pl_name"]', state="attached", timeout=10_000)
        except Exception:
            logger.warning("客户本案联系人区块未渲染，尝试手动触发渲染")
            await page.evaluate(
                """() => {
                if (window.pageLoad && window.pageLoad.loadLinker) {
                    window.pageLoad.loadLinker();
                }
            }"""
            )
            await poll_until(
                lambda: page.locator('#divLinker input[name*="pro_pl_name"]').count(),
                timeout=3.0,
                interval=0.25,
            )

        result = await page.evaluate(
            """(vals) => {
            const names = document.querySelectorAll('#divLinker input[name*="pro_pl_name"]');
            const phones = document.querySelectorAll('#divLinker input[name*="pro_pl_phone"]');
            names.forEach((el) => { el.value = vals.name; });
            phones.forEach((el) => { el.value = vals.phone; });
            return {
                names: names.length,
                phones: phones.length,
                nameValue: names[0] ? names[0].value : null,
                phoneValue: phones[0] ? phones[0].value : null,
            };
        }""",
            {"name": info.contact_name or "/", "phone": info.contact_phone or "/"},
        )
        logger.info(
            "客户本案联系人填写结果: names=%s phones=%s name_filled=%s phone_filled=%s",
            result.get("names") if isinstance(result, dict) else None,
            result.get("phones") if isinstance(result, dict) else None,
            bool(result.get("nameValue")) if isinstance(result, dict) else False,
            bool(result.get("phoneValue")) if isinstance(result, dict) else False,
        )

    async def _fill_case_info(self: Any, info: CaseInfo) -> None:  # pragma: no cover
        """填写案件信息标签。

        级联顺序: manager → category → stage → which_side
                  category → kindtype → kindtypeSed → kindtypeThr
        """
        page = self._page
        assert page is not None
        _p = "ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_project_"

        logger.info("填写案件信息: len=%d", len(info.case_name or ""))

        # 案件负责人（触发 category 加载；若已是目标负责人则跳过重复触发，直接等 category 就绪）
        # 优先按 empid 匹配，匹配不到按名字匹配
        if info.manager_id:
            changed = bool(
                await page.evaluate(
                    """(payload) => {
                        const sel = document.getElementById(payload.id);
                        if (!sel || sel.value === payload.val) return false;
                        return true;
                    }""",
                    {"id": f"{_p}manager_id", "val": info.manager_id},
                )
            )
            if changed:
                await self._settle_project_ajax(
                    page,
                    lambda: self._set_select_chosen(page, f"{_p}manager_id", info.manager_id),
                    url_keyword="ProCategoryGetList",
                )
        elif info.manager_name:
            target_manager_id: str = str(
                await page.evaluate(
                    """(payload) => {
                        const sel = document.getElementById(payload.id);
                        if (!sel) return '';
                        for (let i = 0; i < sel.options.length; i++) {
                            if (sel.options[i].text.trim() === payload.name) {
                                return sel.value === sel.options[i].value ? '' : sel.options[i].value;
                            }
                        }
                        return '';
                    }""",
                    {"id": f"{_p}manager_id", "name": info.manager_name},
                )
                or ""
            )
            if target_manager_id:
                await self._settle_project_ajax(
                    page,
                    lambda: self._set_select_chosen(page, f"{_p}manager_id", target_manager_id),
                    url_keyword="ProCategoryGetList",
                )

        # 等待案件类型下拉框填充完成，再选中案件类型
        # changeProjCateGory 同时发 ProCategoryGetList + StageGetList + WhichSideGetList("-99") 三个请求：
        # 先等 WhichSideGetList 回包（防止其迟到冲掉后续 stage 触发的 which_side 列表），
        # 再轮询等待 stage_id / kindtype_id 的目标 <option> 真实落入 DOM。
        await self._wait_select_option(page, f"{_p}category_id", info.category)
        if info.category in ("03", "04", "05", "06", "07"):
            await self._settle_project_ajax(
                page,
                lambda: self._set_select_chosen(page, f"{_p}category_id", info.category),
                url_keyword="WhichSideGetList",
            )
        else:
            await self._settle_project_ajax(
                page,
                lambda: self._set_select_chosen(page, f"{_p}category_id", info.category),
                url_keyword="ProCategoryGetList",
            )

        # 案件阶段（触发 WhichSideGetList(stage) 加载）— 非诉/仲裁无阶段
        if info.stage:
            await self._wait_select_option(page, f"{_p}stage_id", info.stage)
            await self._settle_project_ajax(
                page,
                lambda: self._set_select_chosen(page, f"{_p}stage_id", info.stage),
                url_keyword="WhichSideGetList",
            )

        # 代理何方 — 诉讼/仲裁/刑事均有此字段；等目标 <option> 落入 DOM 再选中
        if info.which_side and (info.stage or info.category in ("06", "07")):
            await self._wait_select_option(page, f"{_p}which_side", info.which_side)
            await self._set_select_chosen(page, f"{_p}which_side", info.which_side)

        # 刑事案件专属字段（#xsTypeId）：必须在 category_id 切换完成后填写（changeProjCateGory 会清空其 input）
        if info.criminal_party_name:
            await self._set_field(page, f"{_p}fzxyr", info.criminal_party_name)
        if info.criminal_client_relation:
            await self._set_field(page, f"{_p}wtr_relation", info.criminal_client_relation)

        # 业务类型三级级联（每级先等对应 <option> 渲染入 DOM 再选中，避免异步覆盖）
        if info.kindtype:
            await self._wait_select_option(page, f"{_p}kindtype_id", info.kindtype)
            await self._settle_project_ajax(
                page,
                lambda: self._set_select_chosen(page, f"{_p}kindtype_id", info.kindtype),
                url_keyword="ProCategoryGetList",
            )
        if info.kindtype_sed:
            await self._wait_select_option(page, f"{_p}kindtypeSed_id", info.kindtype_sed)
            await self._settle_project_ajax(
                page,
                lambda: self._set_select_chosen(page, f"{_p}kindtypeSed_id", info.kindtype_sed),
                url_keyword="ProCategoryGetList",
            )
        if info.kindtype_thr:
            await self._wait_select_option(page, f"{_p}kindtypeThr_id", info.kindtype_thr)
            await self._set_select_chosen(page, f"{_p}kindtypeThr_id", info.kindtype_thr)

        # 简单下拉框
        await self._set_select(page, f"{_p}resource_id", info.resource)
        await self._set_select(page, f"{_p}language_id", info.language)
        await self._set_select(page, f"{_p}is_foreign", info.is_foreign)
        await self._set_select(page, f"{_p}is_help", info.is_help)
        await self._set_select(page, f"{_p}is_publicgood", info.is_publicgood)
        await self._set_select(page, f"{_p}is_factory", info.is_factory)
        await self._set_select(page, f"{_p}is_secret", info.is_secret)
        # 是否加急 → `CaseInfo.is_emergency`（1=是 0=否），理由 → `CaseInfo.urgentmemo`。
        # 2026-11-23 审计 P08-02 删过一次（当时它们硬编码在本文件里、CaseInfo 无对应字段）；
        # 2026-11-30 产品确认恢复「默认加急」，但改成**显式字段**：值来自 adapter 读的
        # SystemConfig（OA_FILING_DEFAULT_IS_EMERGENCY / OA_FILING_DEFAULT_URGENT_MEMO），
        # 不加急时理由强制留空。
        is_emergency = info.is_emergency or "0"
        await self._set_select(page, f"{_p}is_emergency", is_emergency)
        await self._set_field(page, f"{_p}urgentmemo", info.urgentmemo if is_emergency == "1" else "")
        # 特殊案件：is_teshu 选「是」时 OA 前端 ChangeTeshu 才显示 trTeshuReason（原因 textarea），
        # 所以必须先设 is_teshu（_set_select 会 dispatch change 触发 ChangeTeshu）再填 special_reason；
        # 非特殊案件原因强制留空。
        is_special = info.is_special or "0"
        await self._set_select(page, f"{_p}is_teshu", is_special)
        await self._set_field(page, f"{_p}special_reason", info.special_reason if is_special == "1" else "")
        await self._set_select(page, f"{_p}isunion", info.isunion)
        await self._set_select(page, f"{_p}isforeigncoop", info.isforeigncoop)

        # 文本字段
        await self._set_field(page, f"{_p}name", info.case_name)
        await self._set_field(page, f"{_p}desc", info.case_desc)

        # 收案日期（必填，空则取当天；字段 id 为 project_date，project_start_date 是合同页顾问开始日期）
        start_date: str = info.start_date
        if not start_date:
            from django.utils import timezone as _timezone

            start_date = _timezone.localdate().isoformat()
        await self._set_field(page, f"{_p}date", start_date)

        # 客户联系人（name 带动态 GUID，按 name 前缀匹配；必填缺失填 "/"）
        await self._fill_case_contact(info)

        logger.info("案件信息填写完成")

    # ------------------------------------------------------------------
    # 利益冲突信息
    # ------------------------------------------------------------------

    async def _fill_conflict_info(self: Any, parties: list[ConflictPartyInfo]) -> None:  # pragma: no cover
        """填写利益冲突信息标签。

        页面默认有一条空记录，字段名带动态 GUID 后缀。
        通过 name 属性前缀匹配来定位字段。
        """
        page = self._page
        assert page is not None

        if not parties:
            return

        logger.info("填写利冲信息: %d 条", len(parties))

        for idx, party in enumerate(parties):
            if idx > 0:
                # 点击"添加"按钮新增一条，轮询等新行渲染（出现即继续）
                await page.click('a.legal_btn[data-type="addConfict"]')

                async def _conflict_row_added() -> bool:
                    row_count: int = await page.locator('#divConfict table[id^="table_confilct_"]').count()
                    return row_count > idx

                await poll_until(_conflict_row_added, timeout=5.0, interval=0.25)

            # 获取第 idx 个利冲条目的 GUID
            guid: str = (
                await page.evaluate(
                    f"""() => {{
                var tables = document.querySelectorAll(
                    '#divConfict table[id^="table_confilct_"]'
                );
                var t = tables[{idx}];
                if (!t) return '';
                return t.id.replace('table_confilct_', '');
            }}"""
                )
                or ""
            )

            if not guid:
                logger.info("未找到第 %d 条利冲条目", idx + 1)
                continue

            # 下拉框
            await self._set_field_by_name(page, f"pro_pci_type_{guid}", party.category)
            await self._set_field_by_name(page, f"pro_pci_relation_{guid}", party.legal_position)
            await self._set_field_by_name(page, f"pro_pci_customertype_{guid}", party.customer_type)
            await self._set_field_by_name(page, f"pro_pci_payment_{guid}", party.is_payer)

            # 文本
            await self._set_field_by_name(page, f"pro_pci_name_{guid}", party.name)
            if party.id_number:
                await self._set_field_by_name(page, f"pro_pci_no_{guid}", party.id_number)
            if party.contact_name:
                await self._set_field_by_name(page, f"pro_pci_linker_{guid}", party.contact_name)
            if party.contact_phone:
                await self._set_field_by_name(page, f"pro_pci_phone_{guid}", party.contact_phone)

        logger.info("利冲信息填写完成")

    # ------------------------------------------------------------------
    # 委托合同信息
    # ------------------------------------------------------------------

    async def _fill_contract_info(self: Any, info: ContractInfo) -> None:  # pragma: no cover
        """填写委托合同信息标签。"""
        page = self._page
        assert page is not None
        _p = "ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_project_"

        logger.info("填写合同信息")

        await self._set_select(page, f"{_p}rec_type", info.rec_type)
        await self._set_select(page, f"{_p}currency", info.currency)
        await self._set_select(page, f"{_p}contract_type", info.contract_type)
        await self._set_select(page, f"{_p}IsFree", info.is_free)

        if info.start_date:
            await self._set_field(page, f"{_p}start_date", info.start_date)
        if info.end_date:
            await self._set_field(page, f"{_p}end_date", info.end_date)
        if info.amount:
            await self._set_field(page, f"{_p}amount", info.amount)

        await self._set_field(page, f"{_p}stamp_count", str(info.stamp_count))

        logger.info("合同信息填写完成")

        if info.attachment_paths:
            await self._upload_contract_files(page, info.attachment_paths)

    # ------------------------------------------------------------------
    # 合同附件上传（legalup webuploader 弹窗，与盖章上传同族）
    # ------------------------------------------------------------------

    async def _upload_contract_files(self: Any, page: Page, file_paths: list[str]) -> None:  # pragma: no cover
        """通过「上传附件」弹窗上传合同附件（委托合同信息 Tab 必填项）。

        页面 JS（upFile_contract → legalup.file）会在确认后自动把
        filenamecontract_/fileurlcontract_ 隐藏域写入表单，无需手工注入。
        """
        logger.info("上传合同附件: %d 个", len(file_paths))

        upload_btn = page.locator('button[data-type="upFile_contract"]')
        if await upload_btn.count() == 0:
            raise RuntimeError("未找到合同附件「上传附件」按钮（upFile_contract）")
        await upload_btn.first.click()

        upload_frame = await wait_for_frame(
            page,
            lambda frame: "legalup" in frame.url.lower() and "attachment" in frame.url.lower(),
            timeout=10.0,
            interval=0.15,
        )
        if upload_frame is None:
            upload_frame = await wait_for_frame(
                page, lambda frame: "layui-layer-iframe" in (frame.name or ""), timeout=2.0, interval=0.15
            )
        if upload_frame is None:
            raise RuntimeError("未找到合同附件上传弹窗 iframe")

        # frame 一挂载就带 URL，此时文档还未解析完（webuploader 的 input 尚未入 DOM）。
        # 直接 count() 会因时序误判为 0（归档上传已踩同坑，见 playwright_archive
        # _upload_files 的同类等待）；必须等控件真正出现。
        try:
            await upload_frame.wait_for_selector('input[type="file"]', state="attached", timeout=15_000)
        except PlaywrightTimeoutError:
            raise RuntimeError("上传弹窗内未找到文件选择控件") from None

        file_input = upload_frame.locator('input[type="file"]')
        # webuploader 支持多选：一次性设置全部附件
        await file_input.first.set_input_files(file_paths)
        # 给 webuploader 附件入队留短抖动容错
        await asyncio.sleep(_SHORT_WAIT)

        # 开始上传（webuploader 的 .uploadBtn 可能带 disabled，先移除再点，与盖章上传同款兜底）
        await upload_frame.evaluate(
            "() => {"
            "  const btn = document.querySelector('.uploadBtn');"
            "  if (btn) {"
            "    btn.classList.remove('disabled', 'state-pedding');"
            "    btn.click();"
            "  }"
            "}"
        )
        await asyncio.sleep(_MEDIUM_WAIT * 3)

        # 点击弹层「确定」触发页面回调 addfile_contract，渲染附件行与隐藏域
        await page.evaluate(
            "() => {"
            "  const layers = document.querySelectorAll('.layui-layer');"
            "  for (const layer of layers) {"
            "    for (const a of layer.querySelectorAll('a, button, span')) {"
            "      if (a.innerText && a.innerText.trim() === '确定') { a.click(); return; }"
            "    }"
            "  }"
            "}"
        )

        # 轮询等附件行渲染出来（上限 10s，够数即继续）
        async def _attachment_rows_ready() -> bool:
            return await page.locator("tr.temprow_contract").count() >= len(file_paths)

        await poll_until(_attachment_rows_ready, timeout=10.0, interval=0.25)
        rows = await page.locator("tr.temprow_contract").count()
        if rows < len(file_paths):
            raise RuntimeError(f"合同附件上传后表格行数不足: 期望 {len(file_paths)} 实际 {rows}")
        logger.info("合同附件上传完成: %d 行", rows)

    # ------------------------------------------------------------------
    # 存草稿 / 切换标签
    # ------------------------------------------------------------------

    async def _save_draft(self: Any) -> None:  # pragma: no cover
        """点击存草稿按钮，并校验 OA 返回的保存结果。

        OA 的 ``projectAppReg.frmOk('0')`` 会弹出 ``confirm`` 对话框，
        需要覆盖 ``window.confirm`` 使其自动返回 ``true``。失败时 OA 通过
        ``alert`` 提示校验错误，但 browser 层的 dialog 处理器会自动 accept
        吞掉文案——这里旁路记录 dialog 文案并校验成功标记（提示含成功文案，
        或保存成功后跳离立案页），避免「立案看似成功实际未存草稿」的静默失效。
        """
        page = self._page
        assert page is not None

        logger.info("点击存草稿")

        dialog_messages: list[str] = []

        def _record_dialog(dialog: Any) -> None:
            dialog_messages.append(str(dialog.message))

        page.on("dialog", _record_dialog)
        try:
            # 覆盖 confirm，自动返回 true
            await page.evaluate("window.confirm = () => true")

            initial_url = page.url
            await page.click("#ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_btnSave")
            # 含合同附件的表单存草稿在 OA 服务端可能耗时数秒，给足反馈等待预算；
            # 若期间触发 ASP.NET postback 跳页，wait_for_save_feedback 会把上下文销毁视为导航信号返回。
            await wait_for_save_feedback(page, dialog_messages, initial_url, timeout=15.0)

            await page.wait_for_load_state("domcontentloaded", timeout=15_000)
            # OA 保存成功响应常为 <script>alert('案件已保存未提交...');location.href='../projflw/index.aspx';</script>，
            # 若刚到达 domcontentloaded 尚未弹出 alert 或尚未完成 location.href，再短等一拍捕获结果。
            if not dialog_messages and "ProjectAppRegNew" in page.url:

                async def _saved_signal() -> bool:
                    return bool(dialog_messages) or "ProjectAppRegNew" not in page.url

                await poll_until(_saved_signal, timeout=5.0, interval=0.2)
        finally:
            page.remove_listener("dialog", _record_dialog)

        for message in dialog_messages:
            if is_submit_success_text(message, allow_generic_success=True):
                logger.info("存草稿完成（OA 提示: %s），当前URL: %s", message, page.url)
                return
            raise RuntimeError(f"OA 存草稿失败: {message}")

        if "ProjectAppRegNew" in page.url:
            raise RuntimeError(f"OA 存草稿后仍停留在立案页，未检测到保存成功标记，当前URL: {page.url}")

        logger.info("存草稿完成，当前URL: %s", page.url)

    async def _click_next_tab(self: Any) -> None:  # pragma: no cover
        """点击"下一步"切换到下一个标签页。"""
        page = self._page
        assert page is not None
        await page.click('a.legal_btn[data-type="tabNext"]')
        await asyncio.sleep(_MEDIUM_WAIT)
