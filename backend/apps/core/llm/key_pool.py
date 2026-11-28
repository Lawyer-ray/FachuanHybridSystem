"""单平台多 Key 槽位管理（支持 Redis 原子租约 + 进程内降级）。

供 ``OpenAICompatibleBackend``、检索通道（``firm_search``）及中央 HTTP ``KeyBroker`` 共用，
统一「每 Key 并发上限 + 有界等待 + 失败冷却」的语义，避免各调用点各自实现一套轮询规则。

## 跨进程并发记账（Redis ZSET 原子租约）

旧实现只在进程内记 ``_active``，并靠 ``FACHUAN_LLM_PROCESS_COUNT`` 把上限往下折算。
一旦进程数超过单 Key 并发上限（例如 ``concurrency_per_key=3`` 且进程数 ≥ 4），
``max(1, 3 // N) == 1`` 会让总上限反升成 ``1 × N > 3``，数学上无法避免 429。

现在当 Redis 可用（Django RedisCache 或 ``FACHUAN_KEY_BROKER_REDIS_URL``）时：

- ``acquire_slot`` / ``aacquire_slot`` 走 :mod:`apps.core.llm.redis_lease` 的原子 Lua 脚本，
  在全局共享的 ``llm:lease:{provider}:{key_id}`` ZSET 上按**完整 ``concurrency_per_key``**
  （不再按进程数折算）占槽；
- 全槽位占满时进入**有界等待**（默认 ``FACHUAN_KEY_WAIT_SECONDS=15`` 秒，异步路径非阻塞
  ``asyncio.sleep``），严控不顶穿网关；若关闭严格模式（``FACHUAN_KEY_STRICT_LIMIT=0``）
  才在等待超时后退回超限 best-effort；
- 每条租约自带独立 ``lease_id`` 与 TTL（崩溃/回收自动过期清理），长流式请求支持
  :meth:`KeyPool.renew_slot` 续期；
- 未配 Redis（本地 LocMem / 单测）或 Redis 抖动时自动 fail-open 退化为进程内记账
  （此时仍沿用 :func:`effective_limit` 按进程数保守折算）。

## 什么错误才算「这把 Key 坏了」（2026-11-21 对齐 LiteLLM 后的定案）

- 只有 429/401/402/403/404/408 与 5xx 以及传输层超时/断连才算 Key 侧故障并计入冷却；
- 其余 4XX（400/413/422 等客户端错）一律不冷却、不换 Key 重放；
- 默认连续 ``FAILS_BEFORE_COOLDOWN=2`` 次才冷却；
- 冷却时长可被 ``retry-after`` 覆盖且夹在 ``[5, 300]`` 秒。

## 429 的口径：换 Key，不换模型

- 调用方的 Key 循环遇到 429 换下一把 Key 重试，次数上限是 :meth:`KeyPool.attempt_budget`；
- ``retry-after`` 只用来定冷却时长（:func:`cooldown_hint`），不在请求线程里盲等；
- 所有候选 Key 都因 429 冷却或全池饱和超时时，调用方报状态码 429 的限流错误，
  ``gateway_profile.is_retryable`` 对它返回 ``False``，不会被降级链悄悄换模型。
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import httpx

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.llm import redis_lease

logger = logging.getLogger(__name__)

#: 限流状态码（见模块 docstring「429 的口径」）。
RATE_LIMIT_STATUS = 429

#: 冷却原因里标注状态码的前缀（``HTTP 429 · ...``）。跨进程冷却只存原因字符串，
#: :meth:`KeyPool.rate_limited` 靠它认出「别的进程判的也是限流」。
_STATUS_REASON_PREFIX = "HTTP "

#: 只有这些状态码说明「这把 Key 本身有问题」，才值得冷却（LiteLLM 白名单微调版）。
#: 403 纳入的理由：律所网关按 Key 授权模型，403 = 这把 Key 没有该模型权限。
COOLABLE_STATUS: frozenset[int] = frozenset({401, 402, 403, 404, 408, 429})

#: rpm/tpm 的执行模式：默认**只观测不拒绝**（记日志 + 快照），确认阈值合理后再开。
ENFORCE_ENV = "FACHUAN_KEY_RATE_LIMIT_ENFORCE"

#: 分布式租约默认 TTL（秒）：进程异常退出后的最大槽位回收延迟；长请求可按 timeout 覆盖或续期。
LEASE_TTL_ENV = "FACHUAN_KEY_LEASE_TTL_SECONDS"
#: 分布式模式下全池满载时的最大等待秒数（有界排队，防止瞬间溢出顶穿网关吃 60s 冷却）。
WAIT_SECONDS_ENV = "FACHUAN_KEY_WAIT_SECONDS"
#: 分布式模式下满载等待超时后是否严格拒绝（1 = 报 429 背压；0 = 超限 best-effort 硬发）。
STRICT_LIMIT_ENV = "FACHUAN_KEY_STRICT_LIMIT"

#: 饱和状态记忆窗口（秒）：刚因满槽超时返回 ``None`` 后，调用方据此区分「限流/满载」与「无 Key」。
_BUSY_REMEMBER_SECONDS = 5.0

#: 无状态码的异常里，只有「网络/超时」这类可能是 Key 侧问题。
_TRANSPORT_ERROR_NAMES: frozenset[str] = frozenset(
    {
        "APITimeoutError",
        "APIConnectionError",
        "InternalServerError",
        "TimeoutException",
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "ReadError",
        "WriteTimeout",
        "PoolTimeout",
        "RemoteProtocolError",
    }
)


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(low, min(float(raw), high))
    except ValueError:
        logger.warning("%s 不是数字（%r），按默认 %s 处理", name, raw, default)
        return default


def _env_int(name: str, default: int, low: int, high: int) -> int:
    return int(_env_float(name, float(default), float(low), float(high)))


def key_lease_ttl_seconds() -> float:
    """单条分布式租约默认 TTL（秒）。"""
    return _env_float(LEASE_TTL_ENV, redis_lease.DEFAULT_LEASE_TTL_SECONDS, 10.0, 600.0)


def key_wait_seconds() -> float:
    """分布式模式下全池满载时的默认排队上限（秒）。"""
    return _env_float(WAIT_SECONDS_ENV, 15.0, 0.0, 120.0)


def strict_limit_enabled() -> bool:
    """分布式模式下是否严格遵守每 Key 并发上限（默认 True，防顶穿网关）。"""
    raw = (os.getenv(STRICT_LIMIT_ENV) or "").strip().lower()
    if not raw:
        return True
    return raw not in {"0", "false", "no", "off"}


def _exception_status(exc: BaseException | None) -> int | None:
    """沿异常链找 HTTP 状态码（SDK 常把它挂在 ``.status_code`` 或 ``.response``）。"""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        status = getattr(current, "status_code", None)
        if isinstance(status, int):
            return status
        response = getattr(current, "response", None)
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            return code
        current = current.__cause__ or current.__context__
    return None


def rate_limit_enforce() -> bool:
    """rpm/tpm 是否**真的拒绝**（否则只观测）。"""
    return (os.getenv(ENFORCE_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


def is_key_fault(exc: BaseException | None) -> bool:
    """这个异常是否该算在「Key 头上」（→ 冷却 + 换下一把）。"""
    if exc is None:
        return True
    status = _exception_status(exc)
    if status is not None:
        return status in COOLABLE_STATUS or status >= 500
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError)):
        return True
    return type(exc).__name__ in _TRANSPORT_ERROR_NAMES


def is_rate_limited(exc: BaseException | None) -> bool:
    """这个异常是不是限流（429，沿异常链找状态码）。"""
    return _exception_status(exc) == RATE_LIMIT_STATUS


def cooldown_hint(exc: BaseException | None) -> float | None:
    """从 ``retry-after`` 头取建议冷却秒数（夹在 ``[5, 300]``）；取不到返回 ``None``。"""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        hint = _retry_after_of(current)
        if hint is not None:
            return hint
        current = current.__cause__ or current.__context__
    return None


#: 单 Key 平台遇 429 时「等一次再试」的等待上限（秒）。
RATE_LIMIT_WAIT_MAX_SECONDS = 10.0
#: 网关没给 ``retry-after`` 时的等待秒数。
RATE_LIMIT_WAIT_DEFAULT_SECONDS = 2.0


def rate_limit_wait_seconds(exc: BaseException | None) -> float | None:
    """单 Key 遇 429 时该等多久再试一次；``None`` = 不值得等（直接报限流）。"""
    if not is_rate_limited(exc):
        return None
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        headers = getattr(getattr(current, "response", None), "headers", None)
        raw = headers.get("retry-after") if headers else None
        if raw:
            try:
                seconds = max(0.0, float(str(raw).strip()))
            except ValueError:
                break
            return seconds if seconds <= RATE_LIMIT_WAIT_MAX_SECONDS else None
        current = current.__cause__ or current.__context__
    return RATE_LIMIT_WAIT_DEFAULT_SECONDS


def _retry_after_of(exc: BaseException) -> float | None:
    """单个异常自身响应头里的 ``retry-after``（不沿链）。"""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("x-ratelimit-reset-requests")
    if not raw:
        return None
    try:
        seconds = float(str(raw).strip())
    except ValueError:
        return None
    return max(5.0, min(seconds, 300.0))


#: 仅在**无 Redis、退化为进程内记账**时的保守折算因子。
#: 配了 Redis 后全局共享租约池，不再按进程数向下折算并发上限。
PROCESS_COUNT_ENV = "FACHUAN_LLM_PROCESS_COUNT"


def process_count() -> int:
    raw = (os.getenv(PROCESS_COUNT_ENV) or "").strip()
    if not raw:
        return 1
    try:
        return max(1, min(int(raw), 32))
    except ValueError:
        logger.warning("%s=%r 不是整数，按 1 个进程处理", PROCESS_COUNT_ENV, raw)
        return 1


def effective_limit(configured: int) -> int:
    """把「每 Key 并发上限」按进程数折算成进程内兜底槽位数（仅无 Redis 降级时使用）。"""
    if configured <= 0:
        return 0
    return max(1, int(configured) // process_count())


@dataclass(frozen=True)
class SlotLease:
    """单次请求持有的 Key 槽位租约（支持 Redis 精确释放与续期）。"""

    index: int
    key: str
    lease_id: str = ""
    zset_key: str = ""
    expires_at: float = 0.0
    distributed: bool = False
    over_limit: bool = False

    def __repr__(self) -> str:
        # 绝不打印明文 key
        return (
            f"SlotLease(index={self.index}, lease_id={self.lease_id[:8]!r}, "
            f"distributed={self.distributed}, over_limit={self.over_limit})"
        )


def _backoff_interval(attempt: int) -> float:
    """有界排队时的抖动轮询间隔（25ms → 50ms → 80ms，避免惊群）。"""
    base = 0.025 if attempt < 2 else (0.05 if attempt < 6 else 0.08)
    return base + random.uniform(0.0, 0.02)  # nosec B311 - 非安全用途抖动


class KeyPool:
    """单平台多 Key 槽位管理：按模型过滤候选、Redis 原子租约、每 Key 并发上限、失败冷却。

    - Redis 可用且提供 ``provider`` 名时，走跨进程原子租约（按完整 ``configured_limit`` 限流）；
    - Redis 不可用（单测/本地 LocMem）时，自动退化为进程内记账（按 ``limit`` 限流）；
    - 并发上限为 0 表示不限制；
    - 失败后的 ``(Key, 模型)`` 组合进入冷却，冷却**按组合而非按 Key** 记账；
    - ``scopes`` 为 ``{key: [model, ...]}``，未出现的 Key 表示不限模型。
    """

    #: 冷却秒数。30 是保守默认；命中 429 的 ``retry-after`` 时以网关给的为准。
    COOLDOWN_SECONDS: float = _env_float("FACHUAN_KEY_COOLDOWN_SECONDS", 30.0, 5.0, 300.0)
    #: 连续多少次「Key 侧失败」才冷却（LiteLLM ``allowed_fails`` 的同族语义）。
    FAILS_BEFORE_COOLDOWN: int = _env_int("FACHUAN_KEY_FAILS_BEFORE_COOLDOWN", 2, 1, 10)
    #: 一次请求最多换几把 Key（与候选 Key 数取小，见 :meth:`attempt_budget`）。
    MAX_KEY_ATTEMPTS: int = _env_int("FACHUAN_KEY_MAX_ATTEMPTS", 4, 1, 32)

    def __init__(
        self,
        keys: list[str],
        concurrency_per_key: int = 0,
        scopes: dict[str, list[str]] | None = None,
        provider: str = "",
        *,
        scale_local_limit: bool = False,
    ) -> None:
        #: 平台名：跨进程 Key 健康与 Redis 租约的一维键。
        self.provider = (provider or "").strip()
        self.keys = list(keys)
        #: 平台原始配置的每 Key 并发上限（Redis 分布式模式下按此原值全局执行）。
        self.configured_limit = max(0, int(concurrency_per_key or 0))
        #: 进程内降级时的单进程上限（仅无 Redis 时启用 ``effective_limit`` 折算）。
        self.limit = effective_limit(self.configured_limit) if scale_local_limit else self.configured_limit
        self.scopes: dict[str, list[str]] = {key: list(models) for key, models in (scopes or {}).items()}
        self._active = [0] * len(self.keys)
        self._failed_until: dict[tuple[int, str], float] = {}
        self._fails: dict[tuple[int, str], int] = {}
        self._reason: dict[tuple[int, str], str] = {}
        self._cool_status: dict[tuple[int, str], int] = {}
        self._cursor = 0
        self._window: dict[int, deque[tuple[float, int]]] = {}
        self._rpm_limit = 0
        self._tpm_limit = 0
        self._lock = threading.Lock()
        #: 兼容旧式 ``acquire() -> int`` / ``release(idx)`` 的租约栈。
        self._legacy_leases: dict[int, deque[SlotLease]] = {}
        #: 预计算的跨进程 Key 摘要缓存（延迟初始化，避免热路径反复做 PBKDF2）。
        self._key_ids: list[str] | None = None
        #: 记录最近一次因「全槽满载超时」返回 ``None`` 的时刻（按模型）。
        self._last_busy: dict[str, float] = {}

    def _ensure_key_ids(self) -> list[str]:
        if self._key_ids is None:
            self._key_ids = [redis_lease.derive_key_id(key) for key in self.keys]
        return self._key_ids

    def configure_limits(self, *, rpm: int = 0, tpm: int = 0) -> None:
        """设置该池的 rpm/tpm 上限（0 = 不限）。由 ``shared_pool`` 按平台配置注入。"""
        self._rpm_limit = max(0, int(rpm or 0))
        self._tpm_limit = max(0, int(tpm or 0))

    def _prune_window(self, idx: int, now: float) -> None:
        """丢掉 60 秒以前的样本（在 append 之前独立修剪，防无界增长）。"""
        window = self._window.get(idx)
        if not window:
            return
        cutoff = now - 60.0
        while window and window[0][0] < cutoff:
            window.popleft()

    def _window_totals(self, idx: int, now: float) -> tuple[int, int]:
        """该 Key 最近 60 秒的 ``(请求数, tokens)``（顺手清掉过期样本）。"""
        window = self._window.get(idx)
        if not window:
            return 0, 0
        cutoff = now - 60.0
        while window and window[0][0] < cutoff:
            window.popleft()
        return len(window), sum(tokens for _, tokens in window)

    def rate_snapshot(self) -> list[dict[str, Any]]:
        """各 Key 的 60 秒窗口用量（只读；用于诊断与「观察模式」日志）。"""
        now = time.monotonic()
        with self._lock:
            rows = []
            for idx in range(len(self.keys)):
                requests, tokens = self._window_totals(idx, now)
                if requests or tokens:
                    rows.append({"index": idx + 1, "requests_60s": requests, "tokens_60s": tokens})
            return rows

    def _over_limit(self, idx: int, now: float) -> str:
        """该 Key 是否超 rpm/tpm；返回原因（未超返空串）。"""
        if not (self._rpm_limit or self._tpm_limit):
            return ""
        requests, tokens = self._window_totals(idx, now)
        if self._rpm_limit and requests >= self._rpm_limit:
            return f"rpm {requests}/{self._rpm_limit}"
        if self._tpm_limit and tokens >= self._tpm_limit:
            return f"tpm {tokens}/{self._tpm_limit}"
        return ""

    def _eligible(self, model: str) -> list[int]:
        """返回可用于该模型的 Key 下标（未声明白名单的 Key 视为不限模型）。"""
        used = (model or "").strip()
        if not used:
            return list(range(len(self.keys)))
        return [i for i, key in enumerate(self.keys) if not self.scopes.get(key) or used in self.scopes[key]]

    def has_key_for(self, model: str = "") -> bool:
        """是否存在可用于该模型的 Key（不校验并发与冷却状态）。"""
        return bool(self._eligible(model))

    def candidate_count(self, model: str = "") -> int:
        """可用于该模型的 Key 数（不看冷却与并发）。"""
        return len(self._eligible((model or "").strip()))

    def attempt_budget(self, model: str = "") -> int:
        """一次请求在同一模型上最多换几把 Key：``min(候选 Key 数, MAX_KEY_ATTEMPTS)``，至少 1。"""
        return max(1, min(len(self._eligible((model or "").strip())), self.MAX_KEY_ATTEMPTS))

    def saturated(self, model: str = "") -> bool:
        """该模型最近是否因「跨进程全部槽位满载且等待超时」而未拿到 Key。"""
        used = (model or "").strip()
        with self._lock:
            ts = self._last_busy.get(used, 0.0)
        return ts > 0.0 and (time.monotonic() - ts) <= _BUSY_REMEMBER_SECONDS

    def rate_limited(self, model: str = "") -> bool:
        """可用于该模型的 Key 是否**全部**因限流（429）处于冷却，或全池满载超时。"""
        used = (model or "").strip()
        if self.saturated(used):
            return True
        shared = self._shared_cooling()
        rate_tag = f"{_STATUS_REASON_PREFIX}{RATE_LIMIT_STATUS}"
        with self._lock:
            candidates = self._eligible(used)
            if not candidates:
                return False
            now = time.monotonic()
            for idx in candidates:
                key = (idx, used)
                if self._failed_until.get(key, 0.0) > now:
                    if self._cool_status.get(key) != RATE_LIMIT_STATUS:
                        return False
                    continue
                health = shared.get(self.keys[idx])
                if health is not None and rate_tag in str(getattr(health, "reason", "") or ""):
                    continue
                return False
            return True

    def _healthy_candidates(self, used: str, shared: dict[str, Any]) -> tuple[list[int], bool]:
        """筛出当前可参选的下标列表，以及是否存在未冷却但受共享冷却过滤的 Key。"""
        now = time.monotonic()
        enforce = rate_limit_enforce()
        candidates = self._eligible(used)
        healthy: list[int] = []
        any_local_alive = False
        for idx in candidates:
            if self._failed_until.get((idx, used), 0.0) > now:
                continue
            any_local_alive = True
            if self.keys[idx] in shared:
                continue
            if enforce and self._over_limit(idx, now):
                continue
            healthy.append(idx)
        return healthy, any_local_alive

    def _record_window_acquire(self, idx: int) -> None:
        now = time.monotonic()
        self._active[idx] += 1
        self._prune_window(idx, now)
        self._window.setdefault(idx, deque()).append((now, 0))
        over = self._over_limit(idx, now)
        if over and not rate_limit_enforce():
            logger.info("Key rpm/tpm 观察：第 %d 把超限（%s），当前仅记录不拒绝", idx + 1, over)

    def _try_acquire_redis_once(
        self,
        used: str,
        *,
        lease_ttl: float,
        allow_over_limit: bool,
    ) -> tuple[bool, bool, SlotLease | None]:
        """单次尝试从 Redis 原子占槽。

        Returns:
            ``(backend_ok, has_healthy, lease)``：
            - ``backend_ok=False``：Redis 不可用，调用方回退进程内；
            - ``has_healthy=False``：无可用健康候选（全冷却或无授权），无需继续等待；
            - ``lease is None`` 且 ``has_healthy=True``：全部健康 Key 均已达并发上限。
        """
        shared = self._shared_cooling()
        with self._lock:
            healthy_indices, _ = self._healthy_candidates(used, shared)
            if not healthy_indices:
                return True, False, None
            key_ids = self._ensure_key_ids()
            healthy_keys = [self.keys[i] for i in healthy_indices]
            healthy_ids = [key_ids[i] for i in healthy_indices]

        backend_ok, acquired = redis_lease.acquire_one(
            self.provider,
            healthy_keys,
            limit=self.configured_limit,
            ttl=lease_ttl,
            allow_over_limit=allow_over_limit,
            key_ids=healthy_ids,
        )
        if not backend_ok:
            return False, True, None
        if acquired is None:
            return True, True, None

        idx = healthy_indices[acquired.candidate_pos]
        with self._lock:
            self._last_busy.pop(used, None)
            self._record_window_acquire(idx)
        return (
            True,
            True,
            SlotLease(
                index=idx,
                key=self.keys[idx],
                lease_id=acquired.lease_id,
                zset_key=acquired.zset_key,
                expires_at=acquired.expires_at,
                distributed=True,
                over_limit=acquired.over_limit,
            ),
        )

    def _acquire_local(self, used: str) -> SlotLease | None:
        """进程内兜底占槽（仅无 Redis 或 Redis 异常时使用）。"""
        shared = self._shared_cooling()
        with self._lock:
            candidates = self._eligible(used)
            total = len(candidates)
            if total == 0:
                return None
            now = time.monotonic()
            for _ in range(total):
                idx = candidates[self._cursor % total]
                self._cursor += 1
                if self._failed_until.get((idx, used), 0.0) > now:
                    continue
                if self.keys[idx] in shared:
                    continue
                if rate_limit_enforce() and self._over_limit(idx, now):
                    continue
                if self.limit and self._active[idx] >= self.limit:
                    continue
                self._record_window_acquire(idx)
                return SlotLease(index=idx, key=self.keys[idx], distributed=False)
            for ignore_shared in (False, True):
                for _ in range(total):
                    idx = candidates[self._cursor % total]
                    self._cursor += 1
                    if self._failed_until.get((idx, used), 0.0) > now:
                        continue
                    if not ignore_shared and self.keys[idx] in shared:
                        continue
                    self._record_window_acquire(idx)
                    return SlotLease(index=idx, key=self.keys[idx], distributed=False, over_limit=True)
            return None

    def _can_use_distributed(self) -> bool:
        return bool(self.provider and self.keys and redis_lease.redis_leases_available())

    def acquire_slot(
        self,
        model: str = "",
        *,
        timeout: float | None = None,
        lease_ttl: float | None = None,
    ) -> SlotLease | None:
        """同步占一个槽位并返回 :class:`SlotLease`（支持 Redis 原子租约 + 有界等待）。"""
        used = (model or "").strip()
        if not self._can_use_distributed():
            return self._acquire_local(used)

        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        wait_budget = key_wait_seconds() if timeout is None else max(0.0, float(timeout))
        deadline = time.monotonic() + wait_budget
        strict = strict_limit_enabled()
        attempt = 0

        while True:
            backend_ok, has_healthy, lease = self._try_acquire_redis_once(used, lease_ttl=ttl, allow_over_limit=False)
            if not backend_ok:
                return self._acquire_local(used)
            if lease is not None:
                return lease
            if not has_healthy:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(_backoff_interval(attempt), remaining))
            attempt += 1

        if not strict:
            backend_ok, _, lease = self._try_acquire_redis_once(used, lease_ttl=ttl, allow_over_limit=True)
            if not backend_ok:
                return self._acquire_local(used)
            return lease

        with self._lock:
            self._last_busy[used] = time.monotonic()
        logger.warning(
            "Key 池全槽满载且等待 %.1fs 超时：provider=%s model=%s limit=%d keys=%d",
            wait_budget,
            self.provider,
            used or "*",
            self.configured_limit,
            len(self.keys),
        )
        return None

    async def aacquire_slot(
        self,
        model: str = "",
        *,
        timeout: float | None = None,
        lease_ttl: float | None = None,
    ) -> SlotLease | None:
        """异步占一个槽位（等待期间用 ``asyncio.sleep``，绝不阻塞事件循环）。"""
        used = (model or "").strip()
        if not self._can_use_distributed():
            return self._acquire_local(used)

        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        wait_budget = key_wait_seconds() if timeout is None else max(0.0, float(timeout))
        deadline = time.monotonic() + wait_budget
        strict = strict_limit_enabled()
        attempt = 0

        while True:
            backend_ok, has_healthy, lease = self._try_acquire_redis_once(used, lease_ttl=ttl, allow_over_limit=False)
            if not backend_ok:
                return self._acquire_local(used)
            if lease is not None:
                return lease
            if not has_healthy:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(_backoff_interval(attempt), remaining))
            attempt += 1

        if not strict:
            backend_ok, _, lease = self._try_acquire_redis_once(used, lease_ttl=ttl, allow_over_limit=True)
            if not backend_ok:
                return self._acquire_local(used)
            return lease

        with self._lock:
            self._last_busy[used] = time.monotonic()
        logger.warning(
            "Key 池全槽满载且异步等待 %.1fs 超时：provider=%s model=%s limit=%d keys=%d",
            wait_budget,
            self.provider,
            used or "*",
            self.configured_limit,
            len(self.keys),
        )
        return None

    def renew_slot(self, lease: SlotLease, *, lease_ttl: float | None = None) -> bool:
        """为正在进行的长请求续期 Redis 租约。"""
        if not lease.distributed or not lease.lease_id:
            return False
        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        return redis_lease.renew_lease(lease.zset_key, lease.lease_id, ttl=ttl)

    def acquire(self, model: str = "") -> int | None:
        """兼容入口：占用一个 Key 并返回下标；无候选或全部冷却/满载超时返回 ``None``。"""
        lease = self.acquire_slot(model)
        if lease is None:
            return None
        if lease.distributed:
            with self._lock:
                self._legacy_leases.setdefault(lease.index, deque()).append(lease)
        return lease.index

    def release_slot(
        self,
        lease: SlotLease,
        *,
        success: bool,
        model: str = "",
        error: BaseException | None = None,
        cooldown_seconds: float | None = None,
        tokens: int = 0,
    ) -> None:
        """精确释放由 :meth:`acquire_slot` / :meth:`aacquire_slot` 返回的租约。"""
        if lease.distributed and lease.lease_id:
            redis_lease.release_lease(lease.zset_key, lease.lease_id)
        self._release_bookkeeping(
            lease.index,
            success=success,
            model=model,
            error=error,
            cooldown_seconds=cooldown_seconds,
            tokens=tokens,
        )

    def release(
        self,
        idx: int,
        *,
        success: bool,
        model: str = "",
        error: BaseException | None = None,
        cooldown_seconds: float | None = None,
        tokens: int = 0,
    ) -> None:
        """归还槽位，并按失败类型决定是否冷却该 ``(Key, 模型)``。"""
        legacy_lease: SlotLease | None = None
        with self._lock:
            stack = self._legacy_leases.get(idx)
            if stack:
                legacy_lease = stack.popleft()
        if legacy_lease is not None and legacy_lease.distributed and legacy_lease.lease_id:
            redis_lease.release_lease(legacy_lease.zset_key, legacy_lease.lease_id)
        self._release_bookkeeping(
            idx,
            success=success,
            model=model,
            error=error,
            cooldown_seconds=cooldown_seconds,
            tokens=tokens,
        )

    def _release_bookkeeping(
        self,
        idx: int,
        *,
        success: bool,
        model: str = "",
        error: BaseException | None = None,
        cooldown_seconds: float | None = None,
        tokens: int = 0,
    ) -> None:
        used = (model or "").strip()
        key = (idx, used)
        with self._lock:
            if 0 <= idx < len(self._active):
                self._active[idx] = max(0, self._active[idx] - 1)
            api_key = self.keys[idx] if 0 <= idx < len(self.keys) else ""
            if tokens > 0 and 0 <= idx < len(self.keys):
                window = self._window.setdefault(idx, deque())
                window.append((time.monotonic(), int(tokens)))
            if success:
                self._failed_until.pop(key, None)
                self._fails.pop(key, None)
                self._reason.pop(key, None)
                self._cool_status.pop(key, None)
                self._clear_shared(api_key)
                return
            if not is_key_fault(error):
                self._reason[key] = f"non-key: {type(error).__name__ if error else 'unknown'}"
                return
            strikes = self._fails.get(key, 0) + 1
            if strikes < self.FAILS_BEFORE_COOLDOWN:
                self._fails[key] = strikes
                self._reason[key] = f"失败 {strikes}/{self.FAILS_BEFORE_COOLDOWN}"
                return
            seconds = cooldown_seconds if cooldown_seconds is not None else self.COOLDOWN_SECONDS
            self._failed_until[key] = time.monotonic() + max(1.0, seconds)
            self._fails.pop(key, None)
            status = _exception_status(error)
            label = f"{type(error).__name__ if error else '失败'}（冷却 {seconds:.0f}s）"
            if status is None:
                self._cool_status.pop(key, None)
                self._reason[key] = label
            else:
                self._cool_status[key] = status
                self._reason[key] = f"{_STATUS_REASON_PREFIX}{status} · {label}"
            self._mark_shared(api_key, seconds, self._reason[key])

    def _shared_cooling(self) -> dict[str, Any]:
        """别的进程判定的冷却 Key（fail-open：读不到就当全健康）。"""
        if not self.provider or not self.keys:
            return {}
        try:
            from apps.core.llm.key_health import cooling_map

            return dict(cooling_map(self.provider, self.keys))
        except CACHE_ERRORS:  # pragma: no cover - 缓存/Django 不可用时降级为进程内
            logger.debug("跨进程 Key 健康不可用，仅用进程内冷却", exc_info=True)
            return {}

    def _mark_shared(self, api_key: str, seconds: float, reason: str) -> None:
        if not self.provider or not api_key:
            return
        try:
            from apps.core.llm.key_health import mark_cooling

            mark_cooling(self.provider, api_key, seconds, reason)
        except CACHE_ERRORS:  # pragma: no cover
            logger.debug("写跨进程 Key 健康失败", exc_info=True)

    def _clear_shared(self, api_key: str) -> None:
        if not self.provider or not api_key:
            return
        try:
            from apps.core.llm.key_health import clear_cooling

            clear_cooling(self.provider, api_key)
        except CACHE_ERRORS:  # pragma: no cover
            logger.debug("清跨进程 Key 健康失败", exc_info=True)

    def is_cooling(self, idx: int, model: str = "") -> bool:
        """该 ``(Key, 模型)`` 组合是否处于失败冷却中。"""
        with self._lock:
            return self._failed_until.get((idx, (model or "").strip()), 0.0) > time.monotonic()

    @property
    def active_counts(self) -> list[int]:
        """各 Key 当前占用的槽位数（Redis 可用时返回全集群跨进程在飞数，否则返回进程内计数）。"""
        if self.provider and self.keys:
            remote = redis_lease.inflight_counts(self.provider, self.keys, key_ids=self._ensure_key_ids())
            if remote is not None:
                return remote
        with self._lock:
            return list(self._active)

    def snapshot(self) -> list[dict[str, Any]]:
        """冷却/失败的只读快照（**不含 key 明文**，只用下标，供 Admin/日志/Broker 观测）。"""
        now = time.monotonic()
        active = self.active_counts
        with self._lock:
            rows: list[dict[str, Any]] = []
            keys = set(self._failed_until) | set(self._reason) | set(self._fails)
            for idx, model in sorted(keys):
                until = self._failed_until.get((idx, model), 0.0)
                rows.append(
                    {
                        "index": idx + 1,
                        "model": model or "*",
                        "active": active[idx] if 0 <= idx < len(active) else 0,
                        "cooling": until > now,
                        "cooling_remaining": round(max(0.0, until - now), 1),
                        "fails": self._fails.get((idx, model), 0),
                        "reason": self._reason.get((idx, model), ""),
                    }
                )
            return rows


# ─── 进程级池注册表 ──────────────────────────────────────────────────────────

_shared_pools: dict[tuple[Any, ...], KeyPool] = {}
_shared_pools_lock = threading.Lock()


def _pool_cache_key(
    name: str,
    keys: list[str],
    concurrency_per_key: int,
    scopes: dict[str, list[str]] | None,
) -> tuple[Any, ...]:
    """池的内容寻址键：配置变了就换池，配置没变就复用同一个池。"""
    return (
        name,
        tuple(keys),
        max(0, int(concurrency_per_key or 0)),
        tuple(sorted((key, tuple(models)) for key, models in (scopes or {}).items())),
    )


def shared_pool(
    name: str,
    keys: list[str],
    concurrency_per_key: int = 0,
    scopes: dict[str, list[str]] | None = None,
    *,
    rpm_limit: int = 0,
    tpm_limit: int = 0,
) -> KeyPool:
    """返回进程内共享的 Key 池，按配置内容寻址（Redis 可用时跨进程共享同一组租约 ZSET）。"""
    cache_key = _pool_cache_key(name, keys, concurrency_per_key, scopes)
    with _shared_pools_lock:
        pool = _shared_pools.get(cache_key)
        if pool is None:
            for stale in [k for k in _shared_pools if k[0] == name]:
                del _shared_pools[stale]
            pool = KeyPool(
                keys,
                concurrency_per_key,
                scopes,
                provider=name,
                scale_local_limit=True,
            )
            pool.configure_limits(rpm=rpm_limit, tpm=tpm_limit)
            _shared_pools[cache_key] = pool
        return pool


def reset_shared_pools() -> None:
    """清空进程级池注册表（仅供测试隔离使用）。"""
    with _shared_pools_lock:
        _shared_pools.clear()
