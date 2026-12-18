"""Token endpoint rate limiting middleware.

Protects the JWT token endpoint from brute-force attacks by applying
IP-based rate limiting before the request reaches the JWT handler.
"""

from __future__ import annotations

import inspect
import logging
import time
from typing import Any

from django.core.cache import cache
from django.http import JsonResponse

logger = logging.getLogger(__name__)

# 配置: 每分钟最多 10 次 token 请求（比登录更严格）
_TOKEN_RATE_LIMIT = 10
_TOKEN_RATE_WINDOW = 60  # seconds
_CACHE_PREFIX = "jwt_token_rl"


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
        # NOTE: Django cache add+incr 不是原子操作。
        # 在高并发下存在极小窗口（TOCTOU）可绕过限流。
        # 当前项目部署为单进程 Gunicorn（非多进程），实际风险可控。
        # 如需严格原子性，需替换为 Redis INCR 或 django-ratelimit。
        try:
            if cache.add(bucket_key, 1, timeout=_TOKEN_RATE_WINDOW + 5):
                return 1
            try:
                return int(cache.incr(bucket_key))
            except ValueError:
                cache.set(bucket_key, 1, timeout=_TOKEN_RATE_WINDOW + 5)
                return 1
        except Exception:
            logger.warning("令牌限流计数失败（已忽略，本次放行）", exc_info=True)
            return 0  # 缓存故障时放行

    @staticmethod
    async def _async_check_rate(bucket_key: str) -> int:
        # NOTE: 与同步版对称的 aadd + aincr 语义（aadd 命中即首计数，未命中走原子自增），
        # 避免此前 aget+aset 两步读改写在并发下丢计数；
        # 生产优先使用 Redis（见 infrastructure.cache.get_cache_config），
        # 如需严格原子性，应改用 Redis INCR + 过期策略。
        try:
            if await cache.aadd(bucket_key, 1, timeout=_TOKEN_RATE_WINDOW + 5):
                return 1
            try:
                return int(await cache.aincr(bucket_key))
            except ValueError:
                await cache.aset(bucket_key, 1, timeout=_TOKEN_RATE_WINDOW + 5)
                return 1
        except Exception:
            logger.warning("令牌限流计数失败（已忽略，本次放行）", exc_info=True)
            return 0  # 缓存故障时放行

    @staticmethod
    def _bucket_key(ip: str) -> str:
        current_bucket = int(time.time()) // _TOKEN_RATE_WINDOW
        return f"{_CACHE_PREFIX}:{ip}:{current_bucket}"

    @staticmethod
    def _get_client_ip(request: Any) -> str:
        # 安全审计 B-15：复用 throttling.RateLimiter 的可信代理解析，
        # 不再无条件信任 X-Forwarded-For（否则伪造 XFF 即可绕过本限流）。
        from apps.core.infrastructure.throttling import RateLimiter

        ip = RateLimiter().get_client_ip(request)
        return ip if isinstance(ip, str) else "unknown"
