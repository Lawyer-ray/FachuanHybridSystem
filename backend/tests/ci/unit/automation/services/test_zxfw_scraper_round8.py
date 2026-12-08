"""zxfw_scraper.py — round8 tests.

Covers run() with all three download strategies, the degradable / retriable 错误分类
（``court_document/errors.py``）、fallback flow、懒建浏览器上下文与异常处理路径。

Playwright 可用性真探测已收敛到 `apps.core.services.browser.browser_binary_available`，
见 `test_browser_binary_available.py`。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

# browser_binary_available 在 run() 里是函数内局部 import
# （``from apps.core.services.browser import browser_binary_available``），
# 所以 patch 目标必须是源模块属性，打在 zxfw_scraper 上会 AttributeError。
# 同理 plugins_available 也是函数内 import，patch 源模块。
_BROWSER_PKG = "apps.core.services.browser"
_SMS_COLLECT_CAPABILITY = "apps.automation.services.sms.collect.capability"
_INTERCEPT_MOD = "apps.automation.services.scraper.scrapers.court_document._zxfw_intercept_mixin"


class _IdentityVerifyPage:
    """只回答「页面停在身份核验闸门」的最简 page 替身（不启真浏览器）。"""

    def __init__(self, hits: tuple[str, ...] = ("身份核验",)):
        self.hits = hits
        self.removed_listener = False

    def on(self, event, handler):
        return None

    def remove_listener(self, event, handler):
        self.removed_listener = True

    def wait_for_load_state(self, state, timeout):
        return None

    def close(self):
        return None

    def get_by_text(self, text):
        locator = MagicMock()
        locator.count.return_value = 1 if text in self.hits else 0
        return locator


class _StubInterceptScraper:
    """绕开拦截 mixin 里那层 super() 转发，只留拦截器本体可测（不导航、不真等）。"""

    page: object

    def __init__(self, page):
        self.page = page

    def _debug_log(self, message, data=None):
        return None

    def navigate_to_url(self):
        return None

    def random_wait(self, min_s, max_s):
        return None


# ── ZxfwCourtScraper.run ──────────────────────────────────────────────


class TestZxfwCourtScraperRun:
    @pytest.fixture(autouse=True)
    def _plugins_present(self):
        """run() 降级前有 plugins 能力闸门：这些用例要走降级链，必须让「有插件」成立。

        不能用真探测：公开克隆/CI 不 checkout backend/plugins 子模块，真值会是 False，
        那样所有降级用例都会变成 ZXFW_IDENTITY_VERIFY_REQUIRED。
        """
        with patch(f"{_SMS_COLLECT_CAPABILITY}.plugins_available", return_value=True):
            yield

    def _make_scraper(self):
        from apps.automation.services.scraper.scrapers.court_document.zxfw_scraper import ZxfwCourtScraper

        scraper = ZxfwCourtScraper.__new__(ZxfwCourtScraper)
        scraper.task = MagicMock()
        scraper.task.url = "https://zxfw.court.gov.cn/test"
        # 纯 API 模式构造：无浏览器上下文，浏览器服务可按需懒创建
        scraper.browser_service = MagicMock()
        scraper.page = None  # type: ignore[assignment]
        scraper.context = None
        return scraper

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_direct_api_success(self, mock_binary_available):
        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(return_value={"document_count": 1, "downloaded_count": 1})

        result = scraper.run()
        assert result["document_count"] == 1

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=False)
    def test_direct_api_fails_and_browser_unavailable(self, mock_binary_available):
        """直连失败且浏览器真探测不通时，抛 ZXFW_BROWSER_UNAVAILABLE（不可降级/不重试），
        文案里必须同时留着直连真因和可照抄的安装命令——修复前只看到「Playwright 未安装」。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_BROWSER_UNAVAILABLE,
            CourtDocumentDownloadError,
        )

        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api error"))

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper.run()

        exc = exc_info.value
        assert exc.code == ZXFW_BROWSER_UNAVAILABLE
        assert exc.retriable is False
        assert exc.degradable is False
        assert "api error" in str(exc)
        assert "playwright install chromium" in str(exc)
        mock_binary_available.assert_called_once_with()
        # 浏览器不可用就不该再去创建上下文
        scraper.browser_service.create_context.assert_not_called()

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_direct_api_fails_intercept_success(self, mock_binary_available):
        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api error"))
        scraper._download_via_api_intercept_with_navigation = MagicMock(
            return_value={"document_count": 1, "downloaded_count": 1}
        )

        result = scraper.run()
        assert result["method"] == "api_intercept"
        assert "direct_api_error" in result

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_direct_api_fails_intercept_fails_fallback_success(self, mock_binary_available):
        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api error"))
        scraper._download_via_api_intercept_with_navigation = MagicMock(side_effect=RuntimeError("intercept error"))
        scraper._download_via_fallback = MagicMock(return_value={"downloaded_count": 1})

        result = scraper.run()
        assert result["method"] == "fallback"
        assert "direct_api_error" in result
        assert "api_intercept_error" in result

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_all_methods_fail(self, mock_binary_available):
        """三路全败抛 ZXFW_ALL_METHODS_FAILED：可重试但不可降级，三条真因一条都不能少。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_ALL_METHODS_FAILED,
            CourtDocumentDownloadError,
        )

        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api error"))
        scraper._download_via_api_intercept_with_navigation = MagicMock(side_effect=RuntimeError("intercept error"))
        scraper._download_via_fallback = MagicMock(side_effect=RuntimeError("fallback error"))

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper.run()

        exc = exc_info.value
        assert exc.code == ZXFW_ALL_METHODS_FAILED
        assert exc.retriable is True
        for key in ("direct_api_error", "api_intercept_error", "fallback_error"):
            assert exc.context[key], f"context 缺少 {key} 真因"
        message = str(exc)
        assert "api error" in message
        assert "intercept error" in message
        assert "fallback error" in message

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_direct_api_fails_lazy_browser_fallback_all_fail(self, mock_binary_available):
        """直接 API 失败后应懒创建浏览器再走降级策略；策略全部失败时错误信息完整，
        且自建浏览器上下文在 finally 中关闭（不留浏览器泄漏）。

        该场景对应 requires_browser=False 的纯 API 模式（2026-10-27 任务 313 实发）：
        修复前降级两策略因 self.page 恒为 None 直接死路，三级降级名存实亡。
        """
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_ALL_METHODS_FAILED,
            CourtDocumentDownloadError,
        )

        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api timeout"))
        scraper._download_via_api_intercept_with_navigation = MagicMock(side_effect=RuntimeError("intercept error"))
        scraper._download_via_fallback = MagicMock(side_effect=RuntimeError("fallback error"))

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper.run()

        exc = exc_info.value
        assert exc.code == ZXFW_ALL_METHODS_FAILED
        assert exc.retriable is True
        errors = exc.context
        for key in ("direct_api_error", "api_intercept_error", "fallback_error"):
            assert errors[key], f"context 缺少 {key} 真因"
        message = str(exc)
        assert "api timeout" in message
        assert "intercept error" in message
        assert "fallback error" in message
        # 懒初始化已执行：降级策略拿到的是浏览器页面而非 page is None 死路
        assert errors["browser_initialized"] is True
        assert "浏览器页面未初始化" not in errors["api_intercept_error"]
        assert "浏览器页面未初始化" not in errors["fallback_error"]
        # 懒初始化已执行：自建上下文用完即关，不留浏览器泄漏
        scraper.browser_service.create_context.assert_called_once_with(use_anti_detection=True)
        created_context = scraper.browser_service.create_context.return_value
        created_context.new_page.assert_called_once()
        created_context.new_page.return_value.close.assert_called_once()
        created_context.close.assert_called_once()
        assert scraper.page is None
        assert scraper.context is None

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_shared_browser_context_not_closed_by_run(self, mock_binary_available):
        """dispatcher 预建的共享上下文（page 已存在）不应被 run() 关闭。"""
        scraper = self._make_scraper()
        shared_page, shared_context = MagicMock(), MagicMock()
        scraper.page, scraper.context = shared_page, shared_context
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api error"))
        scraper._download_via_api_intercept_with_navigation = MagicMock(
            return_value={"document_count": 1, "downloaded_count": 1}
        )

        result = scraper.run()

        assert result["method"] == "api_intercept"
        scraper.browser_service.create_context.assert_not_called()
        shared_page.close.assert_not_called()
        shared_context.close.assert_not_called()
        assert scraper.page is shared_page

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_direct_api_error_not_degradable_is_reraised(self, mock_binary_available):
        """不可降级的直连错误（如链接被服务端判死）原样抛出同一实例：不探测浏览器、不建上下文。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_LINK_INVALID,
            CourtDocumentDownloadError,
        )

        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        link_invalid_error = CourtDocumentDownloadError(
            ZXFW_LINK_INVALID, "校验失败,对路径进行了修改", retriable=False, degradable=False
        )
        scraper._download_via_direct_api = MagicMock(side_effect=link_invalid_error)

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper.run()

        assert exc_info.value is link_invalid_error
        mock_binary_available.assert_not_called()
        scraper.browser_service.create_context.assert_not_called()

    @patch(f"{_SMS_COLLECT_CAPABILITY}.plugins_available", return_value=False)
    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_missing_plugins_raises_identity_verify_required(self, mock_binary_available, mock_plugins_available):
        """没装 backend/plugins：降级开浏览器过不了送达页的「身份核验」闸门，直撂不再开浏览器。

        直连本身不需要插件（所以闸门在直连之后），且不能先去探 Chromium：
        那两个 403/缺后四位的真因都会被「浏览器没装」顶掉。
        """
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_IDENTITY_VERIFY_REQUIRED,
            CourtDocumentDownloadError,
        )

        scraper = self._make_scraper()
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api timeout"))

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper.run()

        exc = exc_info.value
        assert exc.code == ZXFW_IDENTITY_VERIFY_REQUIRED
        assert exc.retriable is False
        assert exc.degradable is False
        assert "api timeout" in str(exc), "直连真因不能被吞掉"
        assert "后四位" in str(exc), "要告诉律师该改走「短信 + 后四位代收」"
        mock_plugins_available.assert_called_once_with()
        scraper.browser_service.create_context.assert_not_called()
        # 插件闸门在前：连 Chromium 都不该去探
        mock_binary_available.assert_not_called()

    @patch(f"{_SMS_COLLECT_CAPABILITY}.plugins_available", return_value=False)
    def test_missing_plugins_with_tail4_uses_browser_identity_path(self, mock_plugins_available):
        """无插件机型但任务里带着后四位：走浏览器核验路，而不是判死。

        `zxfw_phone_tail4` 由提交入口经 `process_options` 写进 `task.config`；
        这条用例钉住「填了四位就一定能收」，防止那个键变成没人读的死管道。
        """
        scraper = self._make_scraper()
        scraper.task.config = {"zxfw_phone_tail4": "0615"}
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api timeout"))
        scraper._download_via_browser_identity = MagicMock(
            return_value={"downloaded_count": 1, "method": "browser_identity"}
        )

        result = scraper.run()

        assert result["method"] == "browser_identity"
        scraper._download_via_browser_identity.assert_called_once()
        assert scraper._download_via_browser_identity.call_args.args[0] == "0615"

    @patch(f"{_SMS_COLLECT_CAPABILITY}.plugins_available", return_value=False)
    def test_missing_plugins_with_incomplete_tail4_still_raises(self, mock_plugins_available):
        """不足 4 位 / 配置不是 dict 一律当没填：拿半截串撞核验只会得到「后四位不对」。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_IDENTITY_VERIFY_REQUIRED,
            CourtDocumentDownloadError,
        )

        for config in ({"zxfw_phone_tail4": "061"}, {"zxfw_phone_tail4": ""}, None):
            scraper = self._make_scraper()
            scraper.task.config = config
            scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
            scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api timeout"))
            scraper._download_via_browser_identity = MagicMock()

            with pytest.raises(CourtDocumentDownloadError) as exc_info:
                scraper.run()

            assert exc_info.value.code == ZXFW_IDENTITY_VERIFY_REQUIRED, config
            scraper._download_via_browser_identity.assert_not_called()

    @patch(f"{_BROWSER_PKG}.browser_binary_available", return_value=True)
    def test_intercept_failed_on_identity_page_skips_fallback(self, mock_binary_available):
        """拦截失败后页面还停在核验页：不再进第三路页面点击白等 15s（0 button / 0 iframe）。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_IDENTITY_VERIFY_REQUIRED,
            CourtDocumentDownloadError,
        )

        scraper = self._make_scraper()
        identity_page = _IdentityVerifyPage()
        scraper.browser_service.create_context.return_value.new_page.return_value = identity_page
        scraper._prepare_download_dir = MagicMock(return_value=MagicMock())
        scraper._download_via_direct_api = MagicMock(side_effect=RuntimeError("api error"))
        scraper._download_via_api_intercept_with_navigation = MagicMock(side_effect=RuntimeError("intercept error"))
        scraper._download_via_fallback = MagicMock(return_value={"downloaded_count": 1})

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper.run()

        exc = exc_info.value
        assert exc.code == ZXFW_IDENTITY_VERIFY_REQUIRED
        assert exc.degradable is False
        assert "intercept error" in exc.context["api_intercept_error"]
        scraper._download_via_fallback.assert_not_called()
        # 自建浏览器上下文即使在这条早退路上也必须关掉（finally 不能被绕过）
        scraper.browser_service.create_context.return_value.close.assert_called_once()
        assert scraper.page is None


