"""core/browser 模块单元测试。"""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.core.services.browser.profiles import BrowserProfile, get_profile, register_profile


def _make_manual_handle(
    connected: bool = True,
    close_raises: bool = False,
    fire_events_on_register: bool = True,
) -> BrowserSessionHandle:
    from apps.core.services.browser import BrowserSessionHandle

    browser = MagicMock()
    browser.is_connected.return_value = connected
    if fire_events_on_register:
        # 注册即触发，模拟"用户随后关闭浏览器"让 wait_user_closed 立即返回
        browser.on = MagicMock(side_effect=lambda _evt, handler: handler(browser))
    else:
        browser.on = MagicMock()
    browser.close = AsyncMock(side_effect=RuntimeError("boom") if close_raises else None)
    context = MagicMock()
    context.close = AsyncMock(side_effect=RuntimeError("boom") if close_raises else None)
    page = MagicMock()
    page.close = AsyncMock(side_effect=RuntimeError("boom") if close_raises else None)
    return BrowserSessionHandle(
        profile=BrowserProfile(name="jtn", headless=False),
        browser=browser,
        context=context,
        page=page,
    )


class TestBrowserProfile:
    """BrowserProfile 配置测试。"""

    def test_default_profile(self) -> None:
        p = BrowserProfile(name="test")
        assert p.name == "test"
        assert p.browser_type == "chromium"
        assert p.headless is True
        assert p.slow_mo == 0
        assert p.viewport == {"width": 1920, "height": 1080}
        assert p.anti_detection is True
        assert p.is_cdp is False
        assert p.is_remote is False
        assert p.is_persistent is False

    def test_cdp_profile(self) -> None:
        p = BrowserProfile(name="cdp_test", cdp_url="http://localhost:9222")
        assert p.is_cdp is True
        assert p.is_remote is False

    def test_remote_profile(self) -> None:
        p = BrowserProfile(name="remote", remote_url="ws://remote:3000")
        assert p.is_remote is True

    def test_persistent_profile(self) -> None:
        p = BrowserProfile(name="persist", user_data_dir="/tmp/chrome_data")
        assert p.is_persistent is True

    def test_to_launch_args(self) -> None:
        p = BrowserProfile(name="test", headless=False, slow_mo=500)
        args = p.to_launch_args()
        assert args["headless"] is False
        assert args["slow_mo"] == 500
        # 反检测由 anti_detection 注入，不依赖 Chrome 启动参数
        assert "args" not in args or "--no-sandbox" not in args.get("args", [])

    def test_to_launch_args_with_proxy(self) -> None:
        p = BrowserProfile(name="test", proxy="http://proxy:8080")
        args = p.to_launch_args()
        assert args["proxy"] == {"server": "http://proxy:8080"}

    def test_to_context_args(self) -> None:
        p = BrowserProfile(name="test", user_agent="CustomAgent/1.0")
        args = p.to_context_args()
        assert args["viewport"] == {"width": 1920, "height": 1080}
        assert args["user_agent"] == "CustomAgent/1.0"

    def test_from_env(self) -> None:
        with patch.dict(
            os.environ,
            {
                "BROWSER_TEST_HEADLESS": "false",
                "BROWSER_TEST_SLOW_MO": "300",
                "BROWSER_TEST_CDP_URL": "http://localhost:9222",
            },
        ):
            p = BrowserProfile.from_env("test")
            assert p.headless is False
            assert p.slow_mo == 300
            assert p.cdp_url == "http://localhost:9222"

    def test_from_env_defaults(self) -> None:
        # 清除可能存在的环境变量
        env_keys = [k for k in os.environ if k.startswith("BROWSER_MYTEST_")]
        with patch.dict(os.environ, dict.fromkeys(env_keys, ""), clear=False):
            p = BrowserProfile.from_env("mytest")
            assert p.headless is True
            assert p.slow_mo == 0
            assert p.cdp_url is None


