"""浏览器服务单例。

进程级生命周期管理，支持多 Profile 的浏览器实例复用。
适用于高频任务场景，避免每次任务都启动/关闭浏览器。
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any, cast

from .profiles import BrowserProfile, get_profile

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

logger = logging.getLogger("apps.core")

# 保护 _browsers 的读写与 close：同步 Playwright 对象跨线程使用会崩，
# 而 Django 并发请求/后台线程会同时进本单例。
_browsers_lock = threading.Lock()


class BrowserService:  # pragma: no cover
    """浏览器服务单例。

    管理多个 Profile 对应的浏览器实例，提供 context 创建接口。
    """

    _instance: BrowserService | None = None
    _browsers: dict[tuple[str, int], tuple[Any, Any]]

    def __new__(cls) -> BrowserService:  # pragma: no cover
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._browsers = {}
        return cls._instance

    def get_context(  # pragma: no cover
        self,
        profile: str | BrowserProfile = "default",
        *,
        use_anti_detection: bool = True,
        **kwargs: Any,
    ) -> BrowserContext:
        """获取同步浏览器上下文。

        Args:
            profile: 配置档案名称或实例
            use_anti_detection: 是否应用反检测
            **kwargs: 传递给 new_context 的额外参数

        Returns:
            BrowserContext 实例
        """
        if isinstance(profile, str):
            profile = get_profile(profile)

        pw, browser = self._get_or_create_browser(profile)

        # 构建 context 参数
        context_args = profile.to_context_args()
        if use_anti_detection and profile.anti_detection:
            from .anti_detection import anti_detection

            anti_opts = anti_detection.get_context_options()
            anti_opts.update(context_args)
            context_args = anti_opts

        context_args.update(kwargs)
        context = browser.new_context(**context_args)

        # 设置超时
        context.set_default_timeout(profile.timeout)
        context.set_default_navigation_timeout(profile.navigation_timeout)

        # 注入 stealth
        if use_anti_detection and profile.anti_detection:
            from .anti_detection import anti_detection

            anti_detection.apply_stealth(context)

        return cast("BrowserContext", context)

    # ── IBrowserService 兼容方法 ──
    # 以下方法满足 core.protocols.IBrowserService 协议，
    # 供 ServiceLocator / automation_token.py 依赖注入链使用。

    def get_browser(self, profile: str = "default") -> Any:  # pragma: no cover
        """获取浏览器实例。"""
        p = get_profile(profile)
        _, browser = self._get_or_create_browser(p)
        return browser

    async def close_browser(self) -> None:  # pragma: no cover
        """关闭所有浏览器。"""
        self.close()

    def create_context(self, use_anti_detection: bool = True, **kwargs: Any) -> BrowserContext:  # pragma: no cover
        """创建浏览器上下文（默认 profile）。"""
        return self.get_context("default", use_anti_detection=use_anti_detection, **kwargs)

    def _get_or_create_browser(self, profile: BrowserProfile) -> tuple[Any, Any]:  # pragma: no cover
        """获取或创建浏览器实例。

        缓存键为 ``(profile.name, threading.get_ident())``：同步 Playwright 的
        Browser 绑定创建它的线程，跨线程复用会直接抛错，所以不同线程各自持有
        自己的实例。命中缓存时校验 ``is_connected()``，已被关闭/断开的实例丢弃重建。
        """
        key = (profile.name, threading.get_ident())
        with _browsers_lock:
            cached = self._browsers.get(key)
            if cached is not None:
                browser = cached[1]
                if not hasattr(browser, "is_connected") or browser.is_connected():
                    return cached
                logger.info("浏览器实例已断开，重建 (profile=%s)", profile.name)

            from .launcher import ensure_browser_binary, launch_browser_instance

            logger.info("创建浏览器实例 (profile=%s)", profile.name)
            ensure_browser_binary()
            browser = launch_browser_instance(profile)
            self._browsers[key] = (None, browser)
            return None, browser

    def close(self, profile: str | None = None) -> None:  # pragma: no cover
        """关闭浏览器实例。

        Args:
            profile: 指定关闭某个 profile 的浏览器（含各线程的实例），None 则关闭所有
        """
        with _browsers_lock:
            keys = [k for k in self._browsers if profile is None or k[0] == profile]
            closing = [self._browsers.pop(k) for k in keys]

        for key, (pw, browser) in zip(keys, closing, strict=True):
            try:
                browser.close()
                if pw is not None:
                    pw.stop()
            except Exception as e:
                logger.warning("关闭浏览器失败 (profile=%s): %s", key[0], e)

        if profile:
            if keys:
                logger.info("浏览器已关闭 (profile=%s)", profile)
        else:
            logger.info("所有浏览器已关闭")

    @classmethod
    def reset(cls) -> None:  # pragma: no cover
        """重置单例（用于测试）。"""
        if cls._instance:
            cls._instance.close()
            cls._instance = None


def get_browser_service() -> BrowserService:  # pragma: no cover
    """获取浏览器服务单例。"""
    return BrowserService()
