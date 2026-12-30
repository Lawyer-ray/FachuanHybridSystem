"""PlaywrightInvoiceMixin._open_page 编排单测（不起真浏览器）。

mock create_browser_async_manual 与 page/context/auth，断言：
- 登录分支（缓存 cookie 有效 / 失效 / 无缓存 SSO）的调用序列
- 案件编号注入 evaluate 的选择器参数与取值
- 查找按钮 / 目标行 / 申请入口的 XPath 定位与点击
- 行级定位未命中时不点「申请对外开票」；异常路径回收会话
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.oa_filing.services.oa_scripts.jtn.invoice import playwright_invoice as pi_mod
from apps.oa_filing.services.oa_scripts.jtn.invoice.playwright_invoice import PlaywrightInvoiceMixin

_INVOICE_PAGE_URL = "https://ims.jtn.com/invoice/ProjectFapiaoRequest.aspx?x=1"
_LOGIN_PAGE_URL = "https://ims.jtn.com/member/login.aspx"


class _PageFactory:
    """按 selector 记录 locator 调用并允许逐 selector 配置 count。"""

    def __init__(self, url: str, counts: dict[str, int] | None = None) -> None:
        self.url = url
        self.counts = counts or {}
        self.selectors: list[str] = []
        self.locators: dict[str, MagicMock] = {}
        self.context = MagicMock()
        self.page = MagicMock()
        self.page.url = url
        self.page.goto = AsyncMock()
        self.page.evaluate = AsyncMock()
        self.page.wait_for_url = AsyncMock()
        self.page.wait_for_selector = AsyncMock()
        self.page.wait_for_load_state = AsyncMock()

        def locator(selector: str) -> MagicMock:
            cached = self.locators.get(selector)
            if cached is not None:
                return cached
            self.selectors.append(selector)
            loc = MagicMock()
            loc.count = AsyncMock(return_value=self.counts.get(selector, 1))
            loc.click = AsyncMock()
            first = MagicMock()
            first.click = AsyncMock()
            loc.first = first
            self.locators[selector] = loc
            return loc

        self.page.locator = locator

    def apply_to(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, AsyncMock]:
        """把工厂页面挂到 create_browser_async_manual，返回可断言的 close hook。"""
        session = SimpleNamespace(page=self.page, context=self.context)
        closes: dict[str, AsyncMock] = {"close": AsyncMock()}
        monkeypatch.setattr(pi_mod, "create_browser_async_manual", AsyncMock(return_value=session))
        monkeypatch.setattr(pi_mod, "close_browser_session", closes["close"])
        return closes


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(pi_mod, "asyncio", SimpleNamespace(sleep=sleep))
    return sleep


def _make_script(monkeypatch, page_url: str = _INVOICE_PAGE_URL, cached_cookies: Any = None) -> tuple[Any, MagicMock]:
    auth = MagicMock()
    auth.load_cookies = MagicMock(return_value=cached_cookies)
    auth.perform_sso_login = AsyncMock(return_value=[{"name": "fresh"}])
    script = PlaywrightInvoiceMixin()
    script._account = "acc"
    script._password = "p"
    inject_mock = AsyncMock()
    script._inject_mock = inject_mock
    monkeypatch.setattr(pi_mod, "inject_to_context", inject_mock)
    script._auth = auth
    return script, auth


class TestOpenPageLoginBranches:
    @pytest.mark.asyncio
    async def test_cached_cookies_valid_skips_sso(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        closes = factory.apply_to(monkeypatch)
        script, auth = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        session = await script._open_page("OA-2026-001")

        assert session.page is factory.page
        assert session.context is factory.context
        auth.load_cookies.assert_called_once()
        script._inject_mock.assert_awaited_once_with(factory.context, [{"name": "sid"}])
        auth.perform_sso_login.assert_not_awaited()
        closes["close"].assert_not_awaited()
        # 登录验活已落到发票页，正式导航不应再白打一次 goto（WP-03 去双次加载）
        assert factory.page.goto.await_count == 1
        factory.page.goto.assert_any_await(pi_mod._INVOICE_URL, wait_until="domcontentloaded", timeout=60_000)
        factory.page.wait_for_url.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_cached_cookies_performs_sso(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        factory.apply_to(monkeypatch)
        script, auth = _make_script(monkeypatch, cached_cookies=None)

        result_session = await script._open_page("OA-2026-001")

        auth.perform_sso_login.assert_awaited_once_with(factory.page, factory.context)
        script._inject_mock.assert_awaited_once_with(factory.context, [{"name": "fresh"}])
        assert result_session.page is factory.page
        factory.page.evaluate.assert_awaited()

    @pytest.mark.asyncio
    async def test_stale_cookies_fall_back_to_sso_then_wait_redirect(self, no_sleep, monkeypatch):
        # 页面 URL 一直停在登录页：缓存失效 → SSO；导航后仍在登录页 → wait_for_url
        factory = _PageFactory(_LOGIN_PAGE_URL)
        factory.apply_to(monkeypatch)
        script, auth = _make_script(monkeypatch, cached_cookies=[{"name": "expired"}])

        await script._open_page("")

        auth.perform_sso_login.assert_awaited_once_with(factory.page, factory.context)
        inject_calls = script._inject_mock.await_args_list
        # 失效缓存先注入一次，SSO 后再注入新 cookies
        assert inject_calls[0].args == (factory.context, [{"name": "expired"}])
        assert inject_calls[1].args == (factory.context, [{"name": "fresh"}])
        factory.page.wait_for_url.assert_awaited_once_with("**/ims.jtn.com/invoice/**", timeout=180_000)
        # 空案件编号 → 不注入、不定位
        factory.page.evaluate.assert_not_awaited()
        assert factory.selectors == []


class TestOpenPageCaseNumberInput:
    @pytest.mark.asyncio
    async def test_input_search_and_apply_click_sequence(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        await script._open_page("OA-2026-001")

        # 案件编号通过 evaluate 注入（去掉 # 的 input id）
        evaluate_call = factory.page.evaluate.await_args
        assert evaluate_call.args[0].startswith("({ inputId, value })")
        assert evaluate_call.args[1] == {
            "inputId": "ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_project_no",
            "value": "OA-2026-001",
        }
        # 查找按钮 → 目标行 → 行内申请链接
        search_selector = f"xpath={pi_mod._SEARCH_BTN_XP}"
        row_selector = 'xpath=//tr[contains(., "OA-2026-001")]'
        apply_selector = row_selector + '//a[contains(., "申请") or contains(., "开票")]'
        assert search_selector in factory.selectors
        assert row_selector in factory.selectors
        assert apply_selector in factory.selectors
        assert factory.selectors.index(search_selector) < factory.selectors.index(row_selector)

        # 通过 page.locator 重新拿 locator mock 校验点击
        search_btn = factory.page.locator(search_selector)
        search_btn.click.assert_awaited_once_with(timeout=10_000)
        apply_link = factory.page.locator(apply_selector)
        apply_link.first.click.assert_awaited_once_with(timeout=10_000)

    @pytest.mark.asyncio
    async def test_search_button_missing_skips_click(self, no_sleep, monkeypatch):
        search_selector = f"xpath={pi_mod._SEARCH_BTN_XP}"
        row_selector = 'xpath=//tr[contains(., "OA-X")]'
        apply_selector = row_selector + '//a[contains(., "申请") or contains(., "开票")]'
        factory = _PageFactory(_INVOICE_PAGE_URL, counts={search_selector: 0, row_selector: 1, apply_selector: 1})
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        session = await script._open_page("OA-X")

        # 查找按钮缺失只跳过按钮点击，目标行与申请入口仍正常处理
        factory.page.locator(search_selector).click.assert_not_awaited()
        apply_link = factory.page.locator(apply_selector)
        apply_link.first.click.assert_awaited_once_with(timeout=10_000)
        assert session is not None

    @pytest.mark.asyncio
    async def test_row_not_found_never_clicks_apply(self, no_sleep, monkeypatch):
        row_selector = 'xpath=//tr[contains(., "OA-MISSING")]'
        apply_selector = row_selector + '//a[contains(., "申请") or contains(., "开票")]'
        factory = _PageFactory(_INVOICE_PAGE_URL, counts={row_selector: 0, apply_selector: 0})
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        session = await script._open_page("OA-MISSING")

        # 轮询多轮仍未出现目标行 → 不点申请入口，浏览器保持打开
        assert no_sleep.await_count >= 10
        factory.page.locator(apply_selector).first.click.assert_not_awaited()
        assert session is not None

    @pytest.mark.asyncio
    async def test_row_found_but_no_apply_link(self, no_sleep, monkeypatch):
        row_selector = 'xpath=//tr[contains(., "OA-9")]'
        apply_selector = row_selector + '//a[contains(., "申请") or contains(., "开票")]'
        factory = _PageFactory(_INVOICE_PAGE_URL, counts={row_selector: 1, apply_selector: 0})
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        session = await script._open_page("OA-9")

        factory.page.locator(apply_selector).first.click.assert_not_awaited()
        assert session is not None


class TestOpenPagePrefill:
    @pytest.mark.asyncio
    async def test_project_id_direct_goto_and_prefill(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])
        guid = "e2871487-5c3f-463f-98c8-876f3e11c995"

        session = await script._open_page(
            "OA-2026-TEST-1",
            amount="10000.00",
            memo="OA-2026-TEST-1-张某诉某公司合同纠纷",
            project_id=guid,
        )

        assert session.page is factory.page
        assert factory.page.goto.await_count == 2
        factory.page.goto.assert_any_await(pi_mod._fapiao_form_url(guid), wait_until="domcontentloaded", timeout=60_000)
        direct_calls = [c.args[0] for c in factory.page.goto.await_args_list if c.args]
        assert any(f"FapiaoRequestReg.aspx?ProjectID={guid}&FirstModel=FINANCE" in u for u in direct_calls)
        factory.page.wait_for_load_state.assert_awaited_once_with("domcontentloaded", timeout=15_000)
        factory.page.evaluate.assert_awaited_once()
        script_arg, kwargs = factory.page.evaluate.await_args.args
        for token in ("fp_Addtype", "fp_sum_amt1", "fp_memo1", "change"):
            assert token in script_arg
        assert kwargs == {
            "typeVal": "1",
            "amt": "10000.00",
            "memo": "OA-2026-TEST-1-张某诉某公司合同纠纷",
        }
        # 直达路径不搜案号、不点保存
        assert factory.selectors == []
        assert all("btnSave" not in s for s in factory.selectors)

    @pytest.mark.asyncio
    async def test_case_search_path_prefills_after_apply_click(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        await script._open_page(
            "OA-2026-TEST-1",
            amount="10000.00",
            memo="OA-2026-TEST-1-张某诉某公司合同纠纷",
        )

        # 第一次 evaluate 填案号，第二次 evaluate 才是预填
        assert factory.page.evaluate.await_count == 2
        first = factory.page.evaluate.await_args_list[0]
        assert first.args[1]["value"] == "OA-2026-TEST-1"
        second = factory.page.evaluate.await_args_list[1]
        assert second.args[1] == {
            "typeVal": "1",
            "amt": "10000.00",
            "memo": "OA-2026-TEST-1-张某诉某公司合同纠纷",
        }
        assert all("btnSave" not in s for s in factory.selectors)

    @pytest.mark.asyncio
    async def test_legacy_call_without_new_args_skips_prefill(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        factory.apply_to(monkeypatch)
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        await script._open_page("OA-2026-001")

        # 旧调用只有填案号那一次 evaluate，不新增预填
        assert factory.page.evaluate.await_count == 1


class TestOpenPageErrorPath:
    @pytest.mark.asyncio
    async def test_exception_reclaims_session_and_reraises(self, no_sleep, monkeypatch):
        factory = _PageFactory(_INVOICE_PAGE_URL)
        closes = factory.apply_to(monkeypatch)
        factory.page.goto = AsyncMock(side_effect=RuntimeError("goto failed"))
        script, _ = _make_script(monkeypatch, cached_cookies=[{"name": "sid"}])

        with pytest.raises(RuntimeError, match="goto failed"):
            await script._open_page("OA-1")

        closes["close"].assert_awaited_once()


class TestPrepareInvoicePageForTakeover:
    """外部传入 page/context 的接管预填：不建浏览器、不点保存、登录态缺失不 hang。"""

    def _make(
        self, monkeypatch: pytest.MonkeyPatch, page_url: str = _INVOICE_PAGE_URL, counts: Any = None
    ) -> tuple[Any, _PageFactory]:
        factory = _PageFactory(page_url, counts=counts)
        script = PlaywrightInvoiceMixin()
        script._account = "acc"
        script._password = "p"
        auth = MagicMock()
        auth.load_cookies = MagicMock(return_value=None)
        script._auth = auth
        return script, factory

    @pytest.mark.asyncio
    async def test_injects_then_direct_goto_and_prefills_without_save(
        self, no_sleep: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        script, factory = self._make(monkeypatch)
        inject = AsyncMock()
        guid = "e2871487-5c3f-463f-98c8-876f3e11c995"

        await script.prepare_invoice_page(
            factory.page,
            factory.context,
            oa_case_number="OA-1",
            amount="10000.00",
            memo="OA-1-张某",
            project_id=guid,
            inject_cookies=inject,
        )

        inject.assert_awaited_once_with(factory.context)
        factory.page.goto.assert_awaited_once_with(
            pi_mod._fapiao_form_url(guid), wait_until="domcontentloaded", timeout=60_000
        )
        factory.page.wait_for_load_state.assert_awaited_once_with("domcontentloaded", timeout=15_000)
        script_arg, kwargs = factory.page.evaluate.await_args.args
        assert script_arg is pi_mod._FILL_FAPIAO_JS
        assert kwargs == {"typeVal": "1", "amt": "10000.00", "memo": "OA-1-张某"}
        assert factory.selectors == []
        assert all("btnSave" not in s for s in factory.selectors)

    @pytest.mark.asyncio
    async def test_search_path_when_no_project_id(self, no_sleep: AsyncMock, monkeypatch: pytest.MonkeyPatch) -> None:
        script, factory = self._make(monkeypatch)
        inject = AsyncMock()

        await script.prepare_invoice_page(
            factory.page,
            factory.context,
            oa_case_number="OA-2026-001",
            amount="500.00",
            memo="OA-2026-001-某案",
            project_id="",
            inject_cookies=inject,
        )

        assert factory.page.evaluate.await_count == 2
        first = factory.page.evaluate.await_args_list[0]
        assert first.args[1] == {
            "inputId": "ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_project_no",
            "value": "OA-2026-001",
        }
        second = factory.page.evaluate.await_args_list[1]
        assert second.args[1] == {"typeVal": "1", "amt": "500.00", "memo": "OA-2026-001-某案"}
        assert all("btnSave" not in s for s in factory.selectors)

    @pytest.mark.asyncio
    async def test_login_page_raises_readable_error_without_wait(
        self, no_sleep: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        script, factory = self._make(monkeypatch, page_url=_LOGIN_PAGE_URL)
        factory.page.goto = AsyncMock(side_effect=lambda *a, **k: None)

        with pytest.raises(pi_mod.OASessionMissingError) as exc_info:
            await script.prepare_invoice_page(
                factory.page,
                factory.context,
                oa_case_number="OA-1",
                project_id="g-1",
                inject_cookies=AsyncMock(),
            )
        assert exc_info.value.code == "OA_SESSION_MISSING"
        assert "扫码" in exc_info.value.message
        factory.page.wait_for_url.assert_not_awaited()
        factory.page.evaluate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_row_not_found_raises_prepare_error_not_silent(
        self, no_sleep: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row_selector = 'xpath=//tr[contains(., "OA-MISSING")]'
        script, factory = self._make(monkeypatch, counts={row_selector: 0})

        with pytest.raises(pi_mod.InvoicePrepareError) as exc_info:
            await script.prepare_invoice_page(
                factory.page,
                factory.context,
                oa_case_number="OA-MISSING",
                inject_cookies=AsyncMock(),
            )
        assert "OA-MISSING" in exc_info.value.message
        assert all("btnSave" not in s for s in factory.selectors)

    @pytest.mark.asyncio
    async def test_inject_cookies_raising_oa_session_missing_propagates(
        self, no_sleep: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        script, factory = self._make(monkeypatch)

        async def bad_inject(_ctx: Any) -> None:
            raise pi_mod.OASessionMissingError()

        with pytest.raises(pi_mod.OASessionMissingError):
            await script.prepare_invoice_page(
                factory.page, factory.context, oa_case_number="OA-1", project_id="g-1", inject_cookies=bad_inject
            )
        factory.page.goto.assert_not_awaited()