class TestGetProfile:
    """get_profile 测试。"""

    @pytest.mark.django_db
    def test_get_default(self) -> None:
        p = get_profile("default")
        assert p.name == "default"
        assert p.headless is True

    def test_get_predefined(self) -> None:
        p = get_profile("gsxt")
        assert p.name == "gsxt"
        assert p.cdp_url == "http://localhost:9222"

    @pytest.mark.django_db
    def test_get_unknown_fallback(self) -> None:
        p = get_profile("nonexistent")
        assert p.name == "default"

    def test_env_override(self) -> None:
        with (
            patch.dict(os.environ, {"BROWSER_CUSTOM_HEADLESS": "false"}),
            patch("apps.core.services.browser.profiles._apply_headless_override", lambda p: p),
        ):
            p = get_profile("custom")
            assert p.headless is False


class TestRegisterProfile:
    """register_profile 测试。"""

    @pytest.mark.django_db
    def test_register_and_get(self) -> None:
        custom = BrowserProfile(name="my_custom", headless=False, slow_mo=100)
        register_profile(custom)
        # get_profile 会用 SystemConfig PLAYWRIGHT_HEADED 覆盖 headless，而该配置的
        # 读取结果经 Redis 缓存在进程间/测试间泄漏（数据库事务回滚不会清缓存），
        # 使断言随运行顺序波动。按本文件既有做法屏蔽覆盖，只验证注册/查找语义。
        with patch("apps.core.services.browser.profiles._apply_headless_override", lambda p: p):
            p = get_profile("my_custom")
        assert p.name == "my_custom"
        assert p.headless is False
        assert p.slow_mo == 100


class TestChromeProcess:
    """chrome_process 工具测试。"""

    def test_is_cdp_ready_false(self) -> None:
        # 先拿一个刚释放的空闲端口而不是写死 19999：19999 是 netdata 默认端口，
        # 装了 netdata 的开发机（本仓作者机器就是）上会返回 True → 假红。
        import socket

        from apps.core.services.browser.chrome_process import is_cdp_ready

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            unused_port = sock.getsockname()[1]
        assert is_cdp_ready(port=unused_port) is False


