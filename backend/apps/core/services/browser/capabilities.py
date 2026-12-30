"""浏览器能力探测：判断当前主机是否能跑 headed Chromium、远程接管是否可用。

所有探测都支持参数注入，方便单测不碰 DB / 浏览器。
"""

from __future__ import annotations

import os
import sys
from typing import Any, Mapping

from apps.core.services.system_config_service import SystemConfigService

from . import launcher

_TRUE_VALUES = ("true", "1", "yes", "on")


def detect_display_available(platform: str, env: Mapping[str, str]) -> bool:
    """非 linux 默认有桌面；linux 看 DISPLAY / WAYLAND_DISPLAY。"""
    if not platform.startswith("linux"):
        return True
    return bool((env.get("DISPLAY") or "").strip() or (env.get("WAYLAND_DISPLAY") or "").strip())


def get_browser_capabilities(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    browser_installed: bool | None = None,
    headed_config: Any = None,
    takeover_enabled: Any = None,
) -> dict:
    """汇总浏览器相关能力，供前端决定是否显示 headed / 远程接管入口。"""
    resolved_platform = sys.platform if platform is None else platform
    resolved_env: Mapping[str, str] = os.environ if env is None else env

    if browser_installed is None:
        browser_installed = bool(launcher.browser_binary_available())

    if headed_config is None:
        headed_config = SystemConfigService().get_value("PLAYWRIGHT_HEADED", "")

    if takeover_enabled is None:
        raw_takeover = SystemConfigService().get_value("BROWSER_TAKEOVER_ENABLED", "true")
        takeover_enabled = str(raw_takeover).strip().lower() in _TRUE_VALUES

    headed_available = detect_display_available(resolved_platform, resolved_env)

    return {
        "headed_available": headed_available,
        "headless_only": not headed_available,
        "browser_installed": bool(browser_installed),
        "playwright_headed_config": str(headed_config or ""),
        "takeover_available": bool(takeover_enabled),
        "platform": resolved_platform,
    }
