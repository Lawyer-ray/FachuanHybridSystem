"""轮次级 API Key 调度：同一轮的 N 个 agent 各拿一把**不同**的 key。

## 为什么需要它（实测账）

律所 LiteLLM 网关对**每把 key** 限制 ``max_parallel_requests = 3``，超限时返回
429 + ``retry-after: 60``。多答编排按轮次显式为每一栏分配互不相同的 key，
优先挑在飞数最少的，避免三栏撞在同一把 key 上。

## 跨进程统一租约（中央 Key Broker 改造）

- 当配置了中央 HTTP Key Broker（``FACHUAN_KEY_BROKER_URL``）时，外部 Agent 的每次请求
  都由 Broker 在请求级精确占槽，调用方不再按整轮粗粒度占槽（避免双重计费）。
- 未走 HTTP Broker 但 Redis 可用时，本模块复用 :mod:`apps.core.llm.redis_lease`
  的 ``acquire_batch`` Lua 原子脚本，与 ``KeyPool``（服务通道 + MCP 检索）共享同一组
  ``llm:lease:{provider}:{key_id}`` ZSET，并按**完整 ``concurrency_per_key``** 记账
  （不再被 ``FACHUAN_LLM_PROCESS_COUNT`` 折算降并发）。
- 无 Redis（单测 / 本地 LocMem）时平滑退化为进程内记账。

## 红线：key 不进日志

本模块的 :class:`KeyLease` 持明文 key（要传给后端），但**任何日志/异常消息里
只出现指纹前缀**（:func:`fingerprint`）。调用方也不要打 repr(lease)。
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Iterable

from apps.core.llm import redis_lease

logger = logging.getLogger(__name__)

#: 每把 key 允许的并发请求数。与网关 ``max_parallel_requests`` 同口径（实测 3）。
CAPACITY_ENV = "FACHUAN_GATEWAY_KEY_CONCURRENCY"
DEFAULT_CAPACITY = 3

#: 轮次级租约默认 TTL（秒）：多答一轮可能包含多步工具调用，给 300s 兜底，正常结束即刻 release。
ROUND_LEASE_TTL_SECONDS = 300.0


def capacity(configured: int | None = None, *, distributed: bool | None = None) -> int:
    """每把 key 的并发上限。

    优先级：环境变量 ``FACHUAN_GATEWAY_KEY_CONCURRENCY``
    → 平台配置的 ``concurrency_per_key`` → ``DEFAULT_CAPACITY``（3）。

    分布式 Redis 租约启用时直接用完整上限（不再除以 ``FACHUAN_LLM_PROCESS_COUNT``）；
    仅在无 Redis 的进程内降级模式下保留折算保护。
    """
    raw = (os.environ.get(CAPACITY_ENV, "") or "").strip()
    if not raw:
        base = max(1, int(configured or DEFAULT_CAPACITY))
        use_dist = redis_lease.redis_leases_available() if distributed is None else distributed
        if use_dist:
            return base
        from apps.core.llm.key_pool import effective_limit

        return effective_limit(base) or 1
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r 不是整数，用默认 %d", CAPACITY_ENV, raw, DEFAULT_CAPACITY)
        return DEFAULT_CAPACITY
    return max(1, min(value, 64))


#: 每把 key 的**进程内别名**（``key-1`` / ``key-2``…），与 key 内容无关、不触发静态弱哈希告警。
_ALIASES: dict[str, str] = {}
_ALIAS_LOCK = threading.Lock()


def fingerprint(api_key: str) -> str:
    """key 的短标签（可安全进日志）。空 key 给 ``(empty)``。"""
    text = (api_key or "").strip()
    if not text:
        return "(empty)"
    with _ALIAS_LOCK:
        alias = _ALIASES.get(text)
        if alias is None:
            alias = f"key-{len(_ALIASES) + 1}"
            _ALIASES[text] = alias
        return alias


@dataclass
class KeyLease:
    """一轮里某一栏占用的 key。用完必须 :meth:`release`（或用 ``with``）。"""

    key: str
    _scheduler: KeyScheduler = field(repr=False)
    _released: bool = field(default=False, repr=False)
    _lease_id: str = field(default="", repr=False)
    _zset_key: str = field(default="", repr=False)
    _distributed: bool = field(default=False, repr=False)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._distributed and self._lease_id:
            redis_lease.release_lease(self._zset_key, self._lease_id)
        self._scheduler._release(self.key)

    def __enter__(self) -> KeyLease:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()

    @property
    def label(self) -> str:
        """日志用标签（绝不含完整 key）。"""
        return f"key#{fingerprint(self.key)}"


class KeyScheduler:
    """跨进程（Redis 原子租约）+ 进程内降级的轮次级 key 分配器。"""

    def __init__(self) -> None:
        self._inflight: dict[str, int] = {}
        self._cursor = 0
        self._lock = threading.Lock()

    # ── 分配 ────────────────────────────────────────────────────────────

    def allocate(
        self,
        keys: Iterable[str],
        count: int,
        *,
        concurrency: int | None = None,
        provider: str = "",
    ) -> list[KeyLease]:
        """为同一轮的 ``count`` 栏分配 key（互不相同，优先低负载）。"""
        pool = [k for k in (keys or []) if (k or "").strip()]
        if count <= 0:
            return []
        if not pool:
            return [KeyLease(key="", _scheduler=self) for _ in range(count)]

        if provider and redis_lease.redis_leases_available():
            cap = capacity(concurrency, distributed=True)
            leases = self._allocate_distributed(pool, count, cap=cap, provider=provider)
            if leases is not None:
                return leases

        cap = capacity(concurrency, distributed=False)
        return self._allocate_local(pool, count, cap=cap)

    def _allocate_distributed(
        self,
        pool: list[str],
        count: int,
        *,
        cap: int,
        provider: str,
    ) -> list[KeyLease] | None:
        backend_ok, result = redis_lease.acquire_batch(
            provider,
            pool,
            count,
            limit=cap,
            ttl=ROUND_LEASE_TTL_SECONDS,
        )
        if not backend_ok or result is None:
            return None

        if result.saturated:
            if len(pool) < count:
                logger.warning(
                    "只有 %d 把 key，本轮要 %d 栏：将循环复用（并发能力上限 %d）",
                    len(pool),
                    count,
                    len(pool) * cap,
                )
            else:
                logger.warning(
                    "全部 %d 把 key 都已达到并发上限 %d，本轮 %d 栏可能有请求排队（429 后重试）",
                    len(pool),
                    cap,
                    count,
                )

        out: list[KeyLease] = []
        with self._lock:
            for item in result.leases:
                key = pool[item.candidate_pos]
                self._inflight[key] = self._inflight.get(key, 0) + 1
                out.append(
                    KeyLease(
                        key=key,
                        _scheduler=self,
                        _lease_id=item.lease_id,
                        _zset_key=item.zset_key,
                        _distributed=True,
                    )
                )
        return out

    def _allocate_local(self, pool: list[str], count: int, *, cap: int) -> list[KeyLease]:
        with self._lock:
            start = self._cursor % len(pool)
            self._cursor = (self._cursor + count) % max(1, len(pool))

            rotated = pool[start:] + pool[:start]
            order = sorted(range(len(rotated)), key=lambda i: (self._inflight.get(rotated[i], 0), i))
            chosen: list[str] = []

            for idx in order:
                if len(chosen) >= count:
                    break
                key = rotated[idx]
                if key in chosen:
                    continue
                if self._inflight.get(key, 0) >= cap:
                    continue
                chosen.append(key)

            if len(chosen) < count:
                if len(pool) < count:
                    logger.warning(
                        "只有 %d 把 key，本轮要 %d 栏：将循环复用（并发能力上限 %d）",
                        len(pool),
                        count,
                        len(pool) * cap,
                    )
                else:
                    logger.warning(
                        "全部 %d 把 key 都已达到并发上限 %d，本轮 %d 栏可能有请求排队（429 后重试）",
                        len(pool),
                        cap,
                        count,
                    )
                i = 0
                while len(chosen) < count:
                    chosen.append(pool[(start + i) % len(pool)])
                    i += 1

            for key in chosen:
                self._inflight[key] = self._inflight.get(key, 0) + 1

        return [KeyLease(key=k, _scheduler=self) for k in chosen]

    # ── 归还 ────────────────────────────────────────────────────────────

    def _release(self, key: str) -> None:
        if not key:
            return
        with self._lock:
            current = self._inflight.get(key, 0)
            if current <= 1:
                self._inflight.pop(key, None)
            else:
                self._inflight[key] = current - 1

    # ── 诊断 ────────────────────────────────────────────────────────────

    def snapshot(self) -> dict[str, int]:
        """当前本进程在飞数快照（键是指纹，可安全打印）。仅用于诊断与测试。"""
        with self._lock:
            return {fingerprint(k): v for k, v in self._inflight.items()}

    def reset(self) -> None:
        """清空计数（测试用）。"""
        with self._lock:
            self._inflight.clear()
            self._cursor = 0


_scheduler = KeyScheduler()


def get_key_scheduler() -> KeyScheduler:
    """进程级调度器单例。"""
    return _scheduler


__all__ = [
    "CAPACITY_ENV",
    "DEFAULT_CAPACITY",
    "KeyLease",
    "KeyScheduler",
    "ROUND_LEASE_TTL_SECONDS",
    "capacity",
    "fingerprint",
    "get_key_scheduler",
]
