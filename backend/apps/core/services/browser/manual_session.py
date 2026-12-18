"""手动生命周期的浏览器会话（非上下文管理器形态）。

适用于「打开浏览器交给用户操作」的半自动场景：会话存活期跨越函数返回，
不能用 async with 提前关闭。调用方持有 :class:`BrowserSessionHandle`，
使命结束（通常是等用户关掉浏览器窗口）后调用 :func:`close_browser_session`
回收，禁止业务代码手写 browser.close() / playwright.stop() 清理逻辑。

浏览器启动行为与 ``create_browser_async()`` 的原生 launch 分支一致
（CloakBrowser + 反检测上下文 + macOS 指纹补丁），仅生命周期管理方式不同，
保证同一 Profile 在全自动 / 半自动两条链路下表现一致。

快速开始::

    from apps.core.services.browser import close_browser_session, create_browser_async_manual

    session = await create_browser_async_manual("jtn")
    try:
        await session.page.goto("https://example.com")
        # ... 把浏览器留给用户操作 ...
        return session  # 长生命周期：不要在这里关闭
    except Exception:
        await close_browser_session(session)
        raise

    # 稍后，等用户关闭浏览器窗口后回收：
    await session.wait_user_closed()
    await close_browser_session(session)
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import shutil
import subprocess
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from . import profiles as browser_profiles
from .anti_detection import anti_detection
from .profiles import BrowserProfile, get_profile

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Page, Playwright

logger = logging.getLogger("apps.core")

# AppKit 不可用（非 macOS / pyobjc 缺失）时的保守回退：
# 1280×800 在几乎所有物理屏幕上完整可见。
_FALLBACK_SCREEN_SIZE = (1280, 800)

# xrandr --current 输出首行形如：
# Screen 0: minimum 8 x 8, current 1920 x 1080, maximum 32767 x 32767
_XRANDR_CURRENT_RE = re.compile(r"current\s+(\d+)\s*x\s*(\d+)")


def _linux_screen_geometry() -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Linux：经 xrandr --current 读主屏尺寸；无 xrandr / 无 X 显示时返回 None。"""
    xrandr = shutil.which("xrandr")
    if xrandr is None:
        return None
    try:
        completed = subprocess.run(
            [xrandr, "--current"],
            timeout=2,
            capture_output=True,
            text=True,
            check=False,
        )
        match = _XRANDR_CURRENT_RE.search(completed.stdout or "")
        if match is None:
            return None
        width, height = int(match.group(1)), int(match.group(2))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        logger.debug("读取 Linux 屏幕几何失败，使用回退尺寸", exc_info=True)
        return None
    if width <= 0 or height <= 0:
        return None
    return (width, height), (width, height)


def _screen_geometry() -> tuple[tuple[int, int], tuple[int, int]]:
    """查询主屏几何，返回 ((整屏宽, 高), (可用窗口宽, 高))，逻辑像素。

    macOS 经 AppKit 读取真实屏幕；visibleFrame 已扣除菜单栏与 Dock，
    是窗口能完整落在屏幕内的上限。Linux 经 xrandr 读当前分辨率（Xvfb / 无显示
    时取不到则回退保守值）。浏览器进程对窗口做真实定位/缩放，
    必须按物理屏幕约束尺寸（页面 JS 里看到的 screen.* 可能是指纹伪装值）。
    """
    if sys.platform.startswith("linux"):
        geometry = _linux_screen_geometry()
        return geometry if geometry is not None else (_FALLBACK_SCREEN_SIZE, _FALLBACK_SCREEN_SIZE)
    try:
        import AppKit

        screen = AppKit.NSScreen.mainScreen()
        frame = screen.frame()
        visible = screen.visibleFrame()
        return (
            (int(frame.size.width), int(frame.size.height)),
            (int(visible.size.width), int(visible.size.height)),
        )
    except Exception:
        logger.debug("读取屏幕几何失败，使用回退尺寸", exc_info=True)
        return _FALLBACK_SCREEN_SIZE, _FALLBACK_SCREEN_SIZE


