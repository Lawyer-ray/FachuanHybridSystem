"""金诚同达 OA 立案脚本 —— Playwright 表单操作工具。"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from playwright.async_api import Frame, Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from ..case_dialog import poll_until
from .constants import (
    _AJAX_WAIT,
    _CUSTOMER_TYPE_MAP,
    _CUSTOMER_TYPE_SUB_MAP,
    _MEDIUM_WAIT,
    _SHORT_WAIT,
    _XPATH_CREATE_NEW_BTN,
    _XPATH_PERSONAL_TAB,
    _XPATH_SEARCH_BTN,
)
from .filing_models import ClientInfo, _gender_from_id_number

# 客户名比较与 HTTP 立案链路（http_filing._search_customer_http）共用同一个规范化口径
from .http_filing import normalize_text

logger = logging.getLogger("apps.oa_filing.jtn")


class PlaywrightHelpersMixin:  # pragma: no cover
    """Playwright 表单操作工具 mixin。"""

    _page: Page | None

    # ------------------------------------------------------------------
    # 主页面 select / input
    # ------------------------------------------------------------------

    async def _settle_project_ajax(
        self: Any,
        page: Page,
        action: Callable[[], Awaitable[Any]],
        *,
        url_keyword: str = "ProjectAppHandler.ashx",
        timeout_ms: int = 10_000,
    ) -> None:
        """执行触发 OA 级联 AJAX 的 DOM 动作，等目标 Handler 回包后继续。

        回包超时只告警不抛错：非级联字段或页面结构变化时保持原有「继续填写」行为，
        真实回包到达即返回（替代固定 sleep(_AJAX_WAIT)）。
        """
        try:
            async with page.expect_response(lambda resp: url_keyword in resp.url, timeout=timeout_ms):
                await action()
        except PlaywrightTimeoutError:
            logger.warning("等待 %s 回包超时（%dms），继续后续填写", url_keyword, timeout_ms)

    async def _wait_select_option(
        self: Any,
        page: Page,
        element_id: str,
        value: str,
        *,
        timeout: float = 10.0,
    ) -> bool:
        """轮询等待下拉框 DOM 中出现指定 value 的 <option>（确保 AJAX 回调已渲染进 DOM）。

        OA 的 changeProjCateGory 同时触发 ProCategoryGetList / StageGetList / WhichSideGetList
        三个异步请求，仅等首个 ProjectAppHandler.ashx 回包时，目标下拉框往往尚未填充完成
        （2026-12-28 刑事立案复现：stage_id 被提前赋空，随后 StageGetList 回调重置为「请选择」）。
        直接等目标 option 落入 DOM 才能彻底消除竞态。
        """
        if not value:
            return True

        async def _has_option() -> bool:
            return bool(
                await page.evaluate(
                    """(payload) => {
                        const el = document.getElementById(payload.id);
                        if (!el || !el.options) return false;
                        for (let i = 0; i < el.options.length; i++) {
                            if (el.options[i].value === payload.val) return true;
                        }
                        return false;
                    }""",
                    {"id": element_id, "val": value},
                )
            )

        ready = bool(await poll_until(_has_option, timeout=timeout, interval=0.15))
        if not ready:
            logger.warning("等待下拉框 %s 出现选项 %s 超时（%.1fs）", element_id, value, timeout)
        return ready

    async def _set_select(self: Any, page: Page, element_id: str, value: str) -> None:  # pragma: no cover
        """设置主页面 select 的值并触发 change 事件（非 Chosen.js）。"""
        await page.evaluate(
            f"""(val) => {{
            var el = document.getElementById('{element_id}');
            if (el) {{
                el.value = val;
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
            }}
        }}""",
            value,
        )

    async def _set_field(self: Any, page: Page, element_id: str, value: str) -> None:  # pragma: no cover
        """通过 id 设置 input/textarea 的值。"""
        await page.evaluate(
            f"""(val) => {{
            var el = document.getElementById('{element_id}');
            if (el) el.value = val;
        }}""",
            value,
        )

    async def _set_field_by_name(self: Any, page: Page, name: str, value: str) -> None:  # pragma: no cover
        """通过 name 属性设置 select/input 的值。"""
        await page.evaluate(
            f"""(val) => {{
            var el = document.querySelector('[name="{name}"]');
            if (el) el.value = val;
        }}""",
            value,
        )

    # ------------------------------------------------------------------
    # CreateCustomer iframe 操作
    # ------------------------------------------------------------------

    async def _eval_create_iframe(self: Any, page: Page, js_code: str, *args: Any) -> Any:  # pragma: no cover
        """在 CreateCustomer iframe 内执行 JS，并等待 iframe 及其 jQuery 就绪。

        点击"创建新客户"后新建的 iframe 需要时间加载 jQuery，
        过早执行会让 ``$`` 拿到非函数而抛错（``$ is not a function``）。
        本方法会重试直到 jQuery 可用或超时，而不是在首次尝试就失败。
        js_code 是一个 JS 函数字符串，函数签名为 (arg?) => {...}。
        """
        arg = args[0] if args else None
        # 点击"创建新客户"后，创建窗口是 id 最大的 layui-layer-iframe。
        # 不能靠 src 含 CreateCustomer 定位：OA 慢加载时 src 最后才填上该值，
        # 靠它匹配会一直错过。用 id 最大 + 表单 #customer_Type 已渲染来判定
        # 真正的客户创建表单就绪，再执行填充。
        wrapped = (
            "(arg) => {"
            "  let __f = null, __m = -1;"
            "  for (const __i of document.querySelectorAll('iframe[id^=\"layui-layer-iframe\"]')) {"
            "    const __n = parseInt((__i.id || '').replace('layui-layer-iframe', ''), 10);"
            "    if (__n > __m) { __m = __n; __f = __i; }"
            "  }"
            '  if (!__f) return "__NO_IFRAME__";'
            "  const iframe = __f;"
            "  if (!iframe.contentWindow || typeof iframe.contentWindow.jQuery !== 'function') return false;"
            "  const doc = iframe.contentDocument;"
            "  if (!doc || !doc.getElementById('customer_Type')) return false;"
            "  const fn = " + (js_code.strip() if js_code else "() => null") + ";"
            "  return fn(arg);"
            "}"
        )
        last_reason = "CreateCustomer iframe 未找到"
        deadline = time.monotonic() + _MEDIUM_WAIT * 12  # 约 24s 等待 iframe 与 jQuery 就绪
        while time.monotonic() < deadline:
            try:
                result = await page.evaluate(wrapped, arg)
                if result == "__NO_IFRAME__":
                    last_reason = "CreateCustomer iframe 未找到"
                elif result is False:
                    last_reason = "CreateCustomer iframe 的 jQuery/表单尚未就绪"
                else:
                    # js_code 大多无 return 语句，fn(arg) 返回 undefined → result 为 None，
                    # 此时也算执行成功，不能当作"未找到"重试
                    return result
            except Exception as exc:
                last_reason = str(exc)
            await asyncio.sleep(_SHORT_WAIT)
        # 放弃前 dump 当前 iframe，便于判断是"创建窗口加载过慢"还是"src 不再匹配"
        try:
            frames = await page.evaluate(
                "() => Array.from(document.querySelectorAll('iframe')).map(f => ({ id: f.id, src: (f.src || '').split('?')[0] }))"
            )
            logger.error("等待 CreateCustomer iframe 超时，当前 iframe 列表: %s", frames)
        except Exception:
            logger.debug("获取当前 iframe 列表失败（已忽略）", exc_info=True)
            pass
        raise RuntimeError(f"等待 CreateCustomer iframe JS 执行超时: {last_reason}")

    async def _set_chosen(self: Any, page: Page, field_id: str, value: str) -> None:  # pragma: no cover
        """设置 Chosen.js 下拉框的值并触发更新事件。"""
        await self._eval_create_iframe(
            page,
            f"""(val) => {{
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            $('#{field_id}', doc).val(val);
            $('#{field_id}', doc).trigger('chosen:updated');
            $('#{field_id}', doc).trigger('change');
        }}""",
            value,
        )

    async def _set_input(self: Any, page: Page, field_id: str, value: str) -> None:  # pragma: no cover
        """通过 jQuery 设置输入框的值。"""
        await self._eval_create_iframe(
            page,
            f"""(val) => {{
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            $('#{field_id}', doc).val(val);
        }}""",
            value,
        )

    # ------------------------------------------------------------------
    # 客户搜索弹窗 / iframe
    # ------------------------------------------------------------------

    async def _find_latest_client_iframe(self: Any, page: Page) -> str | None:  # pragma: no cover
        """动态查找最新的 layui-layer-iframe，找不到时等待并重试。

        每次打开搜索弹窗，iframe ID 会递增（100002, 100003, ...），
        取 ID 最大的那个即为当前弹窗。点击"添加委托方"后弹窗 iframe 是
        异步插入 DOM 的，不能只在点击后查一次就作罢，否则会因弹窗尚未
        就绪而误判为"页面结构变了"。等待超时返回 None，并打印真实 iframe
        列表；由调用方决定是否重试点击。
        """

        async def _latest_iframe_id() -> str:
            return str(
                await page.evaluate(
                    """() => {
                const iframes = document.querySelectorAll('iframe[id^="layui-layer-iframe"]');
                if (iframes.length === 0) return '';
                let maxId = '';
                let maxNum = -1;
                for (const f of iframes) {
                    const num = parseInt(f.id.replace('layui-layer-iframe', ''), 10);
                    if (num > maxNum) {
                        maxNum = num;
                        maxId = f.id;
                    }
                }
                return maxId;
            }"""
                )
                or ""
            )

        # 轮询等待弹窗 iframe 挂载（上限约 12s，出现即返回）
        iframe_id = await poll_until(_latest_iframe_id, timeout=_MEDIUM_WAIT * 6, interval=_SHORT_WAIT)
        if iframe_id:
            logger.info("使用 iframe: %s", iframe_id)
            return f'//*[@id="{iframe_id}"]'

        # 超时：收集页面当前 iframe 的 id/src，便于判断是时序还是结构变更
        iframes = await page.evaluate(
            """() => Array.from(document.querySelectorAll('iframe'))
                .map(f => ({ id: f.id, src: (f.src || '').split('/').pop() || '' }));"""
        )
        logger.warning("等待客户弹窗 iframe 超时，当前页面 iframe 列表: %s", iframes)
        return None

    async def _resolve_client_frame(self: Any, page: Page, iframe_xpath: str) -> Frame:  # pragma: no cover
        """把客户弹窗 iframe 解析为真正的 Frame 对象。

        必须用 Frame 而不是 ``page.frame_locator()``：FrameLocator 的 locator 会拼成
        ``frame >> internal:control=enter-frame >> inner`` 链式选择器，而 CloakBrowser
        的 humanize 层在隔离世界里只用原生 DOM API 解析选择器，遇到 ``>>`` 直接抛
        ``UnsupportedHumanizeSelectorError``（立案报错即源于此）。换成 Frame 后选择器
        在子 frame 自己的 document 里解析，humanize 走 frame 级补丁，既可用又保留
        拟人化点击/输入。
        """
        handle = await page.query_selector(f"xpath={iframe_xpath}")
        if handle is None:
            raise RuntimeError(f"客户搜索弹窗 iframe 未找到: {iframe_xpath}")
        frame = await handle.content_frame()
        if frame is None:
            raise RuntimeError(f"无法进入客户搜索弹窗 iframe: {iframe_xpath}")
        logger.info("客户弹窗 frame 就绪: %s", frame.url)
        return frame

    async def _get_latest_iframe_id(self: Any, page: Page) -> str:  # pragma: no cover
        """获取当前最新弹窗 iframe 的 id；找不到时返回空串（不得回落假 id）。"""
        return (
            await page.evaluate(
                """() => {
            const iframes = document.querySelectorAll('iframe[id^="layui-layer-iframe"]');
            let maxId = '', maxNum = -1;
            for (const f of iframes) {
                const num = parseInt(f.id.replace('layui-layer-iframe', ''), 10);
                if (num > maxNum) { maxNum = num; maxId = f.id; }
            }
            return maxId;
        }"""
            )
            or ""
        )

    # ------------------------------------------------------------------
    # 客户搜索 / 选择 / 创建
    # ------------------------------------------------------------------

    async def _try_select_client(  # pragma: no cover
        self: Any,
        page: Page,
        iframe: Frame,
        client: ClientInfo,
    ) -> bool:
        """在搜索结果中选中名称为 `client.name` 的客户并确认。

        layui table radio 选中需通过内部缓存 LAY_CHECKED 标志，
        然后直接调用 parent.projectAppReg.loadCustomer 并关闭弹窗。

        结果必须验证：cache 为空时 JS 静默 return 曾造成「已选中已有客户」
        假阳性——弹窗实际未关，后续步骤会被遮罩挡住（与盖章选案弹窗同族）。

        S21-b-34（2026-11-23 二轮审计）：原实现恒取搜索结果第一条 `cache[0]`，
        第一行客户名只写日志、从不与 `client.name` 比对；OA 搜索是子串模糊匹配，
        「张三」会命中「张三丰」并被挂成委托方（HTTP 链路是精确名匹配，两条链路
        口径不一致）→ 现在按「规范化后名称完全相等」过滤搜索结果：唯一命中才选中，
        无命中返回 False 走新建客户，多条同名则报错交人工核对（选错委托方是写进
        对方法系统的实质错误，宁可停下）。
        """
        # 第4列（index=3）是客户名称；行序与 layui table 缓存 cache 的下标一致
        name_cells = iframe.locator('xpath=//*[@id="form1"]/div[5]/div[2]/div[2]/table/tbody/tr/td[4]/div')
        if await name_cells.count() == 0:
            return False

        wanted = normalize_text(client.name)
        row_names = [normalize_text(text) for text in await name_cells.all_text_contents()]
        matched = [idx for idx, name in enumerate(row_names) if name and name == wanted]
        if not matched:
            logger.info(
                "搜索结果的 %d 条客户中没有名称为「%s」的记录，按未找到处理",
                len(row_names),
                client.name,
            )
            return False
        if len(matched) > 1:
            raise RuntimeError(
                f"OA 客户库中名称为「{client.name}」的客户有 {len(matched)} 条，无法确定委托方，请人工核对后再立案"
            )
        row_index = matched[0]

        # 通过 JS 设置 layui table 内部缓存的选中状态，然后调用确认逻辑；
        # 返回状态串而非静默 return：cache 为空/下标越界/iframe 消失都属于选择链路故障，
        # 必须报错停下——返回 False 会让 _add_client 走新建客户，在 OA 重复创建同名客户
        iframe_id = await self._get_latest_iframe_id(page)
        if not iframe_id:
            raise RuntimeError(f"客户搜索弹窗 iframe 不存在，无法选中客户「{client.name}」，请人工核对后再立案")
        status = await page.evaluate(
            """(payload) => {
            const iframe = document.getElementById(payload.iframeId);
            if (!iframe) return 'no-iframe';
            const layui = iframe.contentWindow.layui;
            const cache = layui && layui.table ? layui.table.cache['custable'] : null;
            if (!cache || cache.length === 0) return 'no-cache';
            const row = cache[payload.rowIndex];
            if (!row) return 'no-row';
            row['LAY_CHECKED'] = true;
            const data = [row];
            data[0]['istemp'] = 'Z';
            iframe.contentWindow.parent.projectAppReg.loadCustomer(data);
            const index = iframe.contentWindow.parent.layer.getFrameIndex(iframe.contentWindow.name);
            iframe.contentWindow.parent.layer.close(index);
            return 'ok';
        }""",
            {"iframeId": iframe_id, "rowIndex": row_index},
        )
        if status != "ok":
            raise RuntimeError(f"客户选择失败（status={status}），无法选中客户「{client.name}」，请人工核对后再立案")

        # 弹窗必须真正关闭：layer.close 后 iframe 应被移除，轮询等待其消失
        async def _no_iframes() -> bool:
            remaining = await page.evaluate(
                "() => document.querySelectorAll('iframe[id^=\"layui-layer-iframe\"]').length"
            )
            return not remaining

        if await poll_until(_no_iframes, timeout=5.0, interval=_SHORT_WAIT):
            logger.info("已选中已有客户: %s", row_names[row_index])
            return True
        raise RuntimeError(f"已选中客户「{client.name}」但弹窗未关闭，请人工核对后再立案")

    async def _create_new_client(  # pragma: no cover
        self: Any,
        iframe: Frame,
        client: ClientInfo,
    ) -> None:
        """点击创建新客户，进入二级 iframe 并填充所有必填字段。

        二级 iframe 的 id 是动态生成的（layui-layer-iframeXXXXX），
        通过 src 匹配 CreateCustomer.aspx 来定位。
        所有 Chosen.js 下拉框统一通过 jQuery 操作。
        """
        await iframe.locator(f"xpath={_XPATH_CREATE_NEW_BTN}").click()

        assert self._page is not None
        page = self._page

        type_value: str = _CUSTOMER_TYPE_MAP.get(client.client_type, "01")
        is_natural: bool = client.client_type == "natural"

        # ── 1. 选择客户类型（触发 change 事件加载客户类型细分） ──
        await self._eval_create_iframe(
            page,
            """(typeValue) => {
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            $('#customer_Type', doc).val(typeValue);
            $('#customer_Type', doc).trigger('chosen:updated');
            $('#customer_Type', doc).trigger('change');
        }""",
            type_value,
        )
        await asyncio.sleep(_AJAX_WAIT)

        # ── 2. 客户类型细分 ──
        type_sub: str = _CUSTOMER_TYPE_SUB_MAP.get(client.client_type, "01-08")
        await self._set_chosen(page, "customer_Type_zj", type_sub)

        # ── 3. 基本信息 ──
        await self._set_input(page, "customer_name", client.name)
        await self._set_input(page, "customer_Address", client.address or "/")
        await self._set_input(page, "customer_callNo", client.phone or "/")

        # ── 4. 固定默认值下拉框 ──
        await self._set_chosen(page, "customer_country", "01")  # 中国
        await self._set_chosen(page, "customer_Source", "01")  # 主动开拓获得客户

        if is_natural:
            await self._fill_natural_person(page, client)
        else:
            await self._fill_enterprise(page, client)

        # ── 5. 点击确定提交（使用原生 click 确保事件冒泡到委托处理器） ──
        await self._eval_create_iframe(
            page,
            """() => {
            const doc = iframe.contentDocument;
            const btn = doc.getElementById('btnSaveCustomer');
            if (btn) btn.click();
        }""",
        )
        await asyncio.sleep(_MEDIUM_WAIT)
        logger.info("已提交创建客户: %s (%s)", client.name, client.client_type)

    async def _fill_enterprise(self: Any, page: Page, client: ClientInfo) -> None:  # pragma: no cover
        """填充企业类型特有的必填字段。"""
        await self._set_chosen(page, "customer_is_IPO", "0")  # 否
        await self._set_chosen(page, "customer_is_FiveQ", "0")  # 否
        await self._set_chosen(page, "customer_is_ChinaTopFiveH", "0")  # 否

        # 行业 - 随便选"批发和零售业"，触发 change 加载行业细分
        await self._eval_create_iframe(
            page,
            """() => {
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            $('#customer_hangye', doc).val('06');
            $('#customer_hangye', doc).trigger('chosen:updated');
            $('#customer_hangye', doc).trigger('change');
        }""",
        )
        await asyncio.sleep(_AJAX_WAIT)

        # 行业细分 - 选第一个非空选项
        await self._eval_create_iframe(
            page,
            """() => {
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            const opts = $('#customer_hangye_zj option', doc);
            if (opts.length > 1) {
                $('#customer_hangye_zj', doc).val(opts.eq(1).val());
                $('#customer_hangye_zj', doc).trigger('chosen:updated');
            }
        }""",
        )

        # 法定代表人信息
        await self._set_chosen(page, "customer_Statutory", "01")  # 法定代表人
        await self._set_chosen(page, "customer_Statutory_Positions", "01")  # 董事长
        await self._set_input(
            page,
            "customer_Statutory_name",
            client.legal_representative or "/",
        )
        await self._set_input(page, "customer_Statutory_tel", "/")

    async def _fill_natural_person(self: Any, page: Page, client: ClientInfo) -> None:  # pragma: no cover
        """填充自然人类型特有的必填字段。"""
        id_number: str = client.id_number or ""

        gender: str = _gender_from_id_number(id_number)
        await self._set_chosen(page, "customer_PersonSex", gender)

        await self._set_input(page, "customer_PersonCard", id_number)
        # 出生日期由 OA 页面的 getBirth 事件自动从身份证号提取，
        # 但需要触发 blur 事件
        await self._eval_create_iframe(
            page,
            """() => {
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            $('#customer_PersonCard', doc).trigger('blur');
        }""",
        )

        # 如果出生日期仍为空，手动从身份证号提取
        await self._eval_create_iframe(
            page,
            f"""() => {{
            const $ = iframe.contentWindow.jQuery;
            const doc = iframe.contentDocument;
            if (!$('#customer_PersonBirth', doc).val()) {{
                const id = {_js_str(id_number)};
                if (id.length === 18) {{
                    const y = id.substring(6, 10);
                    const m = id.substring(10, 12);
                    const d = id.substring(12, 14);
                    $('#customer_PersonBirth', doc).val(y + '-' + m + '-' + d);
                }}
            }}
        }}""",
        )

        # 身份证地址 = 客户地址
        await self._set_input(
            page,
            "customer_PersonAddress",
            client.address or "/",
        )


# ↓↓ 由 PlaywrightHelpersMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _js_str(value: str) -> str:  # pragma: no cover
    """将 Python 字符串转为安全的 JS 字符串字面量。"""
    escaped: str = value.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    return f"'{escaped}'"
