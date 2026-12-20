"""Tests for apps/automation/checks.py — check_scraper_dependencies."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.core.services.browser.launcher import BrowserInstallError, _assert_installed


def _chromium_missing_error() -> BrowserInstallError:
    """复现「Playwright 包在、Chromium 二进制缺失」时 launcher 的**真实**报错文案。

    走生产代码里拼文案的那一步（``_assert_installed`` 收到 ``None`` = Playwright 报不出
    可执行路径），不在测试里另抄一份文案：断言里出现的安装命令就是用户真会看到的那条，
    也不 import playwright、不探测本机。
    """
    with pytest.raises(BrowserInstallError) as install_error:
        _assert_installed(None)
    return install_error.value


class TestCheckScraperDependencies:
    """check_scraper_dependencies 单元测试。

    W002 依据 ``browser_binary_available()`` 真探测（Python 包 + Chromium 二进制都得在），
    所以每个用例都 patch 掉它：只看本用例要证明的分支，不依赖本机是否装了 Chromium。
    """

    def _call(self, app_configs: object | None = None) -> list:
        from apps.automation.checks import check_scraper_dependencies

        return check_scraper_dependencies(app_configs)

    def test_no_errors_when_all_configured(self) -> None:
        """Chromium 可用 + ENCRYPTION_KEY 已设置 + MEDIA_ROOT 存在 => 0 errors。"""
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=True),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    SCRAPER_ENCRYPTION_KEY="secret-key",
                    MEDIA_ROOT="/tmp/media",
                ),
            ),
        ):
            result = self._call()
            assert result == []

    def test_warning_when_browser_binary_unavailable(self) -> None:
        """真探测判定 Chromium 不可用 => W002，且 message 直接带 launcher 的安装命令。"""
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=False),
            patch("apps.automation.checks.ensure_browser_binary", side_effect=_chromium_missing_error()),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    SCRAPER_ENCRYPTION_KEY="key",
                    MEDIA_ROOT="/tmp",
                ),
            ),
        ):
            result = self._call()
            warnings = [m for m in result if m.id == "automation.W002"]
            assert len(warnings) == 1
            assert "playwright install chromium" in warnings[0].msg

    def test_warning_message_includes_expected_binary_path(self) -> None:
        """复检取回的 BrowserInstallError 文案（含期望的二进制路径）必须进 W002 的 message。"""
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=False),
            patch(
                "apps.automation.checks.ensure_browser_binary",
                side_effect=BrowserInstallError("期望位置: /x/chrome.exe"),
            ),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    SCRAPER_ENCRYPTION_KEY="key",
                    MEDIA_ROOT="/tmp",
                ),
            ),
        ):
            result = self._call()
            warnings = [m for m in result if m.id == "automation.W002"]
            assert len(warnings) == 1
            assert "期望位置: /x/chrome.exe" in warnings[0].msg

    def test_warning_when_encryption_key_missing(self) -> None:
        """SCRAPER_ENCRYPTION_KEY 未配置 => 包含 W001 警告。"""
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=True),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    MEDIA_ROOT="/tmp",
                ),
            ),
        ):
            result = self._call()
            ids = [m.id for m in result]
            assert "automation.W001" in ids

    def test_error_when_media_root_missing(self) -> None:
        """MEDIA_ROOT 未配置 => 包含 E002 错误。"""
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=True),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    SCRAPER_ENCRYPTION_KEY="key",
                ),
            ),
        ):
            result = self._call()
            ids = [m.id for m in result]
            assert "automation.E002" in ids

    @pytest.mark.parametrize("media_root", ["", "   ", None])
    def test_error_when_media_root_empty(self, media_root: str | None) -> None:
        """MEDIA_ROOT 为空/空白 => E002。

        Django ``global_settings`` 默认 ``MEDIA_ROOT = ""``，该属性在真实 settings 上恒存在，
        所以「未配置」只能按空值判定，口径与 storage_service 的 ``MEDIA_ROOT_NOT_CONFIGURED`` 一致。
        """
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=True),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    SCRAPER_ENCRYPTION_KEY="key",
                    MEDIA_ROOT=media_root,
                ),
            ),
        ):
            result = self._call()
            ids = [m.id for m in result]
            assert "automation.E002" in ids

    def test_returns_list(self) -> None:
        """返回类型始终是 list。"""
        with (
            patch("apps.automation.checks.browser_binary_available", return_value=True),
            patch(
                "apps.automation.checks.settings",
                SimpleNamespace(
                    SCRAPER_ENCRYPTION_KEY="k",
                    MEDIA_ROOT="/tmp",
                ),
            ),
        ):
            result = self._call()
            assert isinstance(result, list)