@dataclasses.dataclass
class BrowserSessionHandle:
    """手动生命周期浏览器会话句柄。

    Attributes:
        profile: 创建会话所用的配置档案。
        browser: Playwright 异步 Browser（CloakBrowser 反检测启动）。
        context: 会话的 BrowserContext。
        page: 会话的首个 Page。
        playwright: 原生 Playwright driver 句柄。create_browser_async_manual
            工厂启动的会话始终携带它，由 close_browser_session 显式 stop；
            None 仅出现在手工构造的句柄中。
    """

    profile: BrowserProfile
    browser: Browser
    context: BrowserContext
    page: Page
    playwright: Playwright | None = None

    def is_connected(self) -> bool:
        """浏览器是否仍连接（未被用户关闭）。"""
        return self.browser.is_connected()

    async def wait_user_closed(self) -> None:
        """等待用户关闭浏览器（无超时）。

        结束信号（任一触发）：浏览器进程断连、context 关闭、**最后一个页面
        被关闭**（含跟踪会话期间新开的页面）。macOS 上点窗口红色关闭按钮只
        关窗口不退进程（app 常驻 Dock），Playwright 的 disconnected 永远不
        触发——必须以页面级关闭为会话结束信号，由调用方 close_browser_session
        回收进程，否则 Chromium 僵尸进程会在 Dock 无限堆积。

        Playwright Python 的 Browser 没有 wait_for_event()（那是 Node API），
        用 asyncio.Event 桥接事件回调。先注册监听再查存活状态，避免
        「注册前已关闭」的竞态挂死。
        """
        closed = asyncio.Event()

        def _finish(*_args: Any) -> None:
            closed.set()

        def _finish_when_no_pages(*_args: Any) -> None:
            # 关掉的是多页中的一个 tab 时 pages 非空，继续等待
            if not self.context.pages:
                closed.set()

        self.browser.on("disconnected", _finish)
        self.context.on("close", _finish)
        self.context.on("page", lambda new_page: new_page.on("close", _finish_when_no_pages))
        for open_page in self.context.pages:
            open_page.on("close", _finish_when_no_pages)

        if self.browser.is_connected() and self.context.pages:
            await closed.wait()


