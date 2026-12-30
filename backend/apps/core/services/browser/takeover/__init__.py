"""远程浏览器接管通道（CDP 推帧 + 输入注入）。

仅暴露纯服务接口；HTTP 端点在 ``apps/core/api/browser_takeover_api.py``。
"""

from __future__ import annotations

from .manager import TakeoverManager, get_takeover_manager
from .session import (
    TAKEOVER_ALLOWED_HOSTS,
    TakeoverSession,
    is_allowed_takeover_url,
    normalize_key,
)

__all__ = [
    "TAKEOVER_ALLOWED_HOSTS",
    "TakeoverManager",
    "TakeoverSession",
    "get_takeover_manager",
    "is_allowed_takeover_url",
    "normalize_key",
]
