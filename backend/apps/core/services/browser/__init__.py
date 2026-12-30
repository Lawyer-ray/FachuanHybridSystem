"""浏览器公共服务。

统一管理 Playwright 浏览器生命周期，支持原生 launch 和 CDP 连接两种模式。

快速开始::

    from apps.core.services.browser import create_browser

    # 默认无头模式
    with create_browser() as (page, context):
        page.goto("https://example.com")

    # 使用预定义 Profile
    with create_browser("court_zxfw") as (page, context):
        page.goto("https://zxfw.court.gov.cn")

    # CDP 连接（gsxt、express 等 Profile 自动走 CDP）
    with create_browser("gsxt") as (page, context):
        ...

    # 复用登录态
    with create_browser(session_id="lawyer_zhang") as (page, context):
        ...
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import TYPE_CHECKING, Any

from .anti_detection import AntiDetection, anti_detection
from .capabilities import detect_display_available, get_browser_capabilities
from .chrome_process import is_cdp_ready, kill_chrome, launch_chrome
from .launcher import BrowserInstallError, browser_binary_available, ensure_browser_binary
from .manual_session import BrowserSessionHandle, close_browser_session, create_browser_async_manual
from .profiles import BrowserProfile, get_profile, register_profile
from .service import BrowserService, get_browser_service

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext as AsyncBrowserContext
    from playwright.async_api import Page as AsyncPage
    from playwright.sync_api import BrowserContext, Page

logger = logging.getLogger(__name__)


@contextmanager
def create_browser(  # pragma: no cover
    profile: str | BrowserProfile = "default",
    *,
    session_id: str | None = None,
    **kwargs: Any,
) -> Iterator[tuple[Page, BrowserContext]]:
    """创建浏览器任务。

    自动根据 Profile 配置决定使用原生 launch 还是 CDP 连接。
    任务结束后自动清理所有浏览器资源。

    Args:
        profile: 配置档案名称或实例
        session_id: 非 None 时复用已有的登录态（持久化 user_data_dir）
        **kwargs: 传递给 BrowserProfile 的额外参数覆盖

    Yields:
        (page, context) 元组

    Example::

        with create_browser() as (page, context):
            page.goto("https://example.com")

        with create_browser("court_zxfw") as (page, context):
            page.goto("https://zxfw.court.gov.cn")

        with create_browser(session_id="lawyer_zhang") as (page, context):
            page.goto("https://zxfw.court.gov.cn")  # 已登录
    """
    if isinstance(profile, str):
        profile = get_profile(profile)

    # 应用 kwargs 覆盖
    if kwargs:
        import dataclasses

        profile = dataclasses.replace(profile, **kwargs)

    if profile.is_cdp:
        # CDP 模式需要异步上下文，同步场景不支持
        raise NotImplementedError(
            "CDP 模式请使用 create_browser_async()，"
            "或在异步函数中使用: async with create_browser_async('gsxt') as (page, ctx): ..."
        )

    from .launcher import launch_browser

    with launch_browser(profile, session_id=session_id) as (page, ctx):
        yield page, ctx


@asynccontextmanager
async def _create_persistent_context_async(  # pragma: no cover
    profile: BrowserProfile,
    *,
    session_id: str | None = None,
) -> AsyncIterator[tuple[AsyncPage, AsyncBrowserContext]]:
    """异步启动持久化浏览器上下文（登录态落盘）。

    使用 ``chromium.launch_persistent_context`` 直接返回 BrowserContext，
    Cookie / localStorage / IndexedDB 均保存在 ``user_data_dir`` 里。

    Args:
        profile: 浏览器配置档案
        session_id: 未配置 user_data_dir 时，用它拼出临时会话目录
    """
    import tempfile
    from pathlib import Path

    from playwright.async_api import async_playwright

    from .launcher import ensure_browser_binary_async

    await ensure_browser_binary_async()

    effective_user_data_dir = profile.user_data_dir
    if not effective_user_data_dir and session_id:
        effective_user_data_dir = str(Path(tempfile.gettempdir()) / "fachuan_browser_sessions" / session_id)
    if not effective_user_data_dir:
        raise ValueError("持久化上下文需要 user_data_dir 或 session_id（profile=%s）" % profile.name)

    Path(effective_user_data_dir).mkdir(parents=True, exist_ok=True)
    logger.info(
        "启动持久化浏览器 (profile=%s, headless=%s, user_data_dir=%s)",
        profile.name,
        profile.headless,
        effective_user_data_dir,
    )

    launch_kwargs: dict[str, Any] = {
        "headless": profile.headless,
        "proxy": {"server": profile.proxy} if profile.proxy else None,
        "args": profile.launch_args or None,
    }

    pw = await async_playwright().start()
    try:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=effective_user_data_dir,
            **launch_kwargs,
        )
    except Exception:
        await pw.stop()
        raise

    try:
        context.set_default_timeout(profile.timeout)
        context.set_default_navigation_timeout(profile.navigation_timeout)

        page = context.pages[0] if context.pages else await context.new_page()
        page.on("dialog", lambda d: d.accept())

        await anti_detection.apply_macos_patches_async(page)

        yield page, context
    finally:
        try:
            await context.close()
        except Exception:
            logger.debug("关闭持久化浏览器上下文失败（已忽略）", exc_info=True)
        finally:
            try:
                await pw.stop()
            except Exception:
                logger.debug("停止 Playwright 失败（已忽略）", exc_info=True)


@asynccontextmanager
async def create_browser_async(  # pragma: no cover
    profile: str | BrowserProfile = "default",
    *,
    session_id: str | None = None,
    **kwargs: Any,
) -> AsyncIterator[tuple[AsyncPage, AsyncBrowserContext]]:
    """异步版本：创建浏览器任务。

    支持所有连接模式（原生 launch、CDP、远程连接）。

    Args:
        profile: 配置档案名称或实例
        session_id: 非 None 时复用已有的登录态
        **kwargs: 传递给 BrowserProfile 的额外参数覆盖

    Yields:
        (page, context) 元组

    Example::

        async with create_browser_async("gsxt") as (page, context):
            await page.goto("https://gsxt.gov.cn")
    """
    if isinstance(profile, str):
        profile = get_profile(profile)

    if kwargs:
        import dataclasses

        profile = dataclasses.replace(profile, **kwargs)

    if profile.is_cdp:
        from .cdp_connector import connect_cdp_page

        async with connect_cdp_page(profile, auto_launch=True) as (page, context):
            yield page, context
    elif profile.is_persistent or session_id:
        # 持久化上下文：Cookie / localStorage 落盘，跨进程、跨任务保留登录态。
        # 与同步版 launch_browser 的持久化分支保持同一套语义。
        async with _create_persistent_context_async(profile, session_id=session_id) as (page, context):
            yield page, context
    else:
        # 原生 launch 的异步版本（Playwright）
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import async_playwright

        from .anti_detection import anti_detection
        from .launcher import ensure_browser_binary_async

        await ensure_browser_binary_async()
        pw = await async_playwright().start()
        launched = False
        try:
            browser = await pw.chromium.launch(
                headless=profile.headless,
                proxy={"server": profile.proxy} if profile.proxy else None,
                args=profile.launch_args or None,
            )
            launched = True
        finally:
            if not launched:
                with suppress(PlaywrightError, OSError, RuntimeError, TypeError, ValueError):
                    await pw.stop()

        try:
            context_args = profile.to_context_args()
            if profile.anti_detection:
                anti_opts = anti_detection.get_context_options()
                anti_opts.update(context_args)
                context_args = anti_opts

            context = await browser.new_context(**context_args)
            context.set_default_timeout(profile.timeout)
            context.set_default_navigation_timeout(profile.navigation_timeout)

            page = await context.new_page()
            page.on("dialog", lambda d: d.accept())

            # macOS 补充指纹补丁
            await anti_detection.apply_macos_patches_async(page)
        except Exception:
            # 浏览器已启动但初始化中途失败：回收浏览器与 Playwright driver 再抛出，避免泄漏
            try:
                await browser.close()
            except Exception:
                logger.debug("中途失败时回收浏览器实例失败（已忽略）", exc_info=True)
            with suppress(PlaywrightError, OSError, RuntimeError, TypeError, ValueError):
                await pw.stop()
            raise

        try:
            yield page, context
        finally:
            try:
                await page.close()
            except Exception:
                logger.debug("关闭浏览器页面失败（已忽略）", exc_info=True)
            try:
                await context.close()
            except Exception:
                logger.debug("关闭浏览器上下文失败（已忽略）", exc_info=True)
            try:
                await browser.close()
            except Exception:
                logger.debug("关闭浏览器实例失败（已忽略）", exc_info=True)
            with suppress(PlaywrightError, OSError, RuntimeError, TypeError, ValueError):
                await pw.stop()


__all__ = [
    # 核心 API
    "create_browser",
    "create_browser_async",
    # 浏览器安装（跨平台真探测：包 + Chromium 二进制都在才算可用）
    "BrowserInstallError",
    "ensure_browser_binary",
    "browser_binary_available",
    # 手动生命周期（半自动长驻浏览器）
    "create_browser_async_manual",
    "close_browser_session",
    "BrowserSessionHandle",
    # 配置
    "BrowserProfile",
    "get_profile",
    "register_profile",
    # 服务
    "BrowserService",
    "get_browser_service",
    # Chrome 进程管理
    "launch_chrome",
    "kill_chrome",
    "is_cdp_ready",
    # 反检测
    "AntiDetection",
    "anti_detection",
    # 能力探测
    "detect_display_available",
    "get_browser_capabilities",
]
