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
- 全槽位占满时进入**有界等待**（默认 ``FACHUAN_KEY_WAIT_SECONDS=15`` 秒），严控不顶穿网关；
  若关闭严格模式（``FACHUAN_KEY_STRICT_LIMIT=0``）才在等待超时后退回超限 best-effort；
- 满载等待默认接入**票据 + 定向唤醒**（``FACHUAN_KEY_FAIR_QUEUE=1``，置 0 退回纯退避轮询）：
  先来先到，释放方在同一次 RTT 内叫醒队首；唤醒只是提示，被叫醒者仍要重新抢槽，
  唤醒丢了最多退化成一次 ``_backoff_interval`` 轮询（TTL 回收的槽位没有释放事件，
  所以兜底轮询必须保留，见 :func:`_backoff_interval`）；
- 跨进程冷却表按池做 ``FACHUAN_KEY_COOLING_CACHE_SECONDS``（默认 1s）的进程内短缓存：
  满载重试不再每轮读一次 Redis；代价是**别的进程**刚写的冷却最坏迟到 1s 才在本进程
  的抢槽判定里生效（本进程写的冷却仍然即时，见 :meth:`KeyPool._shared_cooling`）；
- 每条租约自带独立 ``lease_id`` 与 TTL（崩溃/回收自动过期清理），长流式请求支持
  :meth:`KeyPool.renew_slot` 续期；异步调用方用 :meth:`KeyPool.arenew_slot` /
  :meth:`KeyPool.arelease_slot` / :meth:`KeyPool.aactive_counts`（内部只走 redis.asyncio，
  不再把同步 redis-py 的 RTT 钉在事件循环上）；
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
import uuid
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
#: 跨进程冷却表（``key_health.cooling_map``）的进程内短缓存秒数（0 = 关闭缓存，每轮真读）。
COOLING_CACHE_ENV = "FACHUAN_KEY_COOLING_CACHE_SECONDS"
#: 满载等待是否接入票据 + 定向唤醒（默认开；0 = 纯退避轮询）。
FAIR_QUEUE_ENV = "FACHUAN_KEY_FAIR_QUEUE"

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


def key_cooling_cache_seconds() -> float:
    """跨进程冷却表的进程内缓存 TTL（秒，夹 ``0..60``）；0 = 关闭缓存。

    默认 1s：冷却状态是「别的进程判的、秒级容忍」的信息，而满载时一次 acquire 会重试
    几十轮——每轮都读一次 N 把 Key 的 ``cache.get_many`` 会把 Redis 命令量直接翻倍。
    代价见 :meth:`KeyPool._shared_cooling` 的 docstring。
    """
    return _env_float(COOLING_CACHE_ENV, 1.0, 0.0, 60.0)