# ── 身份核验闸门的判定与提前失败 ──────────────────────────────


class TestIdentityVerificationGate:
    def test_none_page_is_not_identity_verify_page(self):
        from apps.automation.services.scraper.scrapers.court_document._zxfw_intercept_mixin import (
            page_requires_identity_verification,
        )

        assert page_requires_identity_verification(None) is False

    def test_probe_error_is_swallowed(self):
        """判定失败不能变成新的下载失败：页面残缺（没 get_by_text）时答 False。"""
        from apps.automation.services.scraper.scrapers.court_document._zxfw_intercept_mixin import (
            page_requires_identity_verification,
        )

        assert page_requires_identity_verification(object()) is False

    def test_closed_page_error_is_swallowed(self):
        from playwright.sync_api import Error as PlaywrightError

        from apps.automation.services.scraper.scrapers.court_document._zxfw_intercept_mixin import (
            page_requires_identity_verification,
        )

        page = MagicMock()
        page.get_by_text.side_effect = PlaywrightError("Target page, context or browser has been closed")

        assert page_requires_identity_verification(page) is False

    @patch(f"{_INTERCEPT_MOD}.time.sleep")
    def test_intercept_polling_stops_on_identity_verify_page(self, mock_sleep):
        """轮询期间发现页面停在核验页 → 立刻抛 ZXFW_IDENTITY_VERIFY_REQUIRED，不等满 30s。

        核验没过页面根本不会发 getWsListBySdbhNew，等到超时也是白等（2026-12-08 单轮白烧 30s）。
        """
        from apps.automation.services.scraper.scrapers.court_document._zxfw_intercept_mixin import ZxfwInterceptMixin
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_IDENTITY_VERIFY_REQUIRED,
            CourtDocumentDownloadError,
        )

        page = _IdentityVerifyPage()
        stub = type("StubScraper", (_StubInterceptScraper, ZxfwInterceptMixin), {})(page)

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            stub._intercept_api_response_with_navigation(timeout=30000)

        exc = exc_info.value
        assert exc.code == ZXFW_IDENTITY_VERIFY_REQUIRED
        assert exc.retriable is False
        assert exc.degradable is False
        assert "身份核验" in str(exc)
        assert exc.context["elapsed_ms"] < 30000, "命中核验页必须立刻收工"
        # 第一拍就命中，不该继续轮询
        mock_sleep.assert_called_once()
        assert page.removed_listener is True, "早退路径也要摘掉 response 监听器"

    @patch(f"{_INTERCEPT_MOD}.time.sleep")
    def test_intercept_polling_returns_none_on_plain_timeout(self, mock_sleep):
        """普通超时（页面不在核验页）保持原行为：返回 None，由上层报「API 拦截超时」。"""
        from apps.automation.services.scraper.scrapers.court_document._zxfw_intercept_mixin import ZxfwInterceptMixin

        stub = type("StubScraper", (_StubInterceptScraper, ZxfwInterceptMixin), {})(_IdentityVerifyPage(hits=()))

        assert stub._intercept_api_response_with_navigation(timeout=2000) is None
        assert mock_sleep.call_count == 4, "2s 超时 / 0.5s 一拍 = 4 拍，一拍不多一拍不少"


