"""Token endpoint rate limiting middleware.

Protects the JWT token endpoint from brute-force attacks by applying
IP-based rate limiting before the request reaches the JWT handler.
"""

from __future__ import annotations

import inspect
import logging
import os
import time
from typing import Any

from django.core.cache import cache
from django.http import JsonResponse

from apps.core.infrastructure.throttling import RateLimiter, rate_limit_fail_open

logger = logging.getLogger(__name__)

# 配置: 每分钟最多 10 次 token 请求（比登录更严格）
_TOKEN_RATE_LIMIT = 10
_TOKEN_RATE_WINDOW = 60  # seconds
_CACHE_PREFIX = "jwt_token_rl"


def _token_fail_closed() -> bool:
    """令牌端点计数故障策略：默认 fail-closed，显式 ``=0`` 时才回退全局开关。

    token/pair、refresh、verify 是暴力猜密码的另一入口：与 AUTH 档同一安全口径，
    即使部署保留 ``FACHUAN_RL_FAIL_OPEN=1`` 的可用性取舍，cache 计数故障时也拒绝。
    ``FACHUAN_TOKEN_RL_FAIL_CLOSED=0`` 可单独放宽回全局 fail-open（不能收紧方向相反）。
    """
    raw = (os.environ.get("FACHUAN_TOKEN_RL_FAIL_CLOSED", "1") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _on_counter_error() -> int:
    """令牌端点计数故障时的返回计数：超阈值 → 429，按默认 fail-closed。"""
    if _token_fail_closed() or not rate_limit_fail_open():
        logger.warning("令牌限流计数失败（本次拒绝）", exc_info=True)
        return _TOKEN_RATE_LIMIT + 1
    logger.warning("令牌限流计数失败（已忽略，本次放行）", exc_info=True)
    return 0


class TokenRateLimitMiddleware:
    """对 /api/v1/token/ 路径的请求进行限速。双模：支持 sync 和 async 链。"""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response
        self._is_async = inspect.iscoroutinefunction(get_response)
        if self._is_async:
            inspect.markcoroutinefunction(self)

    def __call__(self, request: Any) -> Any:
        # 非 token 路径直接放行（无 I/O，无需 async）
        if not (request.path.startswith("/api/v1/token/") and request.method == "POST"):
            return self.get_response(request) if not self._is_async else self._pass(request)

        ip = self._get_client_ip(request)
        bucket_key = self._bucket_key(ip)

        if self._is_async:
            return self._check_and_dispatch_async(request, bucket_key, ip)
        return self._check_and_dispatch_sync(request, bucket_key, ip)

    async def _pass(self, request: Any) -> Any:
        return await self.get_response(request)

    def _check_and_dispatch_sync(self, request: Any, bucket_key: str, ip: str) -> Any:
        count = self._sync_check_rate(bucket_key)
        if count > _TOKEN_RATE_LIMIT:
            logger.warning("JWT token endpoint rate limit exceeded for IP: %s", ip)
            return JsonResponse(
                {"detail": "请求过于频繁，请稍后重试", "code": "RATE_LIMITED"},
                status=429,
            )
        return self.get_response(request)

    async def _check_and_dispatch_async(self, request: Any, bucket_key: str, ip: str) -> Any:
        count = await self._async_check_rate(bucket_key)
        if count > _TOKEN_RATE_LIMIT:
            logger.warning("JWT token endpoint rate limit exceeded for IP: %s", ip)
            return JsonResponse(
                {"detail": "请求过于频繁，请稍后重试", "code": "RATE_LIMITED"},
                status=429,
            )
        return await self.get_response(request)

    @staticmethod
    def _sync_check_rate(bucket_key: str) -> int:
        # 计数口径：窗口内首次请求 add 建键记 1，其余每次 incr（原子自增）。
        # 这不是单进程假设：生产是多 worker uvicorn（见 fachuan-web.service），
        # 计数共享靠 REDIS_URL 指向的 Redis cache（infrastructure.cache.get_cache_config），
        # add/incr 在 Redis 上都是原子的，限流对所有 worker 一致生效。
        # 抗竞态：add 与 incr 之间 key 恰好过期会让 incr 抛 ValueError，此时重新 add
        # 争建（原子），失败（别的请求刚建好）就再 incr 一次——不用 set 覆盖，避免
        # 抹掉并发请求已计的数。
        timeout = _TOKEN_RATE_WINDOW + 5
        try:
            if cache.add(bucket_key, 1, timeout=timeout):
                return 1
            try:
                return int(cache.incr(bucket_key))
            except ValueError:
                if cache.add(bucket_key, 1, timeout=timeout):
                    return 1
                return int(cache.incr(bucket_key))
        except Exception:
            return _on_counter_error()

    @staticmethod
    async def _async_check_rate(bucket_key: str) -> int:
        # 与同步版完全对称的 aadd + aincr 语义（缓存 I/O 全异步，不阻塞事件循环），
        # 只在 ValueError（key 恰好过期）时重新 aadd 争建，不覆盖已有计数。
        timeout = _TOKEN_RATE_WINDOW + 5
        try:
            if await cache.aadd(bucket_key, 1, timeout=timeout):
                return 1
            try:
                return int(await cache.aincr(bucket_key))
            except ValueError:
                if await cache.aadd(bucket_key, 1, timeout=timeout):
                    return 1
                return int(await cache.aincr(bucket_key))
        except Exception:
            return _on_counter_error()

    @staticmethod
    def _bucket_key(ip: str) -> str:
        current_bucket = int(time.time()) // _TOKEN_RATE_WINDOW
        return f"{_CACHE_PREFIX}:{ip}:{current_bucket}"

    @staticmethod
    def _get_client_ip(request: Any) -> str:
        # 安全审计 B-15：复用 throttling.RateLimiter 的可信代理解析，
        # 不再无条件信任 X-Forwarded-For（否则伪造 XFF 即可绕过本限流）。
        ip = RateLimiter().get_client_ip(request)
        return ip if isinstance(ip, str) else "unknown"