def fair_queue_enabled() -> bool:
    """满载等待是否接入票据 + 定向唤醒（默认 True；``0`` 退回纯退避轮询）。"""
    raw = (os.getenv(FAIR_QUEUE_ENV) or "").strip().lower()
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
    """有界排队时的抖动轮询间隔：25ms 起、指数增长、封顶 :data:`redis_lease.WAIT_BACKOFF_CAP_SECONDS`。

    为什么**必须**保留轮询：TTL 回收的槽位没有 ``release_lease`` 事件，也就没有定向唤醒，
    只等唤醒会让「崩溃进程留下的租约过期」永远不被发现。但兜底不该是 25ms 的固定节拍：
    那等于每个等待者对全池 N 把 Key 每秒重跑 40 次占槽脚本（N=100 时 ≈ 8k 条 Redis 命令/秒/人），
    谁重试得早谁拿到，长等位者还会被饿死。指数退避 + 1s 封顶把命中唤醒的等待压到一次 RTT，
    又保证最坏情况下 1s 内一定还有一次兜底尝试。封顶取 1.0s 还有一个硬约束：它必须
    **小于** redis 客户端的 ``socket_timeout``（2s），否则 ``BRPOP`` 先到的是读超时。
    """
    # 指数用 min(attempt, 16) 截断：2**1000 会让 int→float 直接 OverflowError。
    base = min(0.025 * (2.0 ** min(max(0, attempt), 16)), redis_lease.WAIT_BACKOFF_CAP_SECONDS)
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
        #: 跨进程冷却表的进程内短缓存：``provider -> (monotonic 抓取时刻, cooling_map)``。
        #: 缓存键必须含 provider：同一进程里不同平台的池共用这套代码，绝不能互相串读。
        self._shared_cooling_cache: dict[str, tuple[float, dict[str, Any]]] = {}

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
        healthy_indices, healthy_keys, healthy_ids = self._health_probe(used, shared)
        if not healthy_indices:
            return True, False, None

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
        return True, True, self._lease_from_acquired(used, healthy_indices, acquired)

    async def _atry_acquire_redis_once(
        self,
        used: str,
        *,
        lease_ttl: float,
        allow_over_limit: bool,
    ) -> tuple[bool, bool, SlotLease | None]:
        """:meth:`_try_acquire_redis_once` 的异步孪生（返回语义逐项相同）。

        唯一的区别是租约脚本走 ``await redis_lease.aacquire_one``：等待 RTT 的那几毫秒
        让出事件循环，而不是把整个 Broker 的 loop 钉住。健康判定与记账共用
        :meth:`_health_probe` / :meth:`_lease_from_acquired`，两条路径不可能漂成两套规则。
        """
        shared = await self._ashared_cooling()
        healthy_indices, healthy_keys, healthy_ids = self._health_probe(used, shared)
        if not healthy_indices:
            return True, False, None

        backend_ok, acquired = await redis_lease.aacquire_one(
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
        return True, True, self._lease_from_acquired(used, healthy_indices, acquired)

    def _health_probe(self, used: str, shared: dict[str, Any]) -> tuple[list[int], list[str], list[str]]:
        """锁内挑出可参与抢槽的健康候选，并算好租约参数（同步/异步共用）。"""
        with self._lock:
            healthy_indices, _ = self._healthy_candidates(used, shared)
            if not healthy_indices:
                return [], [], []
            key_ids = self._ensure_key_ids()
            return (
                healthy_indices,
                [self.keys[i] for i in healthy_indices],
                [key_ids[i] for i in healthy_indices],
            )

    def _lease_from_acquired(
        self,
        used: str,
        healthy_indices: list[int],
        acquired: redis_lease.AcquiredLease,
    ) -> SlotLease:
        """把 ``AcquiredLease`` 落成池内租约（同步/异步共用，含满载记忆清除与窗口计数）。"""
        idx = healthy_indices[acquired.candidate_pos]
        with self._lock:
            self._last_busy.pop(used, None)
            self._record_window_acquire(idx)
        return SlotLease(
            index=idx,
            key=self.keys[idx],
            lease_id=acquired.lease_id,
            zset_key=acquired.zset_key,
            expires_at=acquired.expires_at,
            distributed=True,
            over_limit=acquired.over_limit,
        )

    def _acquire_local(self, used: str) -> SlotLease | None:
        """进程内兜底占槽（仅无 Redis 或 Redis 异常时使用）。"""
        return self._acquire_local_with(used, self._shared_cooling())

    async def _aacquire_local(self, used: str) -> SlotLease | None:
        """:meth:`_acquire_local` 的异步孪生：冷却表读取走 ``_ashared_cooling``。

        降级路径同样不能在事件循环里读跨进程冷却表——它的缓存过期时要把唯一的同步读
        挪到线程池（见 :meth:`_ashared_cooling`）。
        """
        return self._acquire_local_with(used, await self._ashared_cooling())

    def _acquire_local_with(self, used: str, shared: dict[str, Any]) -> SlotLease | None:
        """进程内记账的选择逻辑（同步/异步共用，``shared`` 由调用方传入）。"""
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

    def _can_use_distributed_async(self) -> bool:
        """异步路径的可用性判定：只看 **redis.asyncio** 客户端，不碰同步客户端。

        不能用 :meth:`_can_use_distributed` 代替：它会调 ``get_redis_client()`` 建一个同步
        连接池，那就是异步路径上的第一笔同步 redis 依赖。
        """
        return bool(self.provider and self.keys and redis_lease.async_redis_leases_available())

    def acquire_slot(
        self,
        model: str = "",
        *,
        timeout: float | None = None,
        lease_ttl: float | None = None,
    ) -> SlotLease | None:
        """同步占一个槽位并返回 :class:`SlotLease`（支持 Redis 原子租约 + 有界等待）。

        开启公平排队（默认）时，满载等待期会先登记一张票据，之后每轮都 ``BRPOP`` 自己的
        唤醒通道而不是盲 ``sleep``：被叫醒立刻重抢，超时就按退避兜底。
        """
        used = (model or "").strip()
        if not self._can_use_distributed():
            return self._acquire_local(used)

        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        wait_budget = key_wait_seconds() if timeout is None else max(0.0, float(timeout))
        deadline = time.monotonic() + wait_budget
        strict = strict_limit_enabled()
        fair = fair_queue_enabled()
        attempt = 0
        waiter_id = ""
        try:
            while True:
                backend_ok, has_healthy, lease = self._try_acquire_redis_once(
                    used, lease_ttl=ttl, allow_over_limit=False
                )
                if not backend_ok:
                    return self._acquire_local(used)
                if lease is not None:
                    return lease
                if not has_healthy:
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                waiter_id = self._wait_for_slot(fair, waiter_id, attempt, remaining)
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
        finally:
            self._drop_waiter(waiter_id)

    def _wait_for_slot(self, fair: bool, waiter_id: str, attempt: int, remaining: float) -> str:
        """同步等待一轮，返回当前票据 ID（首次调用时登记，之后的调用原样传回）。

        票据只登记一次、``arrived_at`` 不再刷新（见 :func:`redis_lease.register_waiter`）：
        否则每次重试都把票据推到队尾，排队永不收敛。退避封顶是必须的兜底——TTL 回收的
        槽位没有任何释放事件，光等唤醒会永远睡着。
        """
        if fair and not waiter_id:
            waiter_id = uuid.uuid4().hex
            redis_lease.register_waiter(self.provider, waiter_id, time.time())
        pause = min(_backoff_interval(attempt), remaining)
        if waiter_id:
            redis_lease.wait_for_wake(self.provider, waiter_id, timeout=pause)
        else:
            time.sleep(pause)
        return waiter_id

    def _drop_waiter(self, waiter_id: str) -> None:
        """注销票据（任何出口都要调）：留下的 wake key 会白白叫醒下一个复用者。"""
        if waiter_id:
            redis_lease.unregister_waiter(self.provider, waiter_id)

    async def _adrop_waiter(self, waiter_id: str) -> None:
        """:meth:`_drop_waiter` 的异步孪生：异步路径收口时不允许再插一次同步 ``ZREM``。"""
        if waiter_id:
            await redis_lease.aunregister_waiter(self.provider, waiter_id)

    async def aacquire_slot(
        self,
        model: str = "",
        *,
        timeout: float | None = None,
        lease_ttl: float | None = None,
    ) -> SlotLease | None:
        """异步占一个槽位：抢槽/释放在事件循环上让出 RTT，不阻塞其他在飞请求。

        满载等待走 ``await redis_lease.await_for_wake``（定向唤醒）而不是 ``asyncio.sleep``；
        唤醒只是「有机会了」，被叫醒后仍要正常抢一次槽，所以丢唤醒不会死锁，只会退化成
        一次 ``_backoff_interval`` 兜底轮询。票据的登记/注销也走异步孪生
        （``aregister_waiter`` / ``aunregister_waiter``）：同步版会在满载那一刻让每个等待者
        各插一次同步 RTT，恰好把异步化要解决的串行化留在门口。
        """
        used = (model or "").strip()
        if not self._can_use_distributed_async():
            return await self._aacquire_local(used)

        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        wait_budget = key_wait_seconds() if timeout is None else max(0.0, float(timeout))
        deadline = time.monotonic() + wait_budget
        strict = strict_limit_enabled()
        fair = fair_queue_enabled()
        attempt = 0
        waiter_id = ""
        try:
            while True:
                backend_ok, has_healthy, lease = await self._atry_acquire_redis_once(
                    used, lease_ttl=ttl, allow_over_limit=False
                )
                if not backend_ok:
                    return await self._aacquire_local(used)
                if lease is not None:
                    return lease
                if not has_healthy:
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if fair and not waiter_id:
                    waiter_id = uuid.uuid4().hex
                    await redis_lease.aregister_waiter(self.provider, waiter_id, time.time())
                pause = min(_backoff_interval(attempt), remaining)
                if waiter_id:
                    await redis_lease.await_for_wake(self.provider, waiter_id, timeout=pause)
                else:
                    await asyncio.sleep(pause)
                attempt += 1

            if not strict:
                backend_ok, _, lease = await self._atry_acquire_redis_once(used, lease_ttl=ttl, allow_over_limit=True)
                if not backend_ok:
                    return await self._aacquire_local(used)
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
        finally:
            await self._adrop_waiter(waiter_id)

    def renew_slot(self, lease: SlotLease, *, lease_ttl: float | None = None) -> bool:
        """为正在进行的长请求续期 Redis 租约。"""
        if not lease.distributed or not lease.lease_id:
            return False
        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        renewed = redis_lease.renew_lease(lease.zset_key, lease.lease_id, ttl=ttl)
        if not renewed:
            # 续期失败 = 租约已经不在了（被 TTL 回收或已释放），或 Redis 此刻不可达。两种都
            # 意味着“长流还在跑，本进程却不再占着这个槽位”：别的请求会把这把 Key 当空闲。
            # 静默吞掉就无法区分「Redis 抖动」与「并发上限已失守」，所以留一条 WARNING。
            # 只打 Key 摘要与租约前缀（``zset_key`` 本身已是 PBKDF2 摘要，不含明文 Key）。
            logger.warning(
                "Redis 租约续期失败（槽位已不归本请求所有或 Redis 不可达）：provider=%s lease=%s zset=%s",
                self.provider or "*",
                lease.lease_id[:8],
                lease.zset_key,
            )
        return renewed

    async def arenew_slot(self, lease: SlotLease, *, lease_ttl: float | None = None) -> bool:
        """异步续期（Broker 的流式心跳用）：续期动作本身是 ``await arenew_lease``。

        失败语义与同步版逐项相同（含那条 WARNING：续期失败 = 槽位已不归本请求所有，或
        Redis 不可达）。
        """
        if not lease.distributed or not lease.lease_id:
            return False
        ttl = redis_lease.clamp_lease_ttl(lease_ttl if lease_ttl is not None else key_lease_ttl_seconds())
        renewed = await redis_lease.arenew_lease(lease.zset_key, lease.lease_id, ttl=ttl)
        if not renewed:
            # 同同步版：静默吞掉就分不清「Redis 抖动」与「并发上限已失守」，只打摘要与前缀。
            logger.warning(
                "Redis 租约异步续期失败（槽位已不归本请求所有或 Redis 不可达）：provider=%s lease=%s zset=%s",
                self.provider or "*",
                lease.lease_id[:8],
                lease.zset_key,
            )
        return renewed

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

    async def arelease_slot(
        self,
        lease: SlotLease,
        *,
        success: bool,
        model: str = "",
        error: BaseException | None = None,
        cooldown_seconds: float | None = None,
        tokens: int = 0,
    ) -> None:
        """:meth:`release_slot` 的异步孪生：租约归还走 ``await arelease_lease``。

        归还 Redis 槽位这个 RTT 由事件循环等待，不会把同时段在飞的 SSE 一起卡住。
        进程内记账/冷却（:meth:`_release_bookkeeping`）与同步版完全共用：它是纯内存
        + Django cache 写，不碰租约客户端。
        """
        if lease.distributed and lease.lease_id:
            await redis_lease.arelease_lease(lease.zset_key, lease.lease_id, provider=self.provider)
        await asyncio.to_thread(
            self._release_bookkeeping,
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
        shared_op: tuple[str, str, float, str] | None = None
        with self._lock:
            if 0 <= idx < len(self._active):
                self._active[idx] = max(0, self._active[idx] - 1)
            api_key = self.keys[idx] if 0 <= idx < len(self.keys) else ""
            if tokens > 0 and 0 <= idx < len(self.keys):
                # 把本次请求的 tokens 记回它的占槽样本（而不是另 append 一条），否则一次请求
                # 在窗口里会占两个名额，rpm 计数翻倍、把限流阈值打对折。找不到未记账的占槽
                # 样本（如请求跨过 60s 被修剪或手工调用 release）时再追加独立样本。
                now = time.monotonic()
                self._prune_window(idx, now)
                window = self._window.setdefault(idx, deque())
                for pos in range(len(window) - 1, -1, -1):
                    recorded_at, recorded_tokens = window[pos]
                    if recorded_tokens == 0:
                        window[pos] = (recorded_at, int(tokens))
                        break
                else:
                    window.append((now, int(tokens)))
            if success:
                self._failed_until.pop(key, None)
                self._fails.pop(key, None)
                self._reason.pop(key, None)
                self._cool_status.pop(key, None)
                shared_op = ("clear", api_key, 0.0, "")
            elif not is_key_fault(error):
                self._reason[key] = f"non-key: {type(error).__name__ if error else 'unknown'}"
            else:
                strikes = self._fails.get(key, 0) + 1
                if strikes < self.FAILS_BEFORE_COOLDOWN:
                    self._fails[key] = strikes
                    self._reason[key] = f"失败 {strikes}/{self.FAILS_BEFORE_COOLDOWN}"
                else:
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
                    shared_op = ("mark", api_key, seconds, self._reason[key])
        # 跨进程冷却表是同步 Django cache（Redis RTT）：放到锁外，避免阻塞全池；异步调用方
        # 已在 arelease_slot 里用 asyncio.to_thread 承载整个记账调用。
        if shared_op is not None:
            action, api_key, seconds, reason = shared_op
            if action == "clear":
                self._clear_shared(api_key)
            else:
                self._mark_shared(api_key, seconds, reason)

    def _fresh_shared_cooling(self, now: float, ttl: float) -> dict[str, Any] | None:
        """取仍在 TTL 内的冷却缓存（返回副本）；无缓存或已过期返回 ``None``。"""
        if ttl <= 0:
            return None
        with self._lock:
            entry = self._shared_cooling_cache.get(self.provider)
        if entry is None:
            return None
        fetched_at, mapping = entry
        if now - fetched_at >= ttl:
            return None
        return dict(mapping)

    def _refresh_shared_cooling(self) -> dict[str, Any]:
        """真读一次跨进程冷却表并写回短缓存（异步路径通过 ``asyncio.to_thread`` 调它）。

        刷新失败（``CACHE_ERRORS``）时 fail-open：返回上一次缓存值（没有则 ``{}``），
        且**不刷新抓取时刻**，下一轮会重试。
        """
        provider = self.provider
        if not provider or not self.keys:
            return {}
        try:
            from apps.core.llm.key_health import cooling_map

            mapping = dict(cooling_map(provider, self.keys))
        except CACHE_ERRORS:  # pragma: no cover - 缓存/Django 不可用时降级为进程内
            logger.debug("跨进程 Key 健康不可用，仅用进程内冷却", exc_info=True)
            with self._lock:
                entry = self._shared_cooling_cache.get(provider)
            return dict(entry[1]) if entry is not None else {}
        with self._lock:
            self._shared_cooling_cache[provider] = (time.monotonic(), mapping)
        return dict(mapping)

    def _shared_cooling(self) -> dict[str, Any]:
        """别的进程判定的冷却 Key（fail-open：读不到就当全健康）。

        ## 为什么按池短缓存 ``FACHUAN_KEY_COOLING_CACHE_SECONDS``（默认 1s）

        ``_try_acquire_redis_once`` 每轮重试都要看一次冷却表：满载时一次 acquire 会重试几十轮，
        每轮一次 N 把 Key 的 ``cache.get_many`` 会把 Redis 命令量直接翻倍。冷却状态是「别的
        进程判的、秒级容忍」的信息，1 秒的陈旧完全可以接受。

        代价说清楚：**别的进程**新写的冷却最坏迟到 ``FACHUAN_KEY_COOLING_CACHE_SECONDS`` 秒
        才在本进程的抢槽判定里生效（这段时间本进程可能还会选到它、再吃一次 429）；
        **本进程**写的冷却不受影响——:meth:`_mark_shared` / :meth:`_clear_shared` 会就地改缓存，
        下一次抢槽立刻可见。置 0 关闭缓存，退回每轮真读。
        """
        cached = self._fresh_shared_cooling(time.monotonic(), key_cooling_cache_seconds())
        if cached is not None:
            return cached
        return self._refresh_shared_cooling()

    async def _ashared_cooling(self) -> dict[str, Any]:
        """:meth:`_shared_cooling` 的异步孪生。

        缓存过期时把**唯一**的同步读（Django cache 的 ``get_many``）挪到线程池——
        ``to_thread`` 只出现在冷却表刷新这一处，它不是主路径：TTL 内直接命中进程内缓存，
        而满载重试远比冷却表刷新频繁。其余异步路径（占槽/释放/续期/在飞数）一律走
        ``redis.asyncio``，不经过线程池。
        """
        cached = self._fresh_shared_cooling(time.monotonic(), key_cooling_cache_seconds())
        if cached is not None:
            return cached
        return await asyncio.to_thread(self._refresh_shared_cooling)

    def _remember_shared_cooling(self, api_key: str, health: Any) -> None:
        """就地更新冷却短缓存，让**本进程**刚写的冷却下一次抢槽立刻生效。

        ``health`` 是新的 :class:`key_health.KeyHealth`，或 ``None`` 表示该 Key 已恢复。
        抓取时刻保持不变：本地写入不应延长「别的进程状态」的新鲜度预算。

        刻意不取 ``self._lock``：调用方 :meth:`_release_bookkeeping` 已持锁（``threading.Lock``
        不可重入），而这里只做「拼一个新 dict 再整体替换」——GIL 下是原子的，并发丢掉
        一次合并的代价只是多刷新一次缓存。
        """
        entry = self._shared_cooling_cache.get(self.provider)
        if entry is None:
            return
        fetched_at, mapping = entry
        merged = dict(mapping)
        if health is None:
            if api_key not in merged:
                return
            merged.pop(api_key, None)
        else:
            merged[api_key] = health
        self._shared_cooling_cache[self.provider] = (fetched_at, merged)

    def _mark_shared(self, api_key: str, seconds: float, reason: str) -> None:
        if not self.provider or not api_key:
            return
        try:
            from apps.core.llm.key_health import KeyHealth, mark_cooling

            mark_cooling(self.provider, api_key, seconds, reason)
        except CACHE_ERRORS:  # pragma: no cover
            logger.debug("写跨进程 Key 健康失败", exc_info=True)
            return
        self._remember_shared_cooling(api_key, KeyHealth(remaining=max(0.0, float(seconds)), reason=reason))

    def _clear_shared(self, api_key: str) -> None:
        if not self.provider or not api_key:
            return
        try:
            from apps.core.llm.key_health import clear_cooling

            clear_cooling(self.provider, api_key)
        except CACHE_ERRORS:  # pragma: no cover
            logger.debug("清跨进程 Key 健康失败", exc_info=True)
            return
        self._remember_shared_cooling(api_key, None)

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

    async def aactive_counts(self) -> list[int]:
        """:meth:`active_counts` 的异步孪生：在飞数走 ``await ainflight_counts``。

        返回语义与同步属性逐项相同（Redis 不可用返回进程内计数）。
        """
        if self.provider and self.keys:
            remote = await redis_lease.ainflight_counts(self.provider, self.keys, key_ids=self._ensure_key_ids())
            if remote is not None:
                return remote
        with self._lock:
            return list(self._active)

    def _snapshot_rows(self, active: list[int]) -> list[dict[str, Any]]:
        """用给定的在飞数拼快照行（同步/异步共用，保证两条路径的字段一字不差）。"""
        now = time.monotonic()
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

    def snapshot(self) -> list[dict[str, Any]]:
        """冷却/失败的只读快照（**不含 key 明文**，只用下标，供 Admin/日志/Broker 观测）。"""
        return self._snapshot_rows(self.active_counts)

    async def asnapshot(self) -> list[dict[str, Any]]:
        """:meth:`snapshot` 的异步孪生（在飞数走 ``await aactive_counts``）。"""
        return self._snapshot_rows(await self.aactive_counts())


# ─── 进程级池注册表 ──────────────────────────────────────────────────────────

_shared_pools: dict[tuple[Any, ...], KeyPool] = {}
_shared_pools_lock = threading.Lock()


def _pool_cache_key(
    name: str,
    keys: list[str],
    concurrency_per_key: int,
    scopes: dict[str, list[str]] | None,
    rpm_limit: int = 0,
    tpm_limit: int = 0,
) -> tuple[Any, ...]:
    """池的内容寻址键：配置变了就换池，配置没变就复用同一个池。"""
    return (
        name,
        tuple(keys),
        max(0, int(concurrency_per_key or 0)),
        tuple(sorted((key, tuple(models)) for key, models in (scopes or {}).items())),
        max(0, int(rpm_limit or 0)),
        max(0, int(tpm_limit or 0)),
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
    cache_key = _pool_cache_key(name, keys, concurrency_per_key, scopes, rpm_limit, tpm_limit)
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
