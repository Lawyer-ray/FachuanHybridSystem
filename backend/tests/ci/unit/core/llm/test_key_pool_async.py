"""KeyPool 的异步路径 / 冷却缓存 / 退避封顶 / 公平排队。

## 守的是什么

`TECH-DEBT.md` 里已核实的四条缺陷：

1. `aacquire_slot` 是 `async def`，内部却调同步 `redis.Redis.eval`：中央 Key Broker 是单事件
   循环，300 个等待者的 RTT 会串行钉住 loop。→ 本文件用**同步方法一律抛 AssertionError**
   的替身证明异步路径只走 `redis.asyncio`，再用 50ms RTT 的并发计时证明它真的在让出 loop。
2. 满载等待是 25–80ms 盲轮询，每次整跑一遍占槽脚本。→ `_backoff_interval` 指数退避 + 封顶。
3. 冷却表（`key_health.cooling_map`）在**每一轮重试**都读一次。→ 按池短缓存，TTL 内只读一次。
4. 等待者之间没有队位。→ `FACHUAN_KEY_FAIR_QUEUE=1` 时登记票据、被定向唤醒、任何出口都注销。

替身只做两件事：记录「调了哪个脚本 / 参数是什么 / 同步方法有没有被碰」，以及回放桩返回值
（占槽成功/全满由 `acquire_replies` 控制）。它**不是**第二个 `_FakeRedisEval`：Lua 的选槽、
TTL 回收、ZSET 语义都不在这里重写，那些由 `test_redis_lease_and_broker.py` 的真实语义替身守。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
import redis

from apps.core.llm import key_health, redis_lease
from apps.core.llm.key_pool import (
    COOLING_CACHE_ENV,
    FAIR_QUEUE_ENV,
    STRICT_LIMIT_ENV,
    KeyPool,
    _backoff_interval,
    reset_shared_pools,
)

#: 脚本原文 → 语义名。`_script` 在真客户端上走 `register_script`，替身照同一个入口回放。
_SCRIPT_NAMES: dict[str, str] = {
    redis_lease._ACQUIRE_ONE_LUA: "acquire_one",
    redis_lease._RELEASE_LUA: "release",
    redis_lease._RENEW_LUA: "renew",
    redis_lease._COUNTS_LUA: "counts",
}


class _AwaitableInt(int):
    """既是 ``int`` 也可以 ``await`` 的返回值。

    替身同时扮演同步客户端与 ``redis.asyncio`` 客户端，而票据 API 有同步/异步两套
    （``register_waiter`` / ``aregister_waiter``），它们调的名字都叫 ``zadd``/``expire``/
    ``zrem``/``delete``。让同一次调用既返回 ``int``（同步路径直接可用）又能被 ``await``，
    就不用为两套 API 写两份替身，也不会把「同步调用」洗成「异步调用」。
    """

    def __await__(self) -> Any:
        async def _resolved() -> int:
            return int(self)

        return _resolved().__await__()


class _FakeScript:
    """`register_script(text)` 的返回值：可 await 的脚本对象（与 redis.asyncio 同形）。"""

    def __init__(self, redis_client: _DualFakeRedis, text: str) -> None:
        self._redis = redis_client
        self._text = text

    async def __call__(self, *, keys: Any = None, args: Any = None, client: Any = None) -> Any:
        return await self._redis.run_script(self._text, list(keys or []), list(args or []))


class _DualFakeRedis:
    """同步 + 异步双面替身。

    - **异步面**：``register_script`` → 可 await 的脚本对象；``brpop`` 供 ``await_for_wake``；
    - **票据面**：``zadd``/``expire``/``zrem``/``delete`` 同时服务 L4 的同步票据 API 与
      ``aregister_waiter``/``aunregister_waiter``（返回 :class:`_AwaitableInt`：同步可用、异步可 await）；
    - ``strict=True`` 时**所有**同步方法抛 ``AssertionError``：异步租约路径一旦退回同步
      redis-py，用例立刻炸，而不是悄悄慢下去。
    """

    def __init__(self, *, strict: bool = False, rtt: float = 0.0) -> None:
        self.strict = strict
        #: 每次脚本调用的模拟 RTT（秒）。用 ``asyncio.sleep`` 而不是 ``time.sleep``：
        #: 前者让出事件循环（并发时总耗时 ≈ 一个 RTT），后者会把它们串起来。
        self.rtt = rtt
        #: 占槽脚本的回放序列；用完后回落到 ``default_acquire_reply``（1 = 占槽成功）。
        self.acquire_replies: list[int] = []
        self.default_acquire_reply = 1
        self.counts: list[int] = []
        #: ``run_script`` 里抛这个异常（模拟 Redis 超时/断连 → CACHE_ERRORS → 降级）。
        self.script_error: BaseException | None = None
        self.script_calls: list[str] = []
        self.acquire_calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.release_calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.renew_calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.zadd_calls: list[tuple[str, dict[str, float], bool]] = []
        self.expire_calls: list[tuple[str, float]] = []
        self.zrem_calls: list[tuple[str, str]] = []
        self.delete_calls: list[str] = []
        self.brpop_calls: list[tuple[tuple[str, ...], float]] = []
        #: 还有几次 ``brpop`` 会被「定向唤醒」（模拟别的进程在同一 RTT 里释放了槽位）。
        self.wake_signals = 0
        #: ``brpop`` 每次最多假装阻塞多久（秒）：让超时用例只跑几轮就结束。
        self.brpop_wait = 0.01

    # ── 异步面 ────────────────────────────────────────────────────────────

    def register_script(self, text: str) -> _FakeScript:
        return _FakeScript(self, text)

    async def run_script(self, text: str, keys: list[str], args: list[str]) -> Any:
        name = _SCRIPT_NAMES.get(text, "unknown")
        self.script_calls.append(name)
        if self.rtt:
            await asyncio.sleep(self.rtt)
        if self.script_error is not None:
            raise self.script_error
        if name == "acquire_one":
            self.acquire_calls.append((tuple(keys), tuple(args)))
            return self.acquire_replies.pop(0) if self.acquire_replies else self.default_acquire_reply
        if name == "release":
            self.release_calls.append((tuple(keys), tuple(args)))
            return 1
        if name == "renew":
            self.renew_calls.append((tuple(keys), tuple(args)))
            return 1
        if name == "counts":
            return list(self.counts)
        raise AssertionError(f"未知 Lua 脚本：{name}")

    async def brpop(self, keys: list[str], timeout: float = 0) -> tuple[str, bytes] | None:
        self.brpop_calls.append((tuple(keys), float(timeout)))
        await asyncio.sleep(min(float(timeout), self.brpop_wait))
        if self.wake_signals > 0:
            self.wake_signals -= 1
            return keys[0], b"1"
        return None

    # ── 同步面（L4 的票据 API 用；strict 下全炸）────────────────────────────

    def _assert_sync_allowed(self, name: str) -> None:
        if self.strict:
            raise AssertionError(f"异步路径不许调用同步 redis：{name}")

    def zadd(self, key: str, mapping: dict[str, float], *, nx: bool = False) -> Any:
        self._assert_sync_allowed("zadd")
        self.zadd_calls.append((key, {str(member): float(score) for member, score in mapping.items()}, bool(nx)))
        return _AwaitableInt(1)

    def expire(self, key: str, seconds: float) -> Any:
        self._assert_sync_allowed("expire")
        self.expire_calls.append((key, float(seconds)))
        return _AwaitableInt(1)

    def zrem(self, key: str, member: str) -> Any:
        self._assert_sync_allowed("zrem")
        self.zrem_calls.append((key, str(member)))
        return _AwaitableInt(1)

    def delete(self, key: str) -> Any:
        self._assert_sync_allowed("delete")
        self.delete_calls.append(key)
        return _AwaitableInt(1)

    def eval(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("本替身不支持同步 eval：异步脚本必须走 register_script")


class _AsyncioSpy:
    """替换 ``key_pool.asyncio``：一切转发给真的 asyncio，只统计 ``sleep`` 调用。"""

    def __init__(self) -> None:
        self.sleep_calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, delay: float) -> None:
        self.sleep_calls += 1
        await asyncio.sleep(delay)


class _SyncReplyRedis:
    """同步面替身：固定回放一个占槽返回值（冷却缓存用例不关心选槽语义）。"""

    def __init__(self, reply: Any = 1) -> None:
        self.reply = reply
        self.calls = 0

    def eval(self, _script: str, _numkeys: int, *_keys_and_args: Any) -> Any:
        self.calls += 1
        return self.reply


def _use_fake(monkeypatch: pytest.MonkeyPatch, fake: _DualFakeRedis) -> None:
    """同步/异步两个客户端入口都指向同一个替身（票据 API 是同步的，租约 API 是异步的）。"""
    monkeypatch.setattr(redis_lease, "get_async_redis_client", lambda: fake)
    monkeypatch.setattr(redis_lease, "get_redis_client", lambda: fake)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Isolation：租约脚本缓存 + 共享池注册表 + 跨进程冷却表（默认空、不写 LocMem）。"""
    redis_lease.reset_caches()
    reset_shared_pools()
    monkeypatch.setattr(key_health, "cooling_map", lambda _provider, _keys: {})
    monkeypatch.setattr(key_health, "mark_cooling", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(key_health, "clear_cooling", lambda *_args, **_kwargs: None)
    yield
    redis_lease.reset_caches()
    reset_shared_pools()


class TestAsyncPathNeverBlocks:
    def test_ten_concurrent_acquires_with_50ms_rtt_finish_in_one_rtt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """10 个 50ms RTT 的占槽并发跑完必须 ≈ 0.05s；任何同步阻塞都会 ≥ 0.5s。"""
        fake = _DualFakeRedis(rtt=0.05)
        _use_fake(monkeypatch, fake)
        pool = KeyPool([f"sk-{i}" for i in range(10)], concurrency_per_key=1, provider="law-gw")

        def _forbid_sync_sleep(_seconds: float) -> None:
            raise AssertionError("异步路径调用了 time.sleep：RTT 必须交给事件循环")

        monkeypatch.setattr(time, "sleep", _forbid_sync_sleep)

        async def _run() -> list[Any]:
            return await asyncio.gather(*(pool.aacquire_slot("m", timeout=0.0) for _ in range(10)))

        started = time.monotonic()
        leases = asyncio.run(_run())
        elapsed = time.monotonic() - started

        assert all(lease is not None and lease.distributed for lease in leases)
        assert len(fake.acquire_calls) == 10, "10 个调用必须各打一次占槽脚本"
        assert elapsed < 0.2, f"10 × 50ms RTT 应并发完成（≈0.05s），实测 {elapsed:.3f}s"

    def test_async_twins_never_touch_sync_redis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同步方法（eval/zadd/zrem/delete/expire）全部换成 AssertionError 桩，异步孪生照常工作。"""
        fake = _DualFakeRedis(strict=True)
        fake.counts = [1, 0]
        _use_fake(monkeypatch, fake)
        pool = KeyPool(["sk-1", "sk-2"], concurrency_per_key=1, provider="law-gw")

        async def _run() -> tuple[Any, list[int], list[dict[str, Any]]]:
            lease = await pool.aacquire_slot("m", timeout=0.0)
            assert lease is not None and lease.distributed is True
            assert await pool.arenew_slot(lease, lease_ttl=60.0) is True
            active = await pool.aactive_counts()
            await pool.arelease_slot(lease, success=True, model="m")
            return lease, active, await pool.asnapshot()

        lease, active, snapshot = asyncio.run(_run())

        assert lease.lease_id
        assert active == [1, 0]
        assert snapshot == []
        assert len(fake.acquire_calls) == 1
        assert len(fake.renew_calls) == 1
        assert len(fake.release_calls) == 1


class TestCoolingCache:
    def _counting_reads(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        reads: list[str] = []

        def _read(provider: str, _keys: list[str]) -> dict[str, Any]:
            reads.append(provider)
            return {}

        monkeypatch.setattr(key_health, "cooling_map", _read)
        return reads

    def test_five_sync_attempts_read_cooling_map_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reads = self._counting_reads(monkeypatch)
        sync_fake = _SyncReplyRedis()
        monkeypatch.setattr(redis_lease, "get_redis_client", lambda: sync_fake)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        for _ in range(5):
            backend_ok, _, lease = pool._try_acquire_redis_once("m", lease_ttl=60.0, allow_over_limit=False)
            assert backend_ok is True and lease is not None

        assert len(reads) == 1, "TTL 内重试不该每轮读一次跨进程冷却表"

    def test_five_async_attempts_read_cooling_map_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """异步版的过期刷新走 ``asyncio.to_thread``，但同样只该读一次。"""
        reads = self._counting_reads(monkeypatch)
        fake = _DualFakeRedis()
        _use_fake(monkeypatch, fake)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        async def _run() -> None:
            for _ in range(5):
                backend_ok, _, lease = await pool._atry_acquire_redis_once("m", lease_ttl=60.0, allow_over_limit=False)
                assert backend_ok is True and lease is not None

        asyncio.run(_run())

        assert len(reads) == 1

    def test_zero_ttl_disables_the_cache(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(COOLING_CACHE_ENV, "0")
        reads = self._counting_reads(monkeypatch)
        sync_fake = _SyncReplyRedis()
        monkeypatch.setattr(redis_lease, "get_redis_client", lambda: sync_fake)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        for _ in range(5):
            pool._try_acquire_redis_once("m", lease_ttl=60.0, allow_over_limit=False)

        assert len(reads) == 5, "TTL=0 必须退回每轮真读"

    def test_local_cooling_write_is_visible_immediately(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reads = self._counting_reads(monkeypatch)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        assert pool._shared_cooling() == {}
        pool._mark_shared("sk-1", 30.0, "HTTP 429 · 测试")

        shared = pool._shared_cooling()
        assert shared["sk-1"].reason == "HTTP 429 · 测试"
        assert len(reads) == 1, "本进程写入应就地更新缓存，不必再读一次（冷却即刻生效）"


class TestBackoffCap:
    def test_starts_small_grows_and_caps(self) -> None:
        cap = redis_lease.WAIT_BACKOFF_CAP_SECONDS
        assert 0.025 <= _backoff_interval(0) <= 0.045
        assert _backoff_interval(3) > _backoff_interval(0), "退避必须增长"
        assert _backoff_interval(10) >= cap, "到达封顶后不该继续缩小"
        assert _backoff_interval(10) <= cap + 0.02
        assert _backoff_interval(100) <= cap + 0.02, "attempt=100 也不许突破封顶（抖动上限 0.02）"


class TestFairQueue:
    def test_registers_once_wakes_and_unregisters_on_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(FAIR_QUEUE_ENV, "1")
        fake = _DualFakeRedis()
        # 两次全满（各等一次唤醒）后拿到槽位：票据只登记一次，arrived_at 不刷新。
        fake.acquire_replies = [0, 0, 1]
        fake.wake_signals = 2
        _use_fake(monkeypatch, fake)
        spy = _AsyncioSpy()
        monkeypatch.setattr("apps.core.llm.key_pool.asyncio", spy)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")
        started = time.time()

        lease = asyncio.run(pool.aacquire_slot("m", timeout=1.0))

        assert lease is not None and lease.distributed is True
        assert len(fake.zadd_calls) == 1, "票据只登记一次：重试不许刷新 arrived_at"
        ticket_key, mapping, nx = fake.zadd_calls[0]
        assert ticket_key == redis_lease.waiter_ticket_key("law-gw")
        assert nx is True, "ZADD NX 是「先来后到」不收敛的唯一关键点"
        assert len(mapping) == 1
        waiter_id, arrived_at = next(iter(mapping.items()))
        assert abs(arrived_at - started) < 2.0
        assert fake.expire_calls and fake.expire_calls[0][0] == ticket_key

        wake_key = redis_lease.waiter_wake_key("law-gw", waiter_id)
        assert [keys for keys, _timeout in fake.brpop_calls] == [(wake_key,), (wake_key,)], (
            "每轮等待必须 BRPOP 自己的唤醒通道"
        )
        assert spy.sleep_calls == 0, "公平排队下等待必须走 await_for_wake，而不是 asyncio.sleep"

        # 成功出口也要注销：票据 + 未消费的唤醒信号都不许留下。
        assert fake.zrem_calls == [(ticket_key, waiter_id)]
        assert fake.delete_calls == [wake_key]

    def test_unregisters_ticket_on_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(FAIR_QUEUE_ENV, "1")
        monkeypatch.setenv(STRICT_LIMIT_ENV, "1")
        fake = _DualFakeRedis()
        fake.default_acquire_reply = 0  # 永远全满
        fake.brpop_wait = 0.02
        _use_fake(monkeypatch, fake)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        lease = asyncio.run(pool.aacquire_slot("m", timeout=0.06))

        assert lease is None
        assert len(fake.acquire_calls) >= 2, "超时前应重试过至少一次"
        assert len(fake.zadd_calls) == 1, "多次重试仍然只有一张票据"
        waiter_id = next(iter(fake.zadd_calls[0][1]))
        ticket_key = redis_lease.waiter_ticket_key("law-gw")
        assert fake.zrem_calls == [(ticket_key, waiter_id)]
        assert fake.delete_calls == [redis_lease.waiter_wake_key("law-gw", waiter_id)]
        assert len(fake.brpop_calls) >= 1
        assert pool.saturated("m") is True, "严格模式超时必须留下满载记忆"

    def test_disabled_falls_back_to_sleep_polling(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(FAIR_QUEUE_ENV, "0")
        fake = _DualFakeRedis()
        fake.acquire_replies = [0, 1]
        _use_fake(monkeypatch, fake)
        spy = _AsyncioSpy()
        monkeypatch.setattr("apps.core.llm.key_pool.asyncio", spy)
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        lease = asyncio.run(pool.aacquire_slot("m", timeout=1.0))

        assert lease is not None
        assert fake.zadd_calls == [], "关闭公平排队时不许登记票据"
        assert fake.brpop_calls == []
        assert spy.sleep_calls == 1, "没有票据就只能按退避 sleep 轮询"


class TestDegradedPath:
    def test_no_async_redis_degrades_to_local_without_tickets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(redis_lease, "get_async_redis_client", lambda: None)
        monkeypatch.setattr(redis_lease, "get_redis_client", lambda: None)
        registered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(redis_lease, "register_waiter", lambda *args, **kwargs: registered.append(args))
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        lease = asyncio.run(pool.aacquire_slot("m", timeout=0.5))

        assert lease is not None
        assert lease.distributed is False, "没有 Redis 就必须退回进程内记账"
        assert registered == [], "本地降级不排队，也不许登记票据"

    def test_redis_timeout_degrades_to_local_without_tickets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Redis 抖动（CACHE_ERRORS）→ ``(False, None)`` → 进程内记账，不抛异常、不登记票据。"""
        fake = _DualFakeRedis()
        fake.script_error = redis.exceptions.TimeoutError("Timeout reading from socket")
        _use_fake(monkeypatch, fake)
        registered: list[tuple[Any, ...]] = []
        monkeypatch.setattr(redis_lease, "register_waiter", lambda *args, **kwargs: registered.append(args))
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        lease = asyncio.run(pool.aacquire_slot("m", timeout=0.5))

        assert fake.script_calls == ["acquire_one"], "必须真的打过异步占槽脚本（否则降级链没被验证）"
        assert lease is not None and lease.distributed is False
        assert registered == []
