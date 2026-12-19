"""公共媒体 URL 解析工具。"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core.signals import setting_changed

logger = logging.getLogger(__name__)

# 缓存 MEDIA_ROOT 的 Path 对象和字符串形式，避免每次调用都重新构建
_cached_media_root: Path | None = None
_cached_media_root_str: str | None = None
_cached_media_url: str | None = None


def _reset_media_cache(sender: object | None = None, setting: str | None = None, **kwargs: object) -> None:
    """MEDIA_ROOT/MEDIA_URL 变化（含 override_settings 进出）时清空两层缓存。

    缓存是进程级全局，不失效会把首次读到的 MEDIA 配置钉住：
    后续用例 override_settings(MEDIA_ROOT/MEDIA_URL=...) 仍拿到旧 URL。
    """
    global _cached_media_root, _cached_media_root_str, _cached_media_url
    if setting not in {"MEDIA_ROOT", "MEDIA_URL"}:
        return
    _cached_media_root = None
    _cached_media_root_str = None
    _cached_media_url = None
    resolve_media_url.cache_clear()


setting_changed.connect(_reset_media_cache, dispatch_uid="apps.client.utils.media.reset_media_cache")


def _get_media_root() -> tuple[Path, str, str]:
    """获取缓存的 MEDIA_ROOT 相关值。"""
    global _cached_media_root, _cached_media_root_str, _cached_media_url
    if _cached_media_root is None or _cached_media_url is None:
        _cached_media_root = Path(settings.MEDIA_ROOT)
        _cached_media_root_str = str(_cached_media_root)
        _cached_media_url = settings.MEDIA_URL
    return _cached_media_root, _cached_media_root_str or "", _cached_media_url or ""


@lru_cache(maxsize=1024)
def resolve_media_url(file_path: str | None) -> str | None:
    """将文件路径转换为媒体 URL。

    支持绝对路径（在 MEDIA_ROOT 下）和相对路径两种输入。
    结果会被缓存，相同输入不会重复计算。

    Args:
        file_path: 文件路径字符串，None/空串（待上传占位）直接返回 None。

    Returns:
        媒体 URL 字符串，或 None（空路径/异常时）。
    """
    if not file_path:
        return None
    # 安全审计 C-12：拒绝含 .. 的路径段，防止拼接出 /media/../ 形式的越界 URL；
    # 先把反斜杠统一成正斜杠再切段，否则 POSIX 下 "..\\..\\etc" 会被当成单个文件名
    if ".." in Path(file_path.replace("\\", "/")).parts:
        logger.warning("媒体URL解析拒绝包含..的路径", extra={"file_path": file_path})
        return None
    try:
        root, root_str, media_url = _get_media_root()
        p = Path(file_path)
        if p.is_absolute() and str(p).startswith(root_str):
            rel = p.relative_to(root)
            return media_url + str(rel).replace("\\", "/")
        elif not p.is_absolute():
            return media_url + str(file_path).replace("\\", "/")
    except Exception:
        logger.exception("媒体URL解析失败", extra={"file_path": file_path})
        return None
    return None
