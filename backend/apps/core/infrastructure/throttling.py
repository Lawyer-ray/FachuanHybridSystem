"""
请求限流模块
基于内存的请求限流实现
"""

import hashlib
import inspect
import logging
import os
import time
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

from apps.core.exceptions import RateLimitError
from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger(__name__)


def rate_limit_fail_open() -> bool:
    """限流计数层故障时默认放行（fail-open），``FACHUAN_RL_FAIL_OPEN=0`` 改为 fail-closed。

    为什么默认放行：缓存（Redis）抖动不等于攻击，把整站带限流的端点一起 500/403
    的代价远大于「这一小段时间没限流」。要求严格拒绝的部署显式配 0。
    同一开关同时约束 ``throttling.RateLimiter`` 与 ``middleware.token_rate_limit``。
    例外：AUTH/ADMIN 类限流器（``fail_closed_on_cache_error=True``，由
    ``rate_limit_from_settings`` 按 kind 自动设置）与令牌端点不受本开关放宽，
    计数层故障时始终拒绝——登录/注册等入口不能因缓存故障变成无限次猜密码。
    """
    raw = (os.environ.get("FACHUAN_RL_FAIL_OPEN", "1") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _resolve_client_ip_header() -> str | None:
    """读取 settings.DJANGO_CLIENT_IP_HEADER（客户端真实 IP 头，默认 None）。"""
    try:
        from django.conf import settings

        value = getattr(settings, "DJANGO_CLIENT_IP_HEADER", None)
        return str(value).strip() if value else None
    except (ImportError, AttributeError):
        return None


def _header_to_meta_key(header: str) -> str:
    """HTTP 头名 → Django META 键：CF-Connecting-IP → HTTP_CF_CONNECTING_IP。"""
    key = header.strip().replace("-", "_").upper()
    if key == "REMOTE_ADDR" or key.startswith("HTTP_"):
        return key
    return f"HTTP_{key}"


def _count_in_window(cache_key: str, *, timeout: int) -> int:
    """窗口内计数 +1 并返回当前值（同步）。

    口径：首次请求 ``add`` 建键记 1，后续每次 ``incr`` 原子自增。
    ``add`` 与 ``incr`` 之间 key 恰好过期会让 ``incr`` 抛 ``ValueError``——此时重新
    ``add`` 争建（仍是原子操作），失败（别的请求刚建好）就再 ``incr`` 一次；
    不直接用 ``set`` 覆盖，否则会把并发请求已经计上的数抹掉（等于白送额度）。
    生产是多 worker uvicorn，计数靠 ``REDIS_URL`` 指向的 Redis 共享（``add``/``incr``
    在 Redis 上都是原子的），限流对所有 worker 一致生效。
    """
    if cache.add(cache_key, 1, timeout=timeout):
        return 1
    try:
        return int(cache.incr(cache_key))
    except ValueError:
        if cache.add(cache_key, 1, timeout=timeout):
            return 1
        return int(cache.incr(cache_key))


async def _acount_in_window(cache_key: str, *, timeout: int) -> int:
    """``_count_in_window`` 的异步版（``aadd``/``aincr``，不阻塞事件循环）。"""
    if await cache.aadd(cache_key, 1, timeout=timeout):
        return 1
    try:
        return int(await cache.aincr(cache_key))
    except ValueError:
        if await cache.aadd(cache_key, 1, timeout=timeout):
            return 1
        return int(await cache.aincr(cache_key))


class RateLimiter:
    """
    请求限流器
    支持基于 IP、用户、或自定义 key 的限流
    """

    def __init__(
        self,
        requests: int = 100,
        window: int = 60,
        key_prefix: str = "ratelimit",
        fail_closed_on_cache_error: bool = False,
    ) -> None:
        """
        初始化限流器

        Args:
            requests: 时间窗口内允许的最大请求数
            window: 时间窗口(秒)
            key_prefix: 缓存 key 前缀
            fail_closed_on_cache_error: 计数层故障时是否独立于全局开关强制拒绝。
                AUTH/ADMIN 等敏感入口置 True：即使部署保留 ``FACHUAN_RL_FAIL_OPEN=1``
                的可用性取舍，缓存故障时这些端点也不能放行暴力猜测。
        """
        self.requests = requests
        self.window = window
        self.key_prefix = key_prefix
        self.fail_closed_on_cache_error = fail_closed_on_cache_error

    def get_client_ip(self, request: HttpRequest) -> str:
        """获取客户端 IP"""
        x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
        remote_addr = request.META.get("REMOTE_ADDR")
        trust_xff = (os.environ.get("DJANGO_TRUST_X_FORWARDED_FOR", "") or "").lower().strip() in ("true", "1", "yes")
        trusted_proxies_env = (os.environ.get("DJANGO_TRUSTED_PROXY_IPS", "") or "").strip()
        trusted_proxies = {ip.strip() for ip in trusted_proxies_env.split(",") if ip.strip()}
        trusted_hops_raw = (os.environ.get("DJANGO_TRUSTED_PROXY_HOPS", "") or "").strip()
        trusted_hops: int | None = None
        if trusted_hops_raw:
            try:
                trusted_hops = max(0, int(trusted_hops_raw))
            except ValueError:
                trusted_hops = None

        allow_unverified_xff = False
        if trust_xff and not trusted_proxies:
            try:
                from django.conf import settings

                allow_unverified_xff = bool(getattr(settings, "DEBUG", False))
            except (ImportError, AttributeError):
                allow_unverified_xff = False

        remote_addr_is_trusted = isinstance(remote_addr, str) and remote_addr and remote_addr in trusted_proxies

        # 安全审计（可配置客户端 IP 头，Cloudflare 场景）：CF Tunnel 后 REMOTE_ADDR
        # 恒为隧道回环地址（全员共享限流桶），而 XFF 左值可伪造。配置了专用客户端
        # IP 头（如 CF-Connecting-IP，由 Cloudflare 每次请求覆盖写入、客户端不可
        # 伪造）且直连对端属于受信代理时，直接采用该头。头未配置 / 对端不受信 /
        # 头为空时行为与原先完全一致。
        client_ip_header = _resolve_client_ip_header()
        if client_ip_header and remote_addr_is_trusted:
            header_value = request.META.get(_header_to_meta_key(client_ip_header))
            if isinstance(header_value, str) and header_value.strip():
                return header_value.split(",")[0].strip()

        if isinstance(x_forwarded_for, str) and x_forwarded_for and (remote_addr_is_trusted or allow_unverified_xff):
            parts = [p.strip() for p in x_forwarded_for.split(",") if p.strip()]
            if not parts:
                return remote_addr if isinstance(remote_addr, str) and remote_addr else "unknown"
            # XFF 最右端是最近一跳受信代理追加的地址；标准约定下从右数第 trusted_hops 个
            # 才是客户端 IP（hops=1 → parts[-1]）。最左值可被客户端任意伪造，不能作为默认值。
            if trusted_hops is not None and trusted_hops > 0 and len(parts) >= trusted_hops:
                return parts[-trusted_hops]
            return parts[-1]
        if isinstance(remote_addr, str) and remote_addr:
            return remote_addr
        return "unknown"

    def get_cache_key(self, request: HttpRequest, key_func: Callable[[HttpRequest], str] | None = None) -> str:
        """
        生成缓存 key

        Args:
            request: HTTP 请求
            key_func: 自定义 key 生成函数

        Returns:
            缓存 key
        """
        if key_func:
            identifier = key_func(request)
        else:
            # 默认使用 IP + 路径
            ip = self.get_client_ip(request)
            path = request.path
            identifier = f"{ip}:{path}"

        # 生成 hash 避免 key 过长
        key_hash = hashlib.md5(identifier.encode(), usedforsecurity=False).hexdigest()[:16]
        return f"{self.key_prefix}:{key_hash}"

    def is_allowed(
        self, request: HttpRequest, key_func: Callable[[HttpRequest], str] | None = None
    ) -> tuple[bool, dict[str, int]]:
        """
        检查请求是否被允许

        Args:
            request: HTTP 请求
            key_func: 自定义 key 生成函数

        Returns:
            (是否允许, 限流信息)
        """
        current_time = int(time.time())
        bucket = current_time // self.window
        window_end = (bucket + 1) * self.window
        cache_key = f"{self.get_cache_key(request, key_func)}:{bucket}"

        count: int
        try:
            count = _count_in_window(cache_key, timeout=self.window + 5)
        except CACHE_ERRORS:
            # 计数层故障（Redis 抖动 / cache 未配置）：AUTH/ADMIN 独立 fail-closed，
            # 其余按全局开关决定放行还是拒绝。放行时按 count=0 记（额度信息照旧下发）。
            fail_closed = self.fail_closed_on_cache_error or not rate_limit_fail_open()
            if fail_closed:
                reason = "AUTH/ADMIN 独立策略" if self.fail_closed_on_cache_error else "FACHUAN_RL_FAIL_OPEN=0"
                logger.warning("限流计数失败（%s，本次拒绝）", reason, exc_info=True)
                count = self.requests + 1
            else:
                logger.warning("限流计数失败（已忽略，本次放行）", exc_info=True)
                count = 0

        remaining = max(0, self.requests - count)
        info = {
            "limit": self.requests,
            "remaining": remaining,
            "reset": window_end,
            "window": self.window,
        }

        if count > self.requests:
            return False, info
        return True, info

    async def ais_allowed(
        self, request: HttpRequest, key_func: Callable[[HttpRequest], str] | None = None
    ) -> tuple[bool, dict[str, int]]:
        """is_allowed 的异步版：aadd/aincr 全异步缓存 I/O，不阻塞事件循环。

        计数口径与同步版完全一致（同 key、同窗口、同溢出判定），
        实现方式对齐 TokenRateLimitMiddleware 的异步分支。
        """
        current_time = int(time.time())
        bucket = current_time // self.window
        window_end = (bucket + 1) * self.window
        cache_key = f"{self.get_cache_key(request, key_func)}:{bucket}"

        count: int
        try:
            count = await _acount_in_window(cache_key, timeout=self.window + 5)
        except CACHE_ERRORS:
            # 与同步版同口径：AUTH/ADMIN 独立 fail-closed，其余按全局开关。
            fail_closed = self.fail_closed_on_cache_error or not rate_limit_fail_open()
            if fail_closed:
                reason = "AUTH/ADMIN 独立策略" if self.fail_closed_on_cache_error else "FACHUAN_RL_FAIL_OPEN=0"
                logger.warning("限流计数失败（%s，本次拒绝）", reason, exc_info=True)
                count = self.requests + 1
            else:
                logger.warning("限流计数失败（已忽略，本次放行）", exc_info=True)
                count = 0

        remaining = max(0, self.requests - count)
        info = {
            "limit": self.requests,
            "remaining": remaining,
            "reset": window_end,
            "window": self.window,
        }

        if count > self.requests:
            return False, info
        return True, info


# 预定义的限流器实例
default_limiter = RateLimiter(requests=100, window=60)  # 每分钟 100 次
strict_limiter = RateLimiter(requests=10, window=60)  # 每分钟 10 次
# 登录限流：每分钟 5 次，且计数层故障时独立 fail-closed（不受全局 fail-open 放宽）
auth_limiter = RateLimiter(requests=5, window=60, fail_closed_on_cache_error=True)


def get_rate_limit_config(kind: str, *, fallback_requests: int, fallback_window: int) -> tuple[int, int]:
    try:
        from django.conf import settings

        cfg = getattr(settings, "RATE_LIMIT", None) or {}
    except (ImportError, AttributeError):
        cfg = {}

    default_requests = int(cfg.get("DEFAULT_REQUESTS", fallback_requests) or fallback_requests)
    default_window = int(cfg.get("DEFAULT_WINDOW", fallback_window) or fallback_window)
    requests = int(cfg.get(f"{kind}_REQUESTS", default_requests) or default_requests)
    window = int(cfg.get(f"{kind}_WINDOW", default_window) or default_window)
    return requests, window


def rate_limit(
    requests: int = 100,
    window: int = 60,
    key_func: Callable[[HttpRequest], str] | None = None,
    limiter: RateLimiter | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """
    限流装饰器

    Args:
        requests: 时间窗口内允许的最大请求数
        window: 时间窗口(秒)
        key_func: 自定义 key 生成函数
        limiter: 使用指定的限流器实例

    Usage:
        @router.get("/api/resource")
        @rate_limit(requests=10, window=60)
        def get_resource(request) -> None:
            ...
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        # 将字符串注解在原函数命名空间中提前解析，避免包装后在本模块命名空间解析失败。
        try:
            resolved_annotations = dict(inspect.get_annotations(func, eval_str=True))
        except Exception:
            resolved_annotations = dict(getattr(func, "__annotations__", {}))
        original_signature = inspect.signature(func)
        resolved_signature = original_signature.replace(
            parameters=[
                param.replace(annotation=resolved_annotations.get(param.name, param.annotation))
                for param in original_signature.parameters.values()
            ],
            return_annotation=resolved_annotations.get("return", original_signature.return_annotation),
        )

        if inspect.iscoroutinefunction(func):

            @wraps(func)
            async def async_wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
                _limiter = limiter or RateLimiter(requests=requests, window=window)
                # 异步端点走 ais_allowed：同步 is_allowed 的 cache.add/incr 是阻塞
                # socket，会在事件循环上放大所有并发流的首字节延迟抖动
                allowed, info = await _limiter.ais_allowed(request, key_func)
                if not allowed:
                    wait_seconds = max(0, info["reset"] - int(time.time()))
                    raise RateLimitError(
                        message=f"请求过于频繁,请 {wait_seconds} 秒后重试",
                        errors={"retry_after": wait_seconds, **info},
                    )
                return await func(request, *args, **kwargs)

            async_wrapper.__annotations__ = resolved_annotations
            async_wrapper.__signature__ = resolved_signature  # type: ignore[attr-defined]
            return async_wrapper

        @wraps(func)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
            _limiter = limiter or RateLimiter(requests=requests, window=window)
            allowed, info = _limiter.is_allowed(request, key_func)
            if not allowed:
                wait_seconds = max(0, info["reset"] - int(time.time()))
                raise RateLimitError(
                    message=f"请求过于频繁,请 {wait_seconds} 秒后重试",
                    errors={"retry_after": wait_seconds, **info},
                )
            return func(request, *args, **kwargs)

        wrapper.__annotations__ = resolved_annotations
        wrapper.__signature__ = resolved_signature  # type: ignore[attr-defined]
        return wrapper

    return decorator


def rate_limit_by_user(
    requests: int = 60,
    window: int = 60,
    key_prefix: str = "ratelimit",
    fail_closed_on_cache_error: bool = False,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """按用户限流(已认证用户按 user.id,匿名按 IP)。"""

    def key_func(request: HttpRequest) -> str:
        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False):
            return f"user:{user.id}"
        return client_ip_key(request)

    limiter = RateLimiter(
        requests=requests,
        window=window,
        key_prefix=key_prefix,
        fail_closed_on_cache_error=fail_closed_on_cache_error,
    )
    return rate_limit(requests=requests, window=window, key_func=key_func, limiter=limiter)


#: 计数层故障时独立 fail-closed 的限流档位（登录/注册/密码重置、管理员敏感配置）。
_FAIL_CLOSED_RATE_LIMIT_KINDS = frozenset({"AUTH", "ADMIN"})


def _is_fail_closed_kind(kind: str) -> bool:
    """该限流档位是否属于计数故障时必须拒绝的敏感入口。"""
    return kind.upper() in _FAIL_CLOSED_RATE_LIMIT_KINDS


def client_ip_key(request: HttpRequest) -> str:
    """匿名按 IP 的限流标识（与 ``rate_limit_by_user`` 的匿名桶同口径）。"""
    return f"ip:{RateLimiter().get_client_ip(request)}"


def ip_rate_limiter_from_settings(kind: str) -> RateLimiter:
    """构造普通 Django 视图用的按 IP+路径限流器（读 RATE_LIMIT 档位配置）。

    ``rate_limit_from_settings`` 的装饰器面向首参是 ``request`` 的函数；CBV 的
    ``dispatch`` / 入口里直接调用 ``is_allowed`` / ``ais_allowed`` 时用本函数拿同一
    档位阈值与计数策略（含 AUTH/ADMIN 独立 fail-closed）。默认 key 为
    ``<key_prefix>:<md5(ip:path)>:<bucket>``，每个入口独立计数。
    """
    requests, window = get_rate_limit_config(kind, fallback_requests=100, fallback_window=60)
    key_prefix = "ratelimit" if kind.upper() == "AUTH" else f"ratelimit:{kind.lower()}"
    return RateLimiter(
        requests=requests,
        window=window,
        key_prefix=key_prefix,
        fail_closed_on_cache_error=_is_fail_closed_kind(kind),
    )


def rate_limit_exceeded_response(info: dict[str, int]) -> HttpResponse:
    """普通 Django 视图超限时的 429 响应（带 Retry-After，不发 Ninja 异常）。"""
    wait_seconds = max(0, int(info.get("reset", 0)) - int(time.time()))
    response = HttpResponse(f"请求过于频繁,请 {wait_seconds} 秒后重试", status=429)
    response["Retry-After"] = str(wait_seconds)
    return response


def rate_limit_from_settings(
    kind: str, *, by_user: bool = True, key_func: Callable[[HttpRequest], str] | None = None
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    requests, window = get_rate_limit_config(kind, fallback_requests=100, fallback_window=60)
    # AUTH/ADMIN 属敏感入口：即便全局 FACHUAN_RL_FAIL_OPEN=1（可用性取舍），
    # cache/计数故障时也独立 fail-closed，避免暴力猜密码/枚举在故障期间无限放行。
    fail_closed = _is_fail_closed_kind(kind)
    if by_user:
        # 每个 kind 独立计数桶：否则所有 by_user 端点共用默认前缀 ratelimit 的同一个
        # md5 键，AUTH/LLM/EXPORT/UPLOAD/TASK 在同一 60s 窗口互相消耗额度。
        # AUTH 沿用裸前缀以保持历史键格式（清桶脚本按 ratelimit:<md5> 删键）。
        key_prefix = "ratelimit" if kind.upper() == "AUTH" else f"ratelimit:{kind.lower()}"
        return rate_limit_by_user(
            requests=requests,
            window=window,
            key_prefix=key_prefix,
            fail_closed_on_cache_error=fail_closed,
        )
    limiter = RateLimiter(requests=requests, window=window, fail_closed_on_cache_error=fail_closed)
    return rate_limit(requests=requests, window=window, key_func=key_func, limiter=limiter)
