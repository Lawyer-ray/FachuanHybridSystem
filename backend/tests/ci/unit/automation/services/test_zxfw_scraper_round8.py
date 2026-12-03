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
_BROWSER_PKG = "apps.core.services.browser"


# ── ZxfwCourtScraper.run ──────────────────────────────────────────────


class TestZxfwCourtScraperRun:
    def _make_scraper(self):
        from apps.automation.services.scraper.scrapers.court_document.zxfw_scraper import ZxfwCourtScraper

        scraper = ZxfwCourtScraper.__new__(ZxfwCourtScraper)
        scraper.task = MagicMock()
        scraper.task.url = "https://zxfw.court.gov.cn/test"
        # 纯 API 模式构造：无浏览器上下文，浏览器服务可按需懒创建
        scraper.browser_service = MagicMock()
        scraper.page = None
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
        scraper.page = None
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
