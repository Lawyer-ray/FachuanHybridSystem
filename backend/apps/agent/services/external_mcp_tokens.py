"""对外 MCP 令牌管理、鉴权与频控配额服务。

## 职责边界

- 令牌生成与哈希（只落 SHA-256 哈希，明文只在创建瞬间返回一次）；
- 令牌鉴权（查库 + 常数时间哈希校验 + 启用/吊销/过期/律师活跃校验，在线吊销立即生效）；
- 频控与日配额（按 ``token_id`` 隔离，优先走 Django cache 原子计数，缓存不可用时自动退回
  进程内线程安全计数器，绝不因为缓存抖动放开限流或弄崩请求）。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.core.cache import cache
from django.db import DatabaseError, ProgrammingError
from django.utils import timezone

from apps.core.infrastructure.cache import CACHE_ERRORS

from ..models import ExternalMcpToken

logger = logging.getLogger(__name__)

#: 对外令牌明文前缀（便于辨识与密钥扫描识别，长度充足）。
TOKEN_LITERAL_PREFIX = "fc_mcp_"
#: 令牌最小长度（与 external_entry.MIN_TOKEN_LENGTH 同口径）。
MIN_TOKEN_LENGTH = 24
#: ``last_used_at`` 回写节流窗口（秒）：避免高频工具调用每次都 UPDATE 令牌表。
LAST_USED_THROTTLE_SECONDS = 60
#: 允许在外部入口配置的最高风险等级（绝不允许 high/critical）。
ALLOWED_EXTERNAL_MAX_RISKS: frozenset[str] = frozenset({"low", "medium"})

_DB_READ_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, ProgrammingError, *CACHE_ERRORS)
_CACHE_INCR_ERRORS: tuple[type[BaseException], ...] = (ValueError, TypeError, *CACHE_ERRORS)


@dataclass(frozen=True)
class ExternalTokenPrincipal:
    """外部入口验签后的调用主体与授权策略（不含令牌原文）。"""

    user_id: int
    token_id: str
    source: str  # "db" | "env"
    allowed_groups: frozenset[str] = frozenset()
    max_risk_level: str = "low"
    rate_limit_per_minute: int = 0
    daily_quota: int = 0
    token_name: str = ""


def hash_external_token(raw_token: str) -> str:
    """对外部令牌做 SHA-256 哈希（仅哈希入库）。"""
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def generate_external_token() -> tuple[str, str, str]:
    """生成新令牌，返回 ``(明文令牌, 脱敏前缀, sha256_hash)``。"""
    plaintext = f"{TOKEN_LITERAL_PREFIX}{secrets.token_urlsafe(32)}"
    prefix = plaintext[:14]
    return plaintext, prefix, hash_external_token(plaintext)


def _normalize_groups(groups: Iterable[str] | None) -> list[str]:
    if not groups:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in groups:
        token = str(item or "").strip().lower().replace("-", "_")
        if not token or token in seen:
            continue
        seen.add(token)
        cleaned.append(token)
    return cleaned


def _normalize_max_risk(raw: str | None) -> str:
    level = str(raw or "low").strip().lower()
    if level in ALLOWED_EXTERNAL_MAX_RISKS:
        return level
    return "low"


def create_external_token(
    *,
    lawyer: Any,
    name: str,
    allowed_groups: Iterable[str] | None = None,
    max_risk_level: str = "low",
    rate_limit_per_minute: int = 60,
    daily_quota: int = 1000,
    expires_at: datetime | None = None,
    note: str = "",
    created_by: Any = None,
) -> tuple[ExternalMcpToken, str]:
    """创建一条新的对外 MCP 令牌；返回 ``(模型实例, 仅展示一次的明文令牌)``。"""
    plaintext, prefix, digest = generate_external_token()
    row = ExternalMcpToken.objects.create(
        name=(name or "").strip()[:80] or "external-mcp-token",
        lawyer=lawyer,
        token_prefix=prefix,
        token_hash=digest,
        allowed_groups=_normalize_groups(allowed_groups),
        max_risk_level=_normalize_max_risk(max_risk_level),
        rate_limit_per_minute=max(0, int(rate_limit_per_minute)),
        daily_quota=max(0, int(daily_quota)),
        expires_at=expires_at,
        note=(note or "").strip(),
        created_by=created_by,
    )
    logger.info(
        "已签发对外 MCP 令牌 id=%s lawyer_id=%s prefix=%s max_risk=%s groups=%s",
        row.id,
        row.lawyer_id,
        row.token_prefix,
        row.max_risk_level,
        row.allowed_groups,
    )
    return row, plaintext


def revoke_external_token(token: ExternalMcpToken) -> ExternalMcpToken:
    """立即吊销令牌（下一次请求即 401，无需重启 MCP 进程）。"""
    now = timezone.now()
    ExternalMcpToken.objects.filter(pk=token.pk).update(
        is_active=False,
        revoked_at=now,
        updated_at=now,
    )
    token.is_active = False
    token.revoked_at = now
    logger.info("已吊销对外 MCP 令牌 id=%s prefix=%s", token.id, token.token_prefix)
    return token


def authenticate_db_token(raw_token: str, *, now: datetime | None = None) -> ExternalTokenPrincipal | None:
    """按哈希从数据库校验外部 MCP 令牌；任何失败/未迁移/停用/过期一律返回 ``None``。"""
    candidate = (raw_token or "").strip()
    if len(candidate) < MIN_TOKEN_LENGTH:
        return None
    digest = hash_external_token(candidate)
    try:
        row = ExternalMcpToken.objects.select_related("lawyer").filter(token_hash=digest).first()
    except _DB_READ_ERRORS as exc:
        # 新库未跑迁移或测试环境未建表时降级返回 None，不拖垮 env 令牌回退路径。
        logger.debug("查询对外 MCP 数据库令牌跳过（按未命中处理）: %s", type(exc).__name__)
        return None
    if row is None:
        return None
    if not hmac.compare_digest(row.token_hash, digest):
        return None
    current = now or timezone.now()
    if not row.is_active or row.revoked_at is not None:
        return None
    if row.expires_at is not None and current >= row.expires_at:
        return None
    lawyer = getattr(row, "lawyer", None)
    if lawyer is None or not getattr(lawyer, "is_active", False):
        return None

    # 节流更新最近使用时间，写失败不影响本次鉴权。
    if row.last_used_at is None or (current - row.last_used_at) >= timedelta(seconds=LAST_USED_THROTTLE_SECONDS):
        try:
            ExternalMcpToken.objects.filter(pk=row.pk).update(last_used_at=current)
        except _DB_READ_ERRORS:
            logger.debug("更新对外 MCP 令牌 last_used_at 失败（已忽略）")

    raw_groups = row.allowed_groups if isinstance(row.allowed_groups, list) else []
    allowed = frozenset(_normalize_groups(raw_groups))
    return ExternalTokenPrincipal(
        user_id=int(row.lawyer_id),
        token_id=f"db:{row.id}",
        source="db",
        allowed_groups=allowed,
        max_risk_level=_normalize_max_risk(row.max_risk_level),
        rate_limit_per_minute=max(0, int(row.rate_limit_per_minute or 0)),
        daily_quota=max(0, int(row.daily_quota or 0)),
        token_name=row.name,
    )


# ---------------------------------------------------------------------------
# 频控与每日配额（优先 Django cache，异常时自动退回线程安全内存计数）
# ---------------------------------------------------------------------------

_FALLBACK_LOCK = threading.Lock()
_FALLBACK_COUNTERS: dict[str, tuple[float, int]] = {}


def reset_local_quota_counters() -> None:
    """清空本地兜底配额计数（单测隔离用）。"""
    with _FALLBACK_LOCK:
        _FALLBACK_COUNTERS.clear()


def _increment_counter(key: str, *, ttl_seconds: int) -> int:
    """递增窗口计数器；优先用 Django cache，失败回退进程内线程安全计数。"""
    try:
        if cache.add(key, 1, timeout=ttl_seconds):
            return 1
        return int(cache.incr(key))
    except _CACHE_INCR_ERRORS:
        pass

    now = time.monotonic()
    with _FALLBACK_LOCK:
        entry = _FALLBACK_COUNTERS.get(key)
        if entry is None or now >= entry[0]:
            _FALLBACK_COUNTERS[key] = (now + ttl_seconds, 1)
            return 1
        count = entry[1] + 1
        _FALLBACK_COUNTERS[key] = (entry[0], count)
        # 顺手清理过期键，防止长运行内存积累
        if len(_FALLBACK_COUNTERS) > 4096:
            expired = [k for k, (exp, _) in _FALLBACK_COUNTERS.items() if now >= exp]
            for k in expired:
                _FALLBACK_COUNTERS.pop(k, None)
        return count


def check_and_consume_quota(principal: ExternalTokenPrincipal, *, now: datetime | None = None) -> tuple[bool, str]:
    """检查并扣减当前令牌的每分钟频控与每日配额。

    Returns:
        ``(allowed, denial_reason)``；``allowed=True`` 时 ``denial_reason`` 为空串。
    """
    if principal.rate_limit_per_minute <= 0 and principal.daily_quota <= 0:
        return True, ""

    current = now or timezone.now()
    token_key = hashlib.sha256(principal.token_id.encode("utf-8")).hexdigest()[:24]

    if principal.rate_limit_per_minute > 0:
        minute_bucket = current.strftime("%Y%m%d%H%M")
        minute_key = f"mcp:ext:rpm:{token_key}:{minute_bucket}"
        rpm_count = _increment_counter(minute_key, ttl_seconds=90)
        if rpm_count > principal.rate_limit_per_minute:
            return (
                False,
                f"对外 MCP 令牌触发每分钟限流（上限 {principal.rate_limit_per_minute} 次/分钟），"
                "请稍后重试，勿在循环中高频重发。",
            )

    if principal.daily_quota > 0:
        day_bucket = current.strftime("%Y%m%d")
        day_key = f"mcp:ext:day:{token_key}:{day_bucket}"
        day_count = _increment_counter(day_key, ttl_seconds=86400 + 3600)
        if day_count > principal.daily_quota:
            return (
                False,
                f"对外 MCP 令牌今日配额已耗尽（上限 {principal.daily_quota} 次/日），请次日重试或联系管理员调整配额。",
            )

    return True, ""


__all__ = [
    "ALLOWED_EXTERNAL_MAX_RISKS",
    "ExternalTokenPrincipal",
    "MIN_TOKEN_LENGTH",
    "TOKEN_LITERAL_PREFIX",
    "authenticate_db_token",
    "check_and_consume_quota",
    "create_external_token",
    "generate_external_token",
    "hash_external_token",
    "reset_local_quota_counters",
    "revoke_external_token",
]