# ── ZxfwCourtScraper._ensure_browser_context ──────────────────────────


class TestEnsureBrowserContext:
    def test_browser_install_error_becomes_browser_unavailable(self):
        """Chromium 缺失时 create_context 抛 BrowserInstallError：必须转成
        ZXFW_BROWSER_UNAVAILABLE 并保留直连真因，不能让它原样穿出去顶掉上下文。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_BROWSER_UNAVAILABLE,
            CourtDocumentDownloadError,
        )
        from apps.automation.services.scraper.scrapers.court_document.zxfw_scraper import ZxfwCourtScraper
        from apps.core.services.browser import BrowserInstallError

        scraper = ZxfwCourtScraper.__new__(ZxfwCourtScraper)
        scraper.page = None  # type: ignore[assignment]
        scraper.context = None
        scraper.browser_service = MagicMock()
        install_error = BrowserInstallError("boom")
        scraper.browser_service.create_context.side_effect = install_error
        direct_api_error = RuntimeError("api timeout")

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            scraper._ensure_browser_context(direct_api_error)

        exc = exc_info.value
        assert exc.code == ZXFW_BROWSER_UNAVAILABLE
        assert exc.context["direct_api_error"]
        assert "api timeout" in exc.context["direct_api_error"]
        assert exc.__cause__ is install_error
        assert scraper.page is None
        assert scraper.context is None
