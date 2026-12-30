"""浏览器配置档案。

BrowserProfile 定义浏览器的运行方式，通过配置决定使用原生 launch 还是 CDP 连接。
预定义常用档案，支持环境变量覆盖。
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger("apps.core")


@dataclass
class BrowserProfile:  # pragma: no cover
    """浏览器配置档案。

    一个档案定义一种浏览器运行方式。
    通过 cdp_url 是否为 None 决定使用原生 launch 还是 CDP 连接。
    """

    name: str
    browser_type: str = "chromium"
    headless: bool = True
    slow_mo: int = 0
    viewport: dict[str, Any] = field(default_factory=lambda: {"width": 1920, "height": 1080})
    user_agent: str | None = None
    proxy: str | None = None
    launch_args: list[str] = field(default_factory=list)
    anti_detection: bool = True
    cdp_url: str | None = None
    user_data_dir: str | None = None
    storage_state: str | None = None
    remote_url: str | None = None
    timeout: int = 30000
    navigation_timeout: int = 30000

    @classmethod
    def from_env(cls, name: str = "default") -> BrowserProfile:  # pragma: no cover
        """从环境变量加载配置。

        环境变量格式: BROWSER_<NAME>_<KEY>（NAME 大写）
        例如: BROWSER_DEFAULT_HEADLESS=false, BROWSER_GSXT_CDP_URL=http://localhost:9222
        """
        prefix = f"BROWSER_{name.upper()}_"

        def _env(key: str, default: Any = None) -> Any:  # pragma: no cover
            return os.environ.get(f"{prefix}{key.upper()}", default)

        def _env_bool(key: str, default: bool) -> bool:  # pragma: no cover
            val = _env(key)
            if val is None:
                return default
            return val.lower() in ("true", "1", "yes")

        def _env_int(key: str, default: int) -> int:  # pragma: no cover
            val = _env(key)
            if val is None:
                return default
            return int(val)

        return cls(
            name=name,
            browser_type=_env("browser_type", "chromium"),
            headless=_env_bool("headless", True),
            slow_mo=_env_int("slow_mo", 0),
            viewport=_env("viewport") or {"width": 1920, "height": 1080},
            user_agent=_env("user_agent"),
            proxy=_env("proxy"),
            launch_args=_env("launch_args", "").split(",") if _env("launch_args") else [],
            anti_detection=_env_bool("anti_detection", True),
            cdp_url=_env("cdp_url"),
            user_data_dir=_env("user_data_dir"),
            remote_url=_env("remote_url"),
            timeout=_env_int("timeout", 30000),
            navigation_timeout=_env_int("navigation_timeout", 30000),
        )

    @property
    def is_cdp(self) -> bool:  # pragma: no cover
        """是否使用 CDP 连接模式。"""
        return self.cdp_url is not None

    @property
    def is_remote(self) -> bool:  # pragma: no cover
        """是否连接远程 Playwright。"""
        return self.remote_url is not None

    @property
    def is_persistent(self) -> bool:  # pragma: no cover
        """是否使用持久化 user_data_dir。"""
        return self.user_data_dir is not None

    def to_launch_args(self) -> dict[str, Any]:  # pragma: no cover
        """转换为 CloakBrowser launch() 参数。"""
        args: dict[str, Any] = {
            "headless": self.headless,
        }
        if self.slow_mo > 0:
            args["slow_mo"] = self.slow_mo
        if self.proxy:
            args["proxy"] = {"server": self.proxy}
        if self.launch_args:
            args["args"] = self.launch_args
        return args

    def to_context_args(self) -> dict[str, Any]:  # pragma: no cover
        """转换为 playwright new_context() 参数。"""
        args: dict[str, Any] = {
            "viewport": self.viewport,
        }
        if self.user_agent:
            args["user_agent"] = self.user_agent
        if self.proxy:
            args["proxy"] = {"server": self.proxy}
        if self.storage_state:
            args["storage_state"] = self.storage_state
        return args


# 浏览器持久化数据根目录（含登录凭证，不入库、不提交）。
# 放在 backend/data 而非 media：media 可能被清理任务/备份流程处理。
_BROWSER_DATA_ROOT: Path = Path(__file__).resolve().parents[3] / ".." / "data" / "browser_profiles"


# 预定义配置档案
_PROFILES: dict[str, BrowserProfile] = {
    "default": BrowserProfile(name="default"),
    "court_zxfw": BrowserProfile(
        name="court_zxfw",
        anti_detection=True,
        slow_mo=200,
    ),
    "gsxt": BrowserProfile(
        name="gsxt",
        cdp_url="http://localhost:9222",
        headless=False,
        anti_detection=False,
    ),
    # EMS / 顺丰快递查询：必须持久化登录态（Cookie 落盘），否则每个任务都要重新扫码。
    # 用有头模式 + 持久化 user_data_dir；目录含登录凭证，已在 .gitignore 排除。
    # 注：这是多账号改造前的共享目录，现仅作为兼容兵底保留；
    #    新代码请用 get_express_profile(profile_key) 按会话取独立目录。
    "express": BrowserProfile(
        name="express",
        headless=False,
        anti_detection=True,
        user_data_dir=str(_BROWSER_DATA_ROOT / "express"),
        timeout=60_000,
        navigation_timeout=60_000,
    ),
    # 金诚同达 OA 半自动页面（open_page：浏览器留给用户操作，必须有头）。
    # 与 jtn/stamp、jtn/archive 全自动链路的 _HEADED_PROFILE 语义一致。
    # 手动会话（manual_session）的窗口按物理屏幕适配（no_viewport），
    # 本 profile 的默认视口仅作为显式固定视口时的兜底值。
    "jtn": BrowserProfile(
        name="jtn",
        headless=False,
        anti_detection=True,
        timeout=60_000,
        navigation_timeout=60_000,
    ),
}


def get_profile(name: str = "default") -> BrowserProfile:  # pragma: no cover
    """获取配置档案。

    优先从环境变量加载，其次使用预定义值。
    最后检查 SystemConfig (PLAYWRIGHT_HEADED) 覆盖 headless 设置。
    """
    # 尝试从环境变量加载
    env_prefix = f"BROWSER_{name.upper()}_"
    has_env = any(k.startswith(env_prefix) for k in os.environ)
    if has_env:
        profile = BrowserProfile.from_env(name)
    elif name in _PROFILES:
        profile = _PROFILES[name]
    else:
        logger.warning("未找到浏览器配置档案 '%s'，使用默认配置", name)
        profile = _PROFILES["default"]

    # SystemConfig 覆盖 headless（CDP 模式不适用）
    if not profile.is_cdp:
        profile = _apply_headless_override(profile)

    return profile


def _headless_linux_host() -> bool:
    """Linux 且没有任何显示服务（DISPLAY/WAYLAND_DISPLAY 均空）→ 有头浏览器必失败。"""
    from .capabilities import detect_display_available

    return not detect_display_available(sys.platform, os.environ)


def _apply_headless_override(profile: BrowserProfile) -> BrowserProfile:  # pragma: no cover
    """检查 SystemConfig PLAYWRIGHT_HEADED，覆盖 headless 设置。"""
    import dataclasses

    try:
        from apps.core.services.system_config_service import SystemConfigService

        svc = SystemConfigService()
        headed = svc.get_value("PLAYWRIGHT_HEADED", "").lower()
        if headed in ("true", "1", "yes"):
            profile = dataclasses.replace(profile, headless=False)
        elif headed in ("false", "0", "no"):
            profile = dataclasses.replace(profile, headless=True)
    except Exception:
        # Django 未初始化、DB 不可用、或 async 上下文中同步 ORM 被禁止时，使用 profile 原始值
        logger.debug("读取 PLAYWRIGHT_HEADED 配置失败（已忽略，使用 profile 原始值）", exc_info=True)

    if not profile.headless and _headless_linux_host():
        logger.warning("PLAYWRIGHT_HEADED 要求有头浏览器，但当前 Linux 无 DISPLAY/WAYLAND_DISPLAY，已降级为 headless")
        return dataclasses.replace(profile, headless=True)
    return profile


def register_profile(profile: BrowserProfile) -> None:  # pragma: no cover
    """注册自定义配置档案。"""
    _PROFILES[profile.name] = profile


def get_express_profile(profile_key: str) -> BrowserProfile:  # pragma: no cover
    """按会话标识构造快递查询专用的持久化档案。

    每个 (律师, 承运商) 组合一个独立目录，互不干扰：
    ``backend/data/browser_profiles/<carrier>_<lawyer_id>/``。

    Args:
        profile_key: 会话目录名，如 ``ems_12`` / ``sf_12``
    """
    safe_key = "".join(ch for ch in profile_key if ch.isalnum() or ch in "_-")
    if not safe_key:
        raise ValueError("profile_key 不能为空")

    return BrowserProfile(
        name=f"express_{safe_key}",
        headless=False,
        anti_detection=True,
        user_data_dir=str(_BROWSER_DATA_ROOT / safe_key),
        timeout=60_000,
        navigation_timeout=60_000,
    )