class TestChromeProcessLaunchArgs:
    """launch_chrome 启动参数加固：root 补 --no-sandbox、Linux 无显示补 --headless=new。"""

    def _launch_cmd(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, *, euid: int, system: str, display: str | None
    ) -> list[str]:
        from apps.core.services.browser import chrome_process

        monkeypatch.setattr("platform.system", lambda: system)
        monkeypatch.setattr(chrome_process.os, "geteuid", lambda: euid, raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        if display is None:
            monkeypatch.delenv("DISPLAY", raising=False)
        else:
            monkeypatch.setenv("DISPLAY", display)

        captured: dict[str, list[str]] = {}
        process = MagicMock()
        process.pid = 4321

        def _fake_popen(cmd: list[str], **_kwargs: Any) -> MagicMock:
            captured["cmd"] = list(cmd)
            return process

        monkeypatch.setattr(chrome_process.subprocess, "Popen", _fake_popen)
        monkeypatch.setattr(chrome_process, "is_cdp_ready", lambda port=9222: True)
        monkeypatch.setattr(chrome_process.time, "sleep", lambda _seconds: None)
        chrome_process.launch_chrome(port=19999, user_data_dir=tmp_path, chrome_path="/usr/bin/google-chrome")
        return captured["cmd"]

    def test_root_on_linux_without_display(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        """root + 无 DISPLAY/WAYLAND_DISPLAY（systemd 场景）：两个加固参数都要出现。"""
        cmd = self._launch_cmd(monkeypatch, tmp_path, euid=0, system="Linux", display=None)
        assert "--no-sandbox" in cmd
        assert "--headless=new" in cmd

    def test_root_with_display_keeps_headed(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        """有 DISPLAY 就不该强加 headless，但 root 仍要关沙箱。"""
        cmd = self._launch_cmd(monkeypatch, tmp_path, euid=0, system="Linux", display=":0")
        assert "--no-sandbox" in cmd
        assert "--headless=new" not in cmd

    def test_non_root_keeps_sandbox(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        """普通用户不关沙箱（sandbox 是安全边界，只在 root 下不可用）。"""
        cmd = self._launch_cmd(monkeypatch, tmp_path, euid=1000, system="Linux", display=":0")
        assert "--no-sandbox" not in cmd

    def test_darwin_without_display_not_forced_headless(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        """macOS 有窗口系统，没有 DISPLAY 也不该被塞 --headless=new。"""
        cmd = self._launch_cmd(monkeypatch, tmp_path, euid=501, system="Darwin", display=None)
        assert "--headless=new" not in cmd

    def test_missing_chrome_error_mentions_install_hint(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        """Chrome 不存在：报错要带安装提示，不只是一行路径。"""
        from apps.core.services.browser import chrome_process

        def _boom(cmd: list[str], **_kwargs: Any) -> Any:
            raise FileNotFoundError(cmd[0])

        monkeypatch.setattr(chrome_process.subprocess, "Popen", _boom)
        with pytest.raises(RuntimeError) as ei:
            chrome_process.launch_chrome(port=19999, user_data_dir=tmp_path, chrome_path="/usr/bin/google-chrome")
        assert "google-chrome-stable" in str(ei.value)


class TestJtnProfile:
    """jtn 预定义 Profile（OA 半自动页面专用）测试。"""

    def test_jtn_profile_registered_headed(self) -> None:
        # 屏蔽 SystemConfig PLAYWRIGHT_HEADED 覆盖，避免 Redis 缓存在测试间泄漏导致断言波动
        with patch("apps.core.services.browser.profiles._apply_headless_override", lambda p: p):
            p = get_profile("jtn")
        assert p.name == "jtn"
        assert p.headless is False  # 半自动浏览器必须可见
        assert p.is_cdp is False
        assert p.timeout == 60_000
        assert p.navigation_timeout == 60_000


class TestManualSession:
    """手动生命周期浏览器会话（create_browser_async_manual）测试。"""

    @pytest.mark.asyncio
    async def test_rejects_cdp_profile_without_launch(self) -> None:
        from apps.core.services.browser import create_browser_async_manual

        cdp_profile = BrowserProfile(name="cdp_manual", cdp_url="http://localhost:9222")
        with patch("apps.core.services.browser.launcher.ensure_browser_binary") as ensure_mock:
            with pytest.raises(NotImplementedError, match="create_browser_async"):
                await create_browser_async_manual(cdp_profile)
        ensure_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_rejects_remote_profile(self) -> None:
        from apps.core.services.browser import create_browser_async_manual

        remote = BrowserProfile(name="remote_manual", remote_url="ws://remote:3000")
        with pytest.raises(NotImplementedError):
            await create_browser_async_manual(remote)

    @pytest.mark.asyncio
    async def test_headed_session_rejects_linux_without_display(self) -> None:
        """半自动会话需要 headed；Linux 无 DISPLAY/WAYLAND_DISPLAY 时给清晰 RuntimeError。"""
        from apps.core.services.browser import create_browser_async_manual, manual_session

        profile = BrowserProfile(name="jtn_no_display", headless=False)
        with (
            patch.object(manual_session.sys, "platform", "linux"),
            patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}),
            pytest.raises(RuntimeError, match="半自动浏览器需要图形桌面"),
        ):
            await create_browser_async_manual(profile)

    @pytest.mark.asyncio
    async def test_launch_returns_handle(self) -> None:
        from apps.core.services.browser import BrowserSessionHandle, create_browser_async_manual

        browser = MagicMock()
        context = MagicMock()
        page = MagicMock()
        page.add_init_script = AsyncMock()
        browser.new_context = AsyncMock(return_value=context)
        context.new_page = AsyncMock(return_value=page)

        profile = BrowserProfile(name="manual_test", headless=True, anti_detection=True)
        with (
            patch(
                "apps.core.services.browser.launcher.ensure_browser_binary_async",
                new=AsyncMock(return_value="/bin/chrome"),
            ),
            patch("playwright.async_api.async_playwright") as pw_mock,
            patch(
                "apps.core.services.browser.manual_session._screen_geometry",
                return_value=((1920, 1080), (1920, 1040)),
            ),
            # 不依赖跑测机器的 DISPLAY：本用例验证 launch 参数，不验证桌面守卫
            patch("apps.core.services.browser.profiles._headless_linux_host", return_value=False),
        ):
            pw = MagicMock()
            pw.chromium.launch = AsyncMock(return_value=browser)
            pw_mock.return_value.start = AsyncMock(return_value=pw)
            handle = await create_browser_async_manual(profile)

        assert isinstance(handle, BrowserSessionHandle)
        assert handle.browser is browser
        assert handle.context is context
        assert handle.page is page
        # 手动会话强制有头（半自动=人机协作），profile 的 headless=True 被豁免覆盖
        # 屏幕适配：窗口显式指定为屏幕可用区域（1920×1040）
        pw.chromium.launch.assert_awaited_once_with(headless=False, proxy=None, args=["--window-size=1920,1040"])
        # 反检测上下文参数合并进 new_context；屏幕适配时视口跟随窗口（no_viewport）
        _, kwargs = browser.new_context.await_args
        assert kwargs["locale"] == "zh-CN"
        assert kwargs["timezone_id"] == "Asia/Shanghai"
        assert kwargs["no_viewport"] is True
        assert "viewport" not in kwargs
        context.set_default_timeout.assert_called_once_with(profile.timeout)
        context.set_default_navigation_timeout.assert_called_once_with(profile.navigation_timeout)
        page.on.assert_called_once()  # dialog 自动接受

    @pytest.mark.asyncio
    async def test_explicit_viewport_skips_screen_fit(self) -> None:
        """显式传 viewport 时保持固定视口语义，不做屏幕适配。"""
        from apps.core.services.browser import create_browser_async_manual

        browser = MagicMock()
        context = MagicMock()
        page = MagicMock()
        page.add_init_script = AsyncMock()
        browser.new_context = AsyncMock(return_value=context)
        context.new_page = AsyncMock(return_value=page)

        profile = BrowserProfile(name="manual_fixed", headless=True, anti_detection=False)
        with (
            patch(
                "apps.core.services.browser.launcher.ensure_browser_binary_async",
                new=AsyncMock(return_value="/bin/chrome"),
            ),
            patch("playwright.async_api.async_playwright") as pw_mock,
            patch("apps.core.services.browser.profiles._headless_linux_host", return_value=False),
        ):
            pw = MagicMock()
            pw.chromium.launch = AsyncMock(return_value=browser)
            pw_mock.return_value.start = AsyncMock(return_value=pw)
            await create_browser_async_manual(profile, viewport={"width": 800, "height": 600})

        # 未做屏幕适配：无窗口尺寸参数，保持调用方指定的固定视口
        pw.chromium.launch.assert_awaited_once_with(headless=False, proxy=None)
        _, kwargs = browser.new_context.await_args
        assert kwargs["viewport"] == {"width": 800, "height": 600}
        assert "no_viewport" not in kwargs

    @pytest.mark.asyncio
    async def test_close_browser_session_closes_in_order(self) -> None:
        from apps.core.services.browser import BrowserSessionHandle, close_browser_session

        session = _make_manual_handle()
        await close_browser_session(session)

        session.page.close.assert_awaited_once()
        session.context.close.assert_awaited_once()
        session.browser.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_close_browser_session_best_effort_never_raises(self) -> None:
        from apps.core.services.browser import close_browser_session

        session = _make_manual_handle(close_raises=True)
        await close_browser_session(session)  # 不应抛

        session.page.close.assert_awaited_once()
        session.browser.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_close_browser_session_stops_raw_playwright_driver(self) -> None:
        from apps.core.services.browser import BrowserSessionHandle, close_browser_session

        session = _make_manual_handle()
        playwright = MagicMock()
        playwright.stop = AsyncMock()
        session.playwright = playwright

        await close_browser_session(session)

        playwright.stop.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_handle_helpers_delegate_to_browser(self) -> None:
        session = _make_manual_handle(connected=False)
        assert session.is_connected() is False

    @pytest.mark.asyncio
    async def test_wait_user_closed_blocks_until_close_event(self) -> None:
        """连接中的浏览器：wait_user_closed 挂起直到 close 事件触发，不提前返回。"""
        import asyncio

        session = _make_manual_handle(connected=True, fire_events_on_register=False)
        task = asyncio.create_task(session.wait_user_closed())
        await asyncio.sleep(0)  # 让协程跑到 await closed.wait()
        assert not task.done()

        handlers = {c.args[0]: c.args[1] for c in session.browser.on.call_args_list}
        assert "disconnected" in handlers
        handlers["disconnected"](session.browser)  # 模拟用户关闭窗口

        await asyncio.wait_for(task, timeout=1)

    @pytest.mark.asyncio
    async def test_wait_user_closed_skips_when_disconnected(self) -> None:
        session = _make_manual_handle(connected=False, fire_events_on_register=False)
        await session.wait_user_closed()  # 不应挂死
        # 已断开时仍先注册监听（防竞态），但不进入等待
        session.browser.on.assert_called_once()
        assert session.browser.on.call_args.args[0] == "disconnected"

    @pytest.mark.asyncio
    async def test_wait_user_closed_fires_when_last_page_closed(self) -> None:
        """macOS 关窗不退进程：最后一个页面被关闭必须触发会话结束信号。"""
        import asyncio

        session = _make_manual_handle(connected=True, fire_events_on_register=False)
        pages: list[Any] = [session.page]
        session.context.pages = pages
        handlers: dict[str, Any] = {}

        def _capture(prefix: str) -> Any:
            return lambda evt, cb: handlers.__setitem__(f"{prefix}:{evt}", cb)

        session.context.on = _capture("context")
        session.page.on = _capture("page")

        task = asyncio.create_task(session.wait_user_closed())
        await asyncio.sleep(0)
        assert not task.done()

        # 用户点红色关闭按钮：page close → context.pages 清空 → 会话结束
        pages.clear()
        handlers["page:close"](session.page)
        await asyncio.wait_for(task, timeout=1)

        # 会话期间新开的页面同样被跟踪（context.on("page") 注册 close 监听）
        new_page = MagicMock()
        handlers["context:page"](new_page)
        new_page.on.assert_called_once()
        assert new_page.on.call_args.args[0] == "close"

    @pytest.mark.asyncio
    async def test_wait_user_closed_keeps_waiting_while_tabs_remain(self) -> None:
        """多 tab 场景：只关其中一个 tab 不结束会话，关尽才结束。"""
        import asyncio

        session = _make_manual_handle(connected=True, fire_events_on_register=False)
        tab1, tab2 = MagicMock(), MagicMock()
        pages: list[Any] = [tab1, tab2]
        session.context.pages = pages
        close_handlers: dict[Any, Any] = {}

        def _capture_page(page: Any) -> Any:
            def _on(evt: str, cb: Any) -> None:
                if evt == "close":
                    close_handlers[page] = cb

            return _on

        tab1.on = _capture_page(tab1)
        tab2.on = _capture_page(tab2)
        session.context.on = MagicMock()

        task = asyncio.create_task(session.wait_user_closed())
        await asyncio.sleep(0)
        assert not task.done()

        pages.remove(tab1)  # 关掉第一个 tab，另一个还开着
        close_handlers[tab1](tab1)
        await asyncio.sleep(0)
        assert not task.done()

        pages.clear()  # 最后一个 tab 也关闭 → 会话结束
        close_handlers[tab2](tab2)
        await asyncio.wait_for(task, timeout=1)

    @pytest.mark.asyncio
    async def test_wait_user_closed_returns_when_no_pages_remain(self) -> None:
        """页面已全部关闭（注册前就关尽）时立即返回，不挂死。"""
        import time

        session = _make_manual_handle(connected=True, fire_events_on_register=False)
        session.context.pages = []
        started = time.monotonic()
        result = await asyncio.wait_for(session.wait_user_closed(), timeout=1)
        assert result is None
        assert time.monotonic() - started < 1  # 立即返回，而非等到超时


class TestAntiDetection:
    """AntiDetection 测试。"""

    def test_random_user_agent(self) -> None:
        """UA 由 anti_detection 上下文参数统一处理，get_random_user_agent 保留兼容但返回空。"""
        from apps.core.services.browser.anti_detection import AntiDetection

        ad = AntiDetection()
        ua = ad.get_random_user_agent()
        assert isinstance(ua, str)

    def test_get_context_options(self) -> None:
        from apps.core.services.browser.anti_detection import AntiDetection

        ad = AntiDetection()
        opts = ad.get_context_options()
        assert "viewport" in opts
        assert "locale" in opts
        assert opts["locale"] == "zh-CN"
        assert "timezone_id" in opts

    def test_fingerprint_js_default_screen_spoof(self) -> None:
        """默认指纹 JS 伪装 1920×1080（与固定视口配套），无占位符残留。"""
        from apps.core.services.browser.anti_detection import AntiDetection

        js = AntiDetection()._fingerprint_js()
        assert "get: () => 1920" in js
        assert "get: () => 1080" in js
        assert "__SCREEN_WIDTH__" not in js
        assert "__SCREEN_HEIGHT__" not in js

    def test_fingerprint_js_screen_override_uses_real_screen(self) -> None:
        """传入真实屏幕尺寸时，screen 伪装切换为真实值（半自动屏幕适配路径）。"""
        from apps.core.services.browser.anti_detection import AntiDetection

        js = AntiDetection()._fingerprint_js((1800, 1169))
        assert "get: () => 1800" in js
        assert "get: () => 1169" in js
        assert "get: () => 1920" not in js
        assert "get: () => 1080" not in js


class TestScreenGeometry:
    """_screen_geometry 屏幕几何查询测试。"""

    def test_fallback_when_appkit_unavailable(self) -> None:
        """AppKit 不可用（非 macOS）时回退 1280×800 保守值。"""
        import sys

        from apps.core.services.browser import manual_session

        with (
            patch.dict(sys.modules, {"AppKit": None}),
            patch.object(manual_session.sys, "platform", "darwin"),
        ):
            screen_size, window_size = manual_session._screen_geometry()
        assert screen_size == (1280, 800)
        assert window_size == (1280, 800)

    def test_linux_parses_xrandr_current(self) -> None:
        """Linux：从 xrandr --current 解析当前分辨率作为整屏与窗口可用尺寸。"""
        from apps.core.services.browser import manual_session

        xrandr_out = MagicMock(stdout="Screen 0: minimum 8 x 8, current 1600 x 900, maximum 32767 x 32767\n")
        with (
            patch.object(manual_session.sys, "platform", "linux"),
            patch.object(manual_session.shutil, "which", return_value="/usr/bin/xrandr"),
            patch.object(manual_session.subprocess, "run", return_value=xrandr_out) as run_mock,
        ):
            geometry = manual_session._screen_geometry()
        assert geometry == ((1600, 900), (1600, 900))
        assert run_mock.call_args.args[0] == ["/usr/bin/xrandr", "--current"]

    def test_linux_falls_back_when_xrandr_missing(self) -> None:
        """Linux 无 xrandr（精简容器/无桌面）：回退 1280×800。"""
        from apps.core.services.browser import manual_session

        with (
            patch.object(manual_session.sys, "platform", "linux"),
            patch.object(manual_session.shutil, "which", return_value=None),
        ):
            assert manual_session._screen_geometry() == ((1280, 800), (1280, 800))

    def test_linux_falls_back_when_xrandr_times_out(self) -> None:
        from apps.core.services.browser import manual_session

        with (
            patch.object(manual_session.sys, "platform", "linux"),
            patch.object(manual_session.shutil, "which", return_value="/usr/bin/xrandr"),
            patch.object(
                manual_session.subprocess,
                "run",
                side_effect=manual_session.subprocess.TimeoutExpired(cmd="xrandr", timeout=2),
            ),
        ):
            assert manual_session._screen_geometry() == ((1280, 800), (1280, 800))

    def test_linux_falls_back_when_output_unparsable(self) -> None:
        from apps.core.services.browser import manual_session

        with (
            patch.object(manual_session.sys, "platform", "linux"),
            patch.object(manual_session.shutil, "which", return_value="/usr/bin/xrandr"),
            patch.object(manual_session.subprocess, "run", return_value=MagicMock(stdout="Can't open display\n")),
        ):
            assert manual_session._screen_geometry() == ((1280, 800), (1280, 800))

    def test_appkit_visible_frame_bounded_by_screen(self) -> None:
        """真实环境（macOS）：窗口可用区域不得大于整屏。"""
        from apps.core.services.browser.manual_session import _screen_geometry

        (screen_w, screen_h), (window_w, window_h) = _screen_geometry()
        assert 0 < window_w <= screen_w
        assert 0 < window_h <= screen_h


def _fake_service_browser(*, connected: bool = True) -> MagicMock:
    browser = MagicMock()
    browser.is_connected.return_value = connected
    return browser


class TestBrowserServiceInstanceCache:
    """BrowserService 并发安全（缓存键含线程 id + 断连重建）测试。"""

    def test_same_thread_reuses_launched_browser(self) -> None:
        from apps.core.services.browser.service import BrowserService

        BrowserService.reset()
        browser = _fake_service_browser()
        profile = BrowserProfile(name="svc_cache", headless=True)
        try:
            with (
                patch("apps.core.services.browser.launcher.ensure_browser_binary", return_value="/bin/chrome"),
                patch("apps.core.services.browser.launcher.launch_browser_instance", return_value=browser) as launch,
            ):
                svc = BrowserService()
                assert svc._get_or_create_browser(profile)[1] is browser
                assert svc._get_or_create_browser(profile)[1] is browser
            launch.assert_called_once()
        finally:
            BrowserService.reset()

    def test_disconnected_browser_is_rebuilt(self) -> None:
        from apps.core.services.browser.service import BrowserService

        BrowserService.reset()
        stale = _fake_service_browser(connected=False)
        fresh = _fake_service_browser(connected=True)
        profile = BrowserProfile(name="svc_rebuild", headless=True)
        try:
            with (
                patch("apps.core.services.browser.launcher.ensure_browser_binary", return_value="/bin/chrome"),
                patch(
                    "apps.core.services.browser.launcher.launch_browser_instance",
                    side_effect=[stale, fresh],
                ) as launch,
            ):
                svc = BrowserService()
                assert svc._get_or_create_browser(profile)[1] is stale
                assert svc._get_or_create_browser(profile)[1] is fresh
                assert svc._get_or_create_browser(profile)[1] is fresh
            assert launch.call_count == 2
        finally:
            BrowserService.reset()

    def test_browser_without_is_connected_is_reused(self) -> None:
        from apps.core.services.browser.service import BrowserService

        BrowserService.reset()
        browser = object()  # 无 is_connected 属性：按可用处理，不重建
        profile = BrowserProfile(name="svc_plain", headless=True)
        try:
            with (
                patch("apps.core.services.browser.launcher.ensure_browser_binary", return_value="/bin/chrome"),
                patch("apps.core.services.browser.launcher.launch_browser_instance", return_value=browser) as launch,
            ):
                svc = BrowserService()
                assert svc._get_or_create_browser(profile)[1] is browser
                assert svc._get_or_create_browser(profile)[1] is browser
            launch.assert_called_once()
        finally:
            BrowserService.reset()

    def test_each_thread_gets_its_own_browser(self) -> None:
        """同步 Playwright 对象绑定线程：不同线程各自持有一个实例，不能复用。"""
        from apps.core.services.browser.service import BrowserService

        BrowserService.reset()
        profile = BrowserProfile(name="svc_threads", headless=True)
        created: list[Any] = []
        results: dict[int, Any] = {}

        def _launch(_profile: BrowserProfile) -> MagicMock:
            browser = _fake_service_browser()
            created.append(browser)
            return browser

        # 两个线程必须同时活着：一个先退出时 CPython 会回收它的 ident，后起的线程
        # 可能拿到同一个 ident → 命中前者的缓存键 → created 只有 2（CI 实测偶发 2 == 3）。
        barrier = threading.Barrier(2)

        def _worker(tag: int) -> None:
            barrier.wait(timeout=5)
            results[tag] = service._get_or_create_browser(profile)[1]

        try:
            with (
                patch("apps.core.services.browser.launcher.ensure_browser_binary", return_value="/bin/chrome"),
                patch("apps.core.services.browser.launcher.launch_browser_instance", side_effect=_launch),
            ):
                service = BrowserService()
                threads = [threading.Thread(target=_worker, args=(i,)) for i in range(2)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                # 主线程再取一次：与两个工作线程的实例都不同
                results[99] = service._get_or_create_browser(profile)[1]

            assert len(created) == 3
            assert results[0] is not results[1]
            assert results[0] is not results[99]
            assert results[1] is not results[99]
        finally:
            BrowserService.reset()

    def test_close_by_profile_covers_all_threads(self) -> None:
        from apps.core.services.browser.service import BrowserService

        BrowserService.reset()
        profile = BrowserProfile(name="svc_close", headless=True)
        created: list[Any] = []

        def _launch(_profile: BrowserProfile) -> MagicMock:
            browser = _fake_service_browser()
            created.append(browser)
            return browser

        try:
            with (
                patch("apps.core.services.browser.launcher.ensure_browser_binary", return_value="/bin/chrome"),
                patch("apps.core.services.browser.launcher.launch_browser_instance", side_effect=_launch),
            ):
                service = BrowserService()
                # 两线程必须同时在飞：顺序起停时 CPython 可能复用已退出线程的 ident，
                # 后一个线程撞上同一缓存键 → created 只有 1（CI 实测偶发 1 == 2）。
                barrier = threading.Barrier(2)

                def _worker() -> None:
                    barrier.wait(timeout=5)
                    service._get_or_create_browser(profile)

                threads = [threading.Thread(target=_worker) for _ in range(2)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                assert len(created) == 2

                service.close(profile.name)

            assert service._browsers == {}
            for browser in created:
                browser.close.assert_called_once()
        finally:
            BrowserService.reset()


class TestModuleImports:
    """模块导入测试。"""

    def test_import_create_browser(self) -> None:
        from apps.core.services.browser import create_browser

        assert callable(create_browser)

    def test_import_create_browser_async(self) -> None:
        from apps.core.services.browser import create_browser_async

        assert callable(create_browser_async)

    def test_import_browser_profile(self) -> None:
        from apps.core.services.browser import BrowserProfile

        assert BrowserProfile is not None

    def test_import_chrome_process(self) -> None:
        from apps.core.services.browser import is_cdp_ready, kill_chrome, launch_chrome

        assert callable(launch_chrome)
        assert callable(kill_chrome)
        assert callable(is_cdp_ready)


class TestEnsureBrowserBinary:
    """ensure_browser_binary 智能报错封装测试（原生 Playwright）。"""

    def test_returns_binary_path_when_ready(self) -> None:
        from apps.core.services.browser.launcher import ensure_browser_binary

        with patch("pathlib.Path.exists", return_value=True), patch("pathlib.Path.is_file", return_value=True):
            path = ensure_browser_binary()
        assert path  # 真实 Chromium 路径
        assert "chrom" in path.lower() or "Chrome" in path

    def test_missing_binary_gives_install_hint(self) -> None:
        """浏览器没装：给出一条能直接照做的安装命令，不扯 license。"""
        from apps.core.services.browser.launcher import BrowserInstallError, ensure_browser_binary

        with patch("pathlib.Path.exists", return_value=False):
            with pytest.raises(BrowserInstallError) as ei:
                ensure_browser_binary()
        msg = str(ei.value)
        assert "playwright install chromium" in msg
        assert "未安装" in msg
        assert "license" not in msg.lower()

    def test_playwright_init_failure_preserves_message(self) -> None:
        from apps.core.services.browser.launcher import BrowserInstallError, ensure_browser_binary

        with patch("playwright.sync_api.sync_playwright", side_effect=RuntimeError("driver crashed")):
            with pytest.raises(BrowserInstallError) as ei:
                ensure_browser_binary()
        assert "driver crashed" in str(ei.value)
