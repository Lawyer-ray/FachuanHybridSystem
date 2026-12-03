"""Tests for automation.utils.text_utils and automation.checks."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


class TestTextUtilsNormalizeCaseNumber:
    """Cover TextUtils.normalize_case_number branches."""

    def _fn(self):
        from apps.automation.utils.text_utils import TextUtils

        return TextUtils.normalize_case_number

    def test_empty_string(self):
        assert self._fn()("") == ""

    def test_none_input(self):
        assert self._fn()(None) == ""

    def test_standardize_parens(self):
        result = self._fn()("(2025)粤01民初1号")
        assert "（" in result
        assert "）" in result

    def test_square_brackets(self):
        result = self._fn()("[2025]粤01民初1号")
        assert "（" in result
        assert "）" in result

    def test_full_width_parens_passthrough(self):
        result = self._fn()("（2025）粤01民初1号")
        assert result == "（2025）粤01民初1号"

    def test_removes_spaces(self):
        result = self._fn()("（2025）粤 01 民初 1 号")
        assert " " not in result

    def test_removes_full_width_space(self):
        result = self._fn()("（2025）粤　01民初1号")
        assert "　" not in result

    def test_appends_hao(self):
        result = self._fn()("（2025）粤01民初1")
        assert result.endswith("号")

    def test_already_has_hao(self):
        result = self._fn()("（2025）粤01民初1号")
        assert result.endswith("号")
        # Should not double-append
        assert not result.endswith("号号")


class TestTextUtilsCleanText:
    """Cover TextUtils.clean_text branches."""

    def _fn(self):
        from apps.automation.utils.text_utils import TextUtils

        return TextUtils.clean_text

    def test_empty_string(self):
        assert self._fn()("") == ""

    def test_none_input(self):
        assert self._fn()(None) == ""

    def test_removes_control_chars(self):
        text = "hello\x00world\x01test"
        result = self._fn()(text)
        assert "\x00" not in result
        assert "\x01" not in result
        assert "hello" in result

    def test_merges_whitespace(self):
        text = "hello   world\t\ttest\n\nfoo"
        result = self._fn()(text)
        assert result == "hello world test foo"

    def test_strips_leading_trailing(self):
        text = "  hello world  "
        result = self._fn()(text)
        assert result == "hello world"

    def test_normal_text_unchanged(self):
        text = "normal text"
        result = self._fn()(text)
        assert result == "normal text"


class TestTextUtilsExtractCaseNumbers:
    """Cover TextUtils.extract_case_numbers branches."""

    def _fn(self):
        from apps.automation.utils.text_utils import TextUtils

        return TextUtils.extract_case_numbers

    def test_empty_text(self):
        assert self._fn()("") == []

    def test_no_case_numbers(self):
        assert self._fn()("普通文本，没有案号") == []

    def test_single_case_number(self):
        text = "案件（2025）粤01民初12345号"
        result = self._fn()(text)
        assert len(result) >= 1

    def test_dedup_case_numbers(self):
        text = "（2025）粤01民初1号 和 （2025）粤01民初1号"
        result = self._fn()(text)
        assert len(result) == 1

    def test_multiple_case_numbers(self):
        text = "（2025）粤01民初1号（2024）粤01民初2号"
        result = self._fn()(text)
        assert len(result) >= 1

    def test_excludes_date_format(self):
        text = "2025年12月17号"
        result = self._fn()(text)
        # Date patterns should be excluded
        for cn in result:
            assert "年" not in cn


class TestCheckScraperDependencies:
    """Cover check_scraper_dependencies branches."""

    def test_no_errors(self):
        """依赖齐全、**且 Chromium 二进制真存在**时才该零告警。

        2026-12-03 修：本仓把这条检查从「import playwright 成功就算齐」改成了
        **真探测 Chromium 二进制**（8e85f68f2，Windows 上踩过「包在、二进制没装 →
        假阳性放行 → create_context 才炸并把真实 HTTP 失败原因盖掉」）。于是本用例必须把
        探测一起打成 True，否则在没装浏览器的 CI 里必定收到 W002 警告，红的是用例而不是代码。
        """
        from apps.automation.checks import check_scraper_dependencies

        with patch.dict("sys.modules", {"playwright": MagicMock()}):
            with patch("apps.automation.checks.browser_binary_available", return_value=True):
                with patch("apps.automation.checks.settings") as mock_settings:
                    mock_settings.SCRAPER_ENCRYPTION_KEY = "test_key"
                    mock_settings.MEDIA_ROOT = "/tmp/media"
                    result = check_scraper_dependencies(None)
        assert len(result) == 0

    def test_warns_when_chromium_binary_missing(self):
        """包在、二进制不在 → 只给 W002 **警告**（不是 error）：一张网仍可纯 API 下载。

        这条正是上面那条「真探测」的护栏：有人把探测退回成 `import playwright` 时，
        这里会立刻变红。
        """
        from apps.automation.checks import check_scraper_dependencies

        with patch.dict("sys.modules", {"playwright": MagicMock()}):
            with patch("apps.automation.checks.browser_binary_available", return_value=False):
                with patch("apps.automation.checks.settings") as mock_settings:
                    mock_settings.SCRAPER_ENCRYPTION_KEY = "test_key"
                    mock_settings.MEDIA_ROOT = "/tmp/media"
                    result = check_scraper_dependencies(None)

        w002 = [msg for msg in result if getattr(msg, "id", "") == "automation.W002"]
        assert len(w002) == 1
        assert w002[0].level >= 30  # warning 级，不阻断启动
        assert "Chromium" in str(w002[0])

    def test_playwright_not_installed(self):
        """Playwright 包 / 浏览器缺失 → 必须报出这条告警。

        造法 2026-12-03 改：检查已统一走 `browser_binary_available()`（真探测），
        不再看 `sys.modules` 里有没有 playwright——所以「模拟没装」= 把探测打成 False。
        原来的 `patch.dict("sys.modules", {"playwright": None})` 对本函数已无影响，
        且在有 Chromium 的开发机上会**假失败**（探测为真 → 没有任何告警）。
        """
        from apps.automation.checks import check_scraper_dependencies

        with patch("apps.automation.checks.browser_binary_available", return_value=False):
            with patch("apps.automation.checks.settings") as mock_settings:
                mock_settings.SCRAPER_ENCRYPTION_KEY = "test_key"
                mock_settings.MEDIA_ROOT = "/tmp/media"
                result = check_scraper_dependencies(None)
        assert any("Playwright" in str(msg) for msg in result)

    def test_no_encryption_key(self):
        from apps.automation.checks import check_scraper_dependencies

        with patch.dict("sys.modules", {"playwright": MagicMock()}):
            with patch("apps.automation.checks.settings") as mock_settings:
                mock_settings.SCRAPER_ENCRYPTION_KEY = None
                mock_settings.MEDIA_ROOT = "/tmp/media"
                result = check_scraper_dependencies(None)
        assert any("SCRAPER_ENCRYPTION_KEY" in str(msg) for msg in result)

    def test_no_media_root(self):
        from apps.automation.checks import check_scraper_dependencies

        with patch.dict("sys.modules", {"playwright": MagicMock()}):
            with patch("apps.automation.checks.settings") as mock_settings:
                mock_settings.SCRAPER_ENCRYPTION_KEY = "test_key"
                # Remove MEDIA_ROOT attribute
                del mock_settings.MEDIA_ROOT
                result = check_scraper_dependencies(None)
        assert any("MEDIA_ROOT" in str(msg) for msg in result)