async def create_browser_async_manual(  # pragma: no cover
    profile: str | BrowserProfile = "default",
    **kwargs: Any,
) -> BrowserSessionHandle:
    """创建手动生命周期的异步浏览器会话。

    与 ``create_browser_async()`` 的原生 launch 分支等价，但不接管关闭：
    调用方持有返回的句柄防 GC，在浏览器使命结束（通常由用户关闭窗口）后
    调用 ``close_browser_session()`` 回收。

    Args:
        profile: 配置档案名称或实例（仅支持原生 launch；CDP/远程模式不支持）
        **kwargs: 传递给 BrowserProfile 的额外参数覆盖。未显式传 viewport 时，
            窗口按物理屏幕适配（no_viewport + 屏幕可用区域窗口尺寸），保证
            人机协作时页面完整可见、可滚动；显式传 viewport 则保持固定视口。

    Returns:
        BrowserSessionHandle（含 browser / context / page）

    Example::

        session = await create_browser_async_manual("jtn")
        await session.page.goto("https://ims.jtn.com/")
        # ... 交给用户操作，稍后 close_browser_session(session)
    """
    if isinstance(profile, str):
        profile = get_profile(profile)

    # 半自动会话按定义是「人机协作」：get_profile 的 PLAYWRIGHT_HEADED 全局
    # 开关只应作用于全自动链路；手动会话除非调用方显式传 headless，一律强制
    # 有头——开关为 false 时浏览器不可见，用户无从操作（如所函盖章上传文件）。
    if "headless" not in kwargs:
        kwargs["headless"] = False

    if kwargs:
        profile = dataclasses.replace(profile, **kwargs)

    if profile.is_cdp or profile.is_remote:
        raise NotImplementedError(
            "手动生命周期会话目前仅支持原生 launch 模式；CDP/远程连接请使用 create_browser_async()。"
        )

    # 半自动 = 必须有可见窗口；Linux 无 DISPLAY/WAYLAND_DISPLAY 时 launch 会以
    # 「Missing X server or $DISPLAY」失败，提前给出一条直接说明环境缺失的报错。
    if not profile.headless and browser_profiles._headless_linux_host():
        raise RuntimeError(
            "半自动浏览器需要图形桌面：当前 Linux 无 DISPLAY/WAYLAND_DISPLAY。"
            "请在带桌面环境的机器上运行，或改用全自动 headless 链路。"
        )

    # 人机协作会话的窗口必须完整落在物理屏幕内：Profile 默认视口 1920×1080，
    # 在小屏 Mac 上窗口会被撑出屏幕，视口底部永远不可见、页面也滚不到底。
    # 调用方未显式指定 viewport 时按屏幕适配：窗口 = 屏幕可用区域，
    # 视口跟随窗口（no_viewport），screen 指纹同步用真实屏幕尺寸。
    screen_fit = "viewport" not in kwargs
    launch_kwargs: dict[str, Any] = {}
    screen_size: tuple[int, int] | None = None
    if screen_fit:
        screen_size, (window_width, window_height) = _screen_geometry()
        launch_kwargs["args"] = [f"--window-size={window_width},{window_height}"]

    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import async_playwright

    from .launcher import ensure_browser_binary_async

    await ensure_browser_binary_async()
    logger.info("启动手动生命周期浏览器 (profile=%s, headless=%s)", profile.name, profile.headless)
    pw = await async_playwright().start()
    try:
        browser = await pw.chromium.launch(
            headless=profile.headless,
            proxy={"server": profile.proxy} if profile.proxy else None,
            **launch_kwargs,
        )
    except Exception:
        await pw.stop()
        raise

    context: BrowserContext | None = None
    initialized = False
    try:
        context_args = profile.to_context_args()
        if profile.anti_detection:
            anti_opts = anti_detection.get_context_options()
            anti_opts.update(context_args)
            context_args = anti_opts
        if screen_fit:
            context_args.pop("viewport", None)
            context_args["no_viewport"] = True

        context = await browser.new_context(**context_args)
        context.set_default_timeout(profile.timeout)
        context.set_default_navigation_timeout(profile.navigation_timeout)

        page = await context.new_page()
        page.on("dialog", lambda d: d.accept())

        # macOS 补充指纹补丁（screen_fit 时 screen.* 报真实屏幕而非 1920×1080）
        await anti_detection.apply_macos_patches_async(page, screen_size=screen_size)
        initialized = True
    finally:
        if not initialized:
            # 初始化中途失败：回收已创建的 context/browser 并停止 Playwright driver，避免泄漏
            if context is not None:
                with suppress(PlaywrightError, OSError, RuntimeError, TypeError, ValueError):
                    await context.close()
            with suppress(PlaywrightError, OSError, RuntimeError, TypeError, ValueError):
                await browser.close()
            with suppress(PlaywrightError, OSError, RuntimeError, TypeError, ValueError):
                await pw.stop()

    assert context is not None
    logger.info("手动生命周期浏览器已就绪 (profile=%s)", profile.name)
    return BrowserSessionHandle(profile=profile, browser=browser, context=context, page=page, playwright=pw)


async def close_browser_session(session: BrowserSessionHandle) -> None:
    """回收手动生命周期浏览器会话（尽力而为，不上抛）。

    按 page → context → browser 顺序关闭。create_browser_async_manual 以裸
    Playwright 启动，句柄携带 playwright driver 时显式 stop 回收。
    浏览器已被用户关闭时个别 close 抛错属预期，逐项吞掉并记录。
    """
    errors: list[str] = []
    for name, closeable in (
        ("page", session.page),
        ("context", session.context),
        ("browser", session.browser),
    ):
        try:
            await closeable.close()
        except Exception as e:
            errors.append(f"关闭 {name} 失败: {e}")

    if session.playwright is not None:
        try:
            await session.playwright.stop()
        except Exception as e:
            errors.append(f"停止 Playwright driver 失败: {e}")

    if errors:
        logger.warning("浏览器会话回收警告 (profile=%s): %s", session.profile.name, "; ".join(errors))
    else:
        logger.debug("浏览器会话已回收 (profile=%s)", session.profile.name)
