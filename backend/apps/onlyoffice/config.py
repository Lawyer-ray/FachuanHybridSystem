"""OnlyOffice Document Server 配置读取。

配置来源（按优先级）：
1. SystemConfig 表（key 前缀 `ONLYOFFICE_`）
2. Django settings 同名大写常量
3. 环境变量

三个必需项：DOCSERVER_URL（浏览器可达）、INTERNAL_URL（DS 容器可达的回源地址）、
JWT_SECRET（DS 容器的 JWT_SECRET，用于签发 config token）。

可选第四项 CALLBACK_ALLOWED_HOSTS（逗号分隔的额外 `host[:port]`）：仅当 DS 回传
的保存产物 URL 主机与 DOCSERVER_URL 不同（例如 DS 返回容器名）时才需要配置，
见 `apps.onlyoffice.services.callback_service` 的下载白名单（B-INJ-07）。

读取带 60 秒 TTL 缓存：每次打开编辑器都查 3 条 SystemConfig 太浪费；
Admin 改完配置后最长 1 分钟生效，或调用 clear_config_cache() 立即生效。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db.utils import InterfaceError, OperationalError, ProgrammingError

logger = logging.getLogger(__name__)

_PREFIX = "ONLYOFFICE_"
_CONFIG_TTL_SECONDS = 60.0

#: JWT_SECRET 最小字节数（HS256 共享密钥；B-INJ-07：弱密钥允许伪造保存回调 token，
#: 等于把「下载允许的 url 白名单」与「覆盖原件」两道防线一起交给攻击者）。
#: 不满足时仅告警已不够——`OnlyOfficeConfig.enabled` 直接判未启用，拒绝签发/验签。
MIN_JWT_SECRET_BYTES = 32

#: 配置 TTL 缓存：(取配置时刻, 配置)；读写均经函数内 ``global``，模块级这条赋值只是初始化，
#: CodeQL 误报「未使用」，不可删除。
_config_cache: tuple[float, OnlyOfficeConfig] | None = None
_config_cache_lock = threading.Lock()
_weak_secret_warned: set[str] = set()


def _get_config(key: str, default: str = "") -> str:
    """读配置：SystemConfig → settings → 环境变量。"""
    full = _PREFIX + key
    try:
        from apps.core.models.system_config import SystemConfig

        obj = SystemConfig.objects.filter(key=full, is_active=True).first()
        if obj is not None:
            if obj.is_secret:
                from apps.core.security.secret_codec import SecretCodec

                codec = SecretCodec()
                if codec.is_encrypted(obj.value):
                    return codec.decrypt(obj.value) or default
                return obj.value or default
            return obj.value or default
    except (ProgrammingError, OperationalError, InterfaceError):
        # 表未就绪 / 库未连：迁移早期或独立脚本场景，回落 settings/env 是预期降级
        logger.debug("SystemConfig 未就绪，跳过 %s", full)
    except Exception:
        # 解密失败等真实故障：回落默认值会让用户看到「OnlyOffice 未启用」
        # 这种无法解释的结果，必须 warning 留痕（仓库日志规范）
        logger.warning("读取 SystemConfig %s 失败，回落默认值", full, exc_info=True)

    return str(getattr(settings, full, "") or os.environ.get(full, default))


@dataclass(frozen=True)
class OnlyOfficeConfig:
    """Document Server 连接参数（一次性快照）。"""

    docserver_url: str
    internal_url: str
    jwt_secret: str
    #: 额外允许的保存回调下载主机（`host` 或 `host:port`，来自 CALLBACK_ALLOWED_HOSTS）。
    #: 默认空：只允许 DOCSERVER_URL 自身的 host + 有效端口。
    callback_allowed_hosts: tuple[str, ...] = ()

    @property
    def configured(self) -> bool:
        """三项配置都非空（不论密钥强弱）。"""
        return bool(self.docserver_url and self.internal_url and self.jwt_secret)

    @property
    def enabled(self) -> bool:
        """配置齐全且 JWT_SECRET 达到最小强度才视为启用。"""
        return self.configured and not secret_is_weak(self.jwt_secret)


def secret_is_weak(secret: str) -> bool:
    """密钥是否过弱（空或不足 ``MIN_JWT_SECRET_BYTES`` 字节）。"""
    return len((secret or "").encode()) < MIN_JWT_SECRET_BYTES


def _parse_allowed_hosts(raw: str) -> tuple[str, ...]:
    """CALLBACK_ALLOWED_HOSTS → 去重后的 `host[:port]` 条目。"""
    parts: list[str] = []
    for item in (raw or "").replace("\n", ",").split(","):
        entry = item.strip().lower()
        if entry and entry not in parts:
            parts.append(entry)
    return tuple(parts)


def _warn_weak_secret(secret: str) -> None:
    """JWT_SECRET 不足最小长度时告警（每个不同值只报一次，避免每次请求刷屏）。"""
    size = len(secret.encode())
    if secret and size < MIN_JWT_SECRET_BYTES and secret not in _weak_secret_warned:
        _weak_secret_warned.add(secret)
        # 不把常量/密钥本身送进 logger（py/clear-text-logging-sensitive-data）：
        # 阈值是固定值 32，直接写进文案即可。
        logger.warning(
            "ONLYOFFICE_JWT_SECRET 长度 %d 字节（要求 ≥32 字节），已拒绝启用 OnlyOffice",
            size,
        )


def clear_config_cache() -> None:
    """立即失效配置缓存（Admin 改配置后 / 测试 fixture 换值时调用）。"""
    global _config_cache
    with _config_cache_lock:
        _config_cache = None


def _load_config() -> OnlyOfficeConfig:
    return OnlyOfficeConfig(
        docserver_url=_get_config("DOCSERVER_URL").rstrip("/"),
        internal_url=_get_config("INTERNAL_URL").rstrip("/"),
        jwt_secret=_get_config("JWT_SECRET"),
        callback_allowed_hosts=_parse_allowed_hosts(_get_config("CALLBACK_ALLOWED_HOSTS")),
    )


def _cached_config() -> OnlyOfficeConfig:
    global _config_cache
    now = time.monotonic()
    with _config_cache_lock:
        if _config_cache is not None and now - _config_cache[0] < _CONFIG_TTL_SECONDS:
            return _config_cache[1]
    cfg = _load_config()
    _warn_weak_secret(cfg.jwt_secret)
    with _config_cache_lock:
        _config_cache = (now, cfg)
    return cfg


def get_config() -> OnlyOfficeConfig:
    """同步读取配置（带 TTL 缓存）。"""
    return _cached_config()


async def aget_config() -> OnlyOfficeConfig:
    """异步读取配置（API 层用；缓存命中时不再触库）。"""
    return await sync_to_async(_cached_config)()


def build_file_url(internal_url: str, file_url_path: str) -> str:
    """把站内下载路径拼成 DS 容器可达的绝对 URL。

    file_url_path 形如 `/api/v1/onlyoffice/file?src=...&sig=...`，
    查询串（签名参数）原样保留；路径里可能含中文文件名，逐段编码、斜杠保留。
    """
    path, _, query = file_url_path.partition("?")
    safe_path = "/".join(quote(seg, safe="") for seg in path.split("/"))
    url = f"{internal_url}{safe_path}"
    return f"{url}?{query}" if query else url
