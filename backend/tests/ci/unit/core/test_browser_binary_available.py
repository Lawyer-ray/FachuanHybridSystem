"""``browser_binary_available()`` 真探测契约（``core/services/browser/launcher.py``）。

为什么需要这个函数：``import playwright`` 成功**不代表** Chromium 装过。Windows 上
这种假阳性会让预检放行，随后在 ``create_context`` 才炸，真实的 HTTP 失败原因被
彻底掩盖。所以探测必须落到「包 + Chromium 二进制都在位」。

契约只有一句话：调用方（系统检查、爬虫预检、``checks.py`` W002）只要一个布尔结论，
所以三种已知不可用形态（``BrowserInstallError`` / ``ImportError`` / ``OSError``）
一律返回 False、绝不外抛；warning 日志是排查时唯一的线索，所以这里连它的条数与
正文一起锁住。反过来也要锁：捕获集合就是这三个**具体**类型，不是 ``except Exception``。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.services.browser import launcher

# 三种已知失败面：二进制缺失/初始化失败、包或驱动导入失败、文件系统层故障。
UNAVAILABLE_EXCEPTION_TYPES = [
    pytest.param(launcher.BrowserInstallError, id="browser-install-error"),
    pytest.param(ImportError, id="import-error"),
    pytest.param(OSError, id="os-error"),
]


def _unavailable(exc_type: type[BaseException]) -> BaseException:
    """构造一个带可识别正文的「不可用」异常，正文用于断言它进了日志。"""
    return exc_type(f"{exc_type.__name__}: Playwright Chromium 不可用（测试构造）")


def _rendered_warning(logger_mock: MagicMock) -> str:
    """把 ``logger.warning(...)`` 的调用参数渲染成最终落盘的日志正文。"""
    assert logger_mock.warning.call_count == 1, "每次探测失败必须恰好记一条 warning"
    call = logger_mock.warning.call_args
    args: tuple[Any, ...] = call.args
    message = args[0]
    return message % args[1:] if args[1:] else message


class TestProbeResult:
    """探测结果：在位 → True；已知不可用形态 → False 且不外抛。"""

    def test_binary_present_returns_true(self) -> None:
        with patch.object(
            launcher,
            "ensure_browser_binary",
            return_value="/opt/ms-playwright/chromium-1148/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        ):
            assert launcher.browser_binary_available() is True

    @pytest.mark.parametrize("exc_type", UNAVAILABLE_EXCEPTION_TYPES)
    def test_unavailable_returns_false_without_raising(self, exc_type: type[BaseException]) -> None:
        exc = _unavailable(exc_type)
        with patch.object(launcher, "ensure_browser_binary", side_effect=exc):
            # 直接调用（不包 pytest.raises）：外抛就等于测试红，调用方也拿不到布尔结论
            assert launcher.browser_binary_available() is False

    @pytest.mark.parametrize("exc_type", UNAVAILABLE_EXCEPTION_TYPES)
    def test_unavailable_logs_exactly_one_warning_with_reason(self, exc_type: type[BaseException]) -> None:
        exc = _unavailable(exc_type)
        logger_mock = MagicMock()
        with (
            patch.object(launcher, "ensure_browser_binary", side_effect=exc),
            patch.object(launcher, "logger", logger_mock),
        ):
            assert launcher.browser_binary_available() is False

        assert str(exc) in _rendered_warning(logger_mock)

    def test_available_path_logs_no_warning(self) -> None:
        logger_mock = MagicMock()
        with (
            patch.object(launcher, "ensure_browser_binary", return_value="/fake/chromium"),
            patch.object(launcher, "logger", logger_mock),
        ):
            assert launcher.browser_binary_available() is True

        logger_mock.warning.assert_not_called()

    def test_unexpected_exception_type_propagates(self) -> None:
        """捕获集合是三个具体类型，未登记的错误必须外抛而不是被吞成 False。

        否则「探测失败」和「探测代码自己有 bug」在调用方看来完全一样，
        真实的崩溃原因会被一个恒 False 的预检掩盖。
        """
        with patch.object(launcher, "ensure_browser_binary", side_effect=ValueError("驱动代码写错了")):
            with pytest.raises(ValueError, match="驱动代码写错了"):
                launcher.browser_binary_available()


class TestPackageExport:
    """``apps.core.services.browser`` 的再导出必须还是同一个对象。"""

    def test_package_reexports_launcher_function(self) -> None:
        from apps.core.services import browser as browser_package

        assert browser_package.browser_binary_available is launcher.browser_binary_available
        assert "browser_binary_available" in browser_package.__all__
