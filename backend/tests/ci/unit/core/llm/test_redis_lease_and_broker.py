"""中央 Key Broker + Redis ZSET 原子租约全链路单测。

覆盖四条核心不变量：
1. 跨进程并发上限精确执行：配 Redis 时不再按 ``FACHUAN_LLM_PROCESS_COUNT`` 降并发，
   多实例共享同一组 ZSET，绝不超限顶穿网关；
2. 崩溃自愈 + 幂等释放 + 长流续期：过期租约自动回收，重复 release 不误伤兄弟槽位，
   已释放租约不会被续期复活；
3. ``KeyPool`` 与 ``KeyScheduler`` 共用同一组 Redis 租约命名空间；
4. 独立 ASGI Key Broker：鉴权、路径白名单防 SSRF、SSE 透传与断开即释、
   429 透明换 Key（客户端无感）、400 客户端错不冷却不重放、满载背压 429、
   ``/broker/status`` 零明文 Key、以及 Agent 路由接管（pi / gateway_cache / dsh）。
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
import redis

from apps.agent.backends.gateway_cache import GatewaySettings, resolve_gateway_target
from apps.agent.backends.key_scheduler import KeyScheduler
from apps.agent.pi.model_config import build_models_json
from apps.core.llm import broker, key_health, redis_lease
from apps.core.llm.backends.base import OpenAIProviderConfig
from apps.core.llm.key_pool import (
    PROCESS_COUNT_ENV,
    STRICT_LIMIT_ENV,
    WAIT_SECONDS_ENV,
    KeyPool,
    reset_shared_pools,
    shared_pool,
)


class _FakeRedisEval:
    """精确复刻 ``redis_lease.py`` 五段 Lua 脚本语义的内存替身（零外部依赖）。

    为什么连 ``EXPIRE`` / ``TTL`` / ``PEXPIRE`` 都要实现：租约脚本除了写成员 score，还给
    **整个 ZSET** 设了 key 级 TTL，而「短 TTL 请求把长 TTL 租约所在的 ZSET 提前删掉」这类
    缺陷只有在替身真的会过期时才可能存在。旧替身完全不认 ``EXPIRE``，zsets 永不消失，
    于是它守的只是脚本的 Python 翻译，不是脚本的语义。
    """

    def __init__(self) -> None:
        self.cursors: dict[str, int] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        #: key → 绝对到期时刻（Unix 秒）；缺键 = 无过期时间（``TTL`` 返回 -1）。
        self.expires_at: dict[str, float] = {}

    # ── Redis 原语（只实现 Lua 脚本用到的子集）──────────────────────────

    def _exists(self, key: str) -> bool:
        return key in self.zsets or key in self.cursors

    def _drop_if_expired(self, key: str) -> None:
        """key 级 TTL 到点就**整键消失**（Redis 的过期不是逐成员清理）。"""
        deadline = self.expires_at.get(key)
        if deadline is None or deadline > time.time():
            return
        self.expires_at.pop(key, None)
        self.zsets.pop(key, None)
        self.cursors.pop(key, None)

    def expire(self, key: str, seconds: float) -> int:
        """``EXPIRE``：无条件重设到期时刻——“只延长不缩短”是脚本的责任，不是原语的责任。"""
        self._drop_if_expired(key)
        if not self._exists(key):
            return 0
        self.expires_at[key] = time.time() + float(seconds)
        return 1

    def pexpire(self, key: str, milliseconds: float) -> int:
        return self.expire(key, float(milliseconds) / 1000.0)

    def ttl(self, key: str) -> int:
        """``TTL``：-2 = key 不存在，-1 = 存在但无过期时间，否则剩余整秒（Redis 四舍五入）。"""
        self._drop_if_expired(key)
        if not self._exists(key):
            return -2
        deadline = self.expires_at.get(key)
        if deadline is None:
            return -1
        return max(0, int(deadline - time.time() + 0.5))

    def _extend_key_ttl(self, key: str, want: float) -> None:
        """对应 Lua 里「只延长不缩短」那一段：当前 TTL 小于目标值才 ``EXPIRE``。"""
        if self.ttl(key) < want:
            self.expire(key, want)

    def _reap(self, zkey: str, now: float) -> dict[str, float]:
        """清掉 score 已过期的成员；清空即整键删除（与 Redis 删掉最后一个成员的行为一致）。"""
        self._drop_if_expired(zkey)
        bucket = self.zsets.get(zkey)
        if bucket is None:
            return {}
        for member in [m for m, deadline in bucket.items() if deadline <= now]:
            bucket.pop(member, None)
        if not bucket:
            self.zsets.pop(zkey, None)
        return bucket

    def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        keys = list(keys_and_args[:numkeys])
        args = list(keys_and_args[numkeys:])

        if script is redis_lease._ACQUIRE_ONE_LUA:
            return self._eval_acquire_one(keys, args)
        if script is redis_lease._ACQUIRE_BATCH_LUA:
            return self._eval_acquire_batch(keys, args)
        if script is redis_lease._RELEASE_LUA:
            self._drop_if_expired(keys[0])
            bucket = self.zsets.get(keys[0]) or {}
            removed = bucket.pop(str(args[0]), None) is not None
            if not bucket:
                self.zsets.pop(keys[0], None)
            return 1 if removed else 0
        if script is redis_lease._RENEW_LUA:
            self._drop_if_expired(keys[0])
            bucket = self.zsets.get(keys[0]) or {}
            member = str(args[0])
            if member not in bucket:
                return 0
            bucket[member] = float(args[1])
            self._extend_key_ttl(keys[0], float(args[2]))
            return 1
        if script is redis_lease._COUNTS_LUA:
            now = float(args[0])
            return [len(self._reap(k, now)) for k in keys]
        raise AssertionError("未知 Lua 脚本")

    def _eval_acquire_one(self, keys: list[str], args: list[Any]) -> int:
        total = len(keys) - 1
        if total <= 0:
            return 0
        now, ttl, limit = float(args[0]), float(args[1]), int(args[2])
        lease_id = str(args[3])
        allow_over = int(args[4])

        cursor_k = keys[0]
        cursor = self.cursors.get(cursor_k, 0)
        self.cursors[cursor_k] = cursor + 1
        start = cursor % total

        best_under_idx = 0
        best_under_cnt = -1
        best_any_idx = 0
        best_any_cnt = -1

        for offset in range(total):
            idx = ((start + offset) % total) + 1
            zkey = keys[idx]
            cnt = len(self._reap(zkey, now))
            if best_any_idx == 0 or cnt < best_any_cnt:
                best_any_idx = idx
                best_any_cnt = cnt
            if limit == 0 or cnt < limit:
                if best_under_idx == 0 or cnt < best_under_cnt:
                    best_under_idx = idx
                    best_under_cnt = cnt
                    if cnt == 0:
                        break

        expire_at = now + ttl
        key_ttl = math.ceil(ttl) + 30
        self.expire(keys[0], 86400)  # 轮转游标键的固定 TTL
        if best_under_idx > 0:
            target = keys[best_under_idx]
            self.zsets.setdefault(target, {})[lease_id] = expire_at
            self._extend_key_ttl(target, key_ttl)
            return best_under_idx
        if allow_over == 1 and best_any_idx > 0:
            target = keys[best_any_idx]
            self.zsets.setdefault(target, {})[lease_id] = expire_at
            self._extend_key_ttl(target, key_ttl)
            return -best_any_idx
        return 0

    def _eval_acquire_batch(self, keys: list[str], args: list[Any]) -> list[int]:
        total = len(keys) - 1
        now, ttl, limit, count = float(args[0]), float(args[1]), int(args[2]), int(args[3])
        if total <= 0 or count <= 0:
            return [0]

        cursor_k = keys[0]
        cursor = self.cursors.get(cursor_k, 0)
        self.cursors[cursor_k] = cursor + count
        start = cursor % total

        counts: dict[int, int] = {}
        order: list[int] = []
        for offset in range(total):
            idx = ((start + offset) % total) + 1
            counts[idx] = len(self._reap(keys[idx], now))
            order.append(idx)

        order.sort(key=lambda idx: (counts[idx], (idx - 1 - start) % total))
        chosen: list[int] = []
        used: set[int] = set()
        for idx in order:
            if len(chosen) >= count:
                break
            if limit == 0 or counts[idx] < limit:
                chosen.append(idx)
                used.add(idx)

        saturated = 0
        if len(chosen) < count:
            saturated = 1
            for idx in order:
                if len(chosen) >= count:
                    break
                if idx not in used:
                    chosen.append(idx)
                    used.add(idx)
            wrap = 0
            while len(chosen) < count:
                chosen.append(((start + wrap) % total) + 1)
                wrap += 1

        expire_at = now + ttl
        key_ttl = math.ceil(ttl) + 30
        self.expire(cursor_k, 86400)  # 轮转游标键的固定 TTL
        out = [saturated]
        for i, idx in enumerate(chosen):
            lease_id = str(args[4 + i])
            self.zsets.setdefault(keys[idx], {})[lease_id] = expire_at
            self._extend_key_ttl(keys[idx], key_ttl)
            out.append(idx)
        return out


class _FakeAsyncRedisEval:
    """``_FakeRedisEval`` 的异步外壳，专供 ``get_async_redis_client()`` 的替身使用。

    为什么必须连异步客户端一起替：``KeyPool.aacquire_slot`` 与中央 Broker 走的是
    ``redis_lease.get_async_redis_client()``，那是一副**独立于同步客户端**的连接。只替同步那一边，
    所有 async 用例都会偷偷连上真 Redis（本机 Redis 可用时确实如此），实测后果：
    ``test_returns_429_when_all_slots_busy`` 因为真库里还有空槽，把本该 429 的请求发给了上游；
    ``test_async_waiter_wakes_when_other_process_releases`` 因为上一次运行残留的真租约拿不到槽而超时。
    同一份文件连跑两次结果不同，就是这条路在漏。

    状态全部寄存在同一个 ``_FakeRedisEval`` 实例里，所以「同步路径占掉的槽」对异步路径即时可见
    ——这正是跨进程并发上限要验证的事。等待票据与唤醒信号单独存：它们的 score 是到达时刻而不是
    到期时刻，混进 ``zsets`` 会被 ``_reap`` 当成过期成员删掉。

    没有复刻 ``_RELEASE_LUA`` 里的定向唤醒（handoff）：替身里票据队列不会因 release 被 ``LPUSH``，
    等待者走 ``KeyPool._backoff_interval`` 的兜底轮询（25ms 起、指数退避）。这与真实实现的最坏路径
    一致：唤醒丢失本来就必须靠轮询兜住，否则 TTL 回收的槽位永远等不到人。
    """

    def __init__(self, sync: _FakeRedisEval) -> None:
        self._sync = sync
        #: 票据 ZSET：key → {waiter_id: arrived_at}。``ZADD NX`` 由 ``zadd(nx=True)`` 保证。
        self.tickets: dict[str, dict[str, float]] = {}
        #: 唤醒队列：wake key → [waiter_id]，``BRPOP`` 从队尾弹。
        self.wakes: dict[str, list[str]] = {}

    def register_script(self, text: str) -> Any:
        """与 redis.asyncio 的 ``register_script`` 同签名：返回**可 ``await``** 的调用器。

        不能省掉这个方法退回 ``_EvalScript``：那里是同步 ``__call__``，调用点写的是
        ``await _script(...)(...)``（见 ``redis_lease.aacquire_one``），``await`` 一个非可等待
        对象会抛 ``TypeError``，而 ``TypeError`` 不在 ``CACHE_ERRORS`` 里。
        """

        async def _call(
            keys: Sequence[Any] | None = None,
            args: Sequence[Any] | None = None,
            client: Any | None = None,
        ) -> Any:
            key_list = list(keys or ())
            return self._sync.eval(text, len(key_list), *key_list, *(list(args or ())))

        return _call

    async def zadd(self, key: str, mapping: dict[str, float], nx: bool = False) -> int:
        bucket = self.tickets.setdefault(key, {})
        added = 0
        for member, score in mapping.items():
            if nx and str(member) in bucket:
                continue
            if str(member) not in bucket:
                added += 1
            bucket[str(member)] = float(score)
        return added

    async def expire(self, key: str, seconds: float) -> int:
        """票据 TTL 不参与判定（用例都远在 ``WAITER_TICKET_TTL_SECONDS`` 之内），只保留调用形态。"""
        return 1

    async def zrem(self, key: str, member: str) -> int:
        bucket = self.tickets.get(key) or {}
        return 1 if bucket.pop(str(member), None) is not None else 0

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            removed += 1 if self.tickets.pop(key, None) is not None else 0
            removed += 1 if self.wakes.pop(key, None) is not None else 0
        return removed

    async def brpop(self, keys: Sequence[str], timeout: float = 0) -> tuple[str, str] | None:
        """``BRPOP``：先看有没有已到的唤醒信号，没有就真的阻塞 ``timeout`` 秒（不能空转）。

        ``timeout <= 0`` 直接返回 ``None``（真 Redis 的 ``timeout=0`` 是永久阻塞，替身不能照抄）。
        """
        for key in keys:
            queue = self.wakes.get(key)
            if queue:
                return key, queue.pop(0)
        if timeout > 0:
            await asyncio.sleep(float(timeout))
        return None


#: 租约脚本（三处 ``EXPIRE`` 全在这三段里，改动它们必须同时改替身与本守卫）。
_LEASE_LUA_SCRIPTS: tuple[tuple[str, str], ...] = (
    ("_ACQUIRE_ONE_LUA", redis_lease._ACQUIRE_ONE_LUA),
    ("_ACQUIRE_BATCH_LUA", redis_lease._ACQUIRE_BATCH_LUA),
    ("_RENEW_LUA", redis_lease._RENEW_LUA),
)

#: 唯一允许的无条件 ``EXPIRE``：轮转游标键的固定 86400（全站同一个值，不存在「谁把谁改小」）。
_UNCONDITIONAL_EXPIRE_ALLOWED = "redis.call('EXPIRE', KEYS[1], 86400)"


def test_lease_lua_scripts_expire_only_after_comparing_ttl() -> None:
    """三处 ``EXPIRE`` 都必须先比当前 ``TTL``：这是「只延长不缩短」的唯一硬证据。

    ``_FakeRedisEval`` 是用 Python 重写的 Lua 语义，它只能证明「脚本语义被同步改坏」会红，
    看不见 Lua 源码本身。而这条不变量失效时**没有任何运行时报错**：短 TTL 请求把长租约的
    ZSET 改早，会在几百秒后无声无息地连租约一起删掉，并发上限就这样悄悄失守。
    所以直接钉死源码结构：凡不经 ``TTL`` 比较的 ``EXPIRE`` 一律判红。
    """
    for name, script in _LEASE_LUA_SCRIPTS:
        assert "redis.call('TTL'" in script, f"{name} 必须先读当前 TTL 才能只延长不缩短"
        lines = [line.strip() for line in script.splitlines() if line.strip()]
        for idx, line in enumerate(lines):
            if "redis.call('EXPIRE'" not in line:
                continue
            guarded_by_ttl = idx > 0 and lines[idx - 1].endswith("then")
            assert guarded_by_ttl or line == _UNCONDITIONAL_EXPIRE_ALLOWED, (
                f"{name} 第 {idx + 1} 行的 EXPIRE 没被 TTL 比较包住：{line}"
            )


def test_script_cache_lock_stays_reentrant() -> None:
    """``redis_lease._script_cache_lock`` 必须可重入。

    为什么值得单独钉死：脚本缓存的值（redis-py 的 ``Script`` / ``AsyncScript``）**强引用**
    它创建的客户端，所以「丢掉缓存项」可能同时是「送走一个客户端」——``weakref.finalize``
    会在同一线程**同步**跑 ``_evict_scripts``，它要拿的正是这把锁。于是持锁清理 = 同线程自锁。
    这类死锁没有任何报错、也没有超时（``pytest.ini`` 的 ``timeout_func_only=True`` 只给用例主体
    计时，fixture teardown 与解释器退出都不在内），唯一表现是「整个 pytest 进程永久不返回」。
    实测中过两次：一次在 fixture teardown，一次是 ``test_redis_lease_real_redis.py`` 跑完
    9 条后在解释器退出阶段（后者靠 ``kill -s ABRT`` 拿到栈才定位到）。
    """
    assert isinstance(redis_lease._script_cache_lock, type(threading.RLock()))


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedisEval:
    fake = _FakeRedisEval()
    #: 异步外壳只建一次：``_script()`` 按 ``id(客户端)`` 缓存脚本，每次调用都新建一个
    #: 外壳会让缓存项随外壳立刻失效，等于每轮重抢都重新注册一遍脚本。
    async_fake = _FakeAsyncRedisEval(fake)
    redis_lease.reset_caches()
    reset_shared_pools()
    monkeypatch.setattr(redis_lease, "get_redis_client", lambda: fake)
    monkeypatch.setattr(redis_lease, "get_async_redis_client", lambda: async_fake)
    monkeypatch.setattr(key_health, "cooling_map", lambda _p, _k: {})
    monkeypatch.setattr(key_health, "mark_cooling", lambda *_a, **_kw: None)
    monkeypatch.setattr(key_health, "clear_cooling", lambda *_a, **_kw: None)
    yield fake
    redis_lease.reset_caches()
    reset_shared_pools()


class TestRedisAtomicLease:
    def test_cross_process_pools_share_exact_limit_without_process_count_division(
        self, fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """进程数设为 10 时，旧折算公式彻底失效；Redis 租约下 2 把 Key × 3 = 精确 6 槽。"""
        monkeypatch.setenv(PROCESS_COUNT_ENV, "10")
        monkeypatch.setenv(WAIT_SECONDS_ENV, "0")
        monkeypatch.setenv(STRICT_LIMIT_ENV, "1")

        # 两个独立 KeyPool 实例模拟两个 gunicorn worker 进程
        worker_a = KeyPool(["sk-1", "sk-2"], concurrency_per_key=3, provider="law-gw", scale_local_limit=True)
        worker_b = KeyPool(["sk-1", "sk-2"], concurrency_per_key=3, provider="law-gw", scale_local_limit=True)

        held = []
        for i in range(6):
            pool = worker_a if i % 2 == 0 else worker_b
            lease = pool.acquire_slot("kimi-2.6", timeout=0.0)
            assert lease is not None and lease.distributed is True
            held.append((pool, lease))

        assert worker_a.active_counts == [3, 3]
        assert worker_b.active_counts == [3, 3]

        # 第 7 个请求严格背压，绝不超限顶穿网关
        assert worker_a.acquire_slot("kimi-2.6", timeout=0.0) is None
        assert worker_a.saturated("kimi-2.6") is True
        assert worker_a.rate_limited("kimi-2.6") is True

        # worker_a 释放一个槽后，worker_b 立刻能拿到
        pool0, lease0 = held.pop(0)
        pool0.release_slot(lease0, success=True, model="kimi-2.6")
        got = worker_b.acquire_slot("kimi-2.6", timeout=0.0)
        assert got is not None
        assert got.index == lease0.index

    def test_async_waiter_wakes_when_other_process_releases(
        self, fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(STRICT_LIMIT_ENV, "1")
        worker_a = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")
        worker_b = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")

        first = worker_a.acquire_slot("m", timeout=0.0)
        assert first is not None

        async def _run() -> Any:
            async def _release_later() -> None:
                await asyncio.sleep(0.06)
                worker_a.release_slot(first, success=True, model="m")

            releaser = asyncio.create_task(_release_later())
            try:
                return await worker_b.aacquire_slot("m", timeout=1.0)
            finally:
                await releaser

        second = asyncio.run(_run())
        assert second is not None
        assert second.lease_id != first.lease_id

    def test_expired_lease_from_crashed_worker_is_reaped(self, fake_redis: _FakeRedisEval) -> None:
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")
        lease = pool.acquire_slot("m", timeout=0.0, lease_ttl=30.0)
        assert lease is not None
        # 模拟进程崩溃未 release 且租约已过期
        fake_redis.zsets[lease.zset_key][lease.lease_id] = 1.0

        reacquired = pool.acquire_slot("m", timeout=0.0)
        assert reacquired is not None
        assert reacquired.lease_id != lease.lease_id

    def test_short_ttl_lease_never_shrinks_shared_zset_ttl(self, fake_redis: _FakeRedisEval) -> None:
        """P0：后到的 120s 租约不得把 300s 租约所在的 ZSET 提前过期。

        MCP 检索（120s）、服务通道（``max(120, timeout+15)``）、broker（150s）、多答轮次
        （``ROUND_LEASE_TTL_SECONDS=300``）共用同一组 ZSET。旧脚本无条件 ``EXPIRE``，
        120s 的请求会把 ZSET 的到期时刻改到 150s 后，300s 的长流跑到一半租约凭空消失。
        """
        long_pool = KeyPool(["sk-1"], concurrency_per_key=2, provider="law-gw")
        short_pool = KeyPool(["sk-1"], concurrency_per_key=2, provider="law-gw")

        long_lease = long_pool.acquire_slot("m", timeout=0.0, lease_ttl=300.0)
        assert long_lease is not None and long_lease.distributed is True
        zkey = long_lease.zset_key
        long_deadline = fake_redis.expires_at[zkey]
        assert fake_redis.ttl(zkey) >= 300

        short_lease = short_pool.acquire_slot("m", timeout=0.0, lease_ttl=120.0)
        assert short_lease is not None and short_lease.zset_key == zkey

        # 关键断言：ZSET 的到期时刻一个字节都没被改写，两个租约都还在
        assert fake_redis.expires_at[zkey] == long_deadline
        assert fake_redis.ttl(zkey) >= 300
        assert set(fake_redis.zsets[zkey]) == {long_lease.lease_id, short_lease.lease_id}

        # 替身必须真的会过期，否则上面两条断言毫无意义：让 key 的 TTL 到点，整个 ZSET 蒸发
        fake_redis.expires_at[zkey] = time.time() - 1.0
        assert fake_redis.ttl(zkey) == -2
        assert zkey not in fake_redis.zsets
        assert redis_lease.inflight_counts("law-gw", ["sk-1"]) == [0]

    def test_renew_never_shrinks_shared_zset_ttl(self, fake_redis: _FakeRedisEval) -> None:
        """``_RENEW_LUA`` 同样只延长不缩短：用 120s 续一个 300s 租约不得埋掉整个 ZSET。"""
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")
        lease = pool.acquire_slot("m", timeout=0.0, lease_ttl=300.0)
        assert lease is not None
        zkey = lease.zset_key
        long_deadline = fake_redis.expires_at[zkey]

        assert pool.renew_slot(lease, lease_ttl=120.0) is True

        # 本租约自己的 score 确实被推到了「现在 + 120s」（续期本身没坏）……
        assert fake_redis.zsets[zkey][lease.lease_id] == pytest.approx(time.time() + 120.0, abs=5.0)
        # ……但整个 ZSET 的到期时刻仍由原来那个长 TTL 说了算
        assert fake_redis.expires_at[zkey] == long_deadline
        assert fake_redis.ttl(zkey) >= 300

    def test_socket_timeout_degrades_to_local_accounting(
        self, fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Redis 超时/断连必须退回进程内记账：降级链不能把请求直接打死。

        抛的正是 ``REDIS_SOCKET_TIMEOUT_SECONDS`` 到点后 redis-py 抛的那个异常：它是
        ``RedisError`` 的子类，所以能被 ``CACHE_ERRORS`` 接住 → ``(False, None)`` →
        ``KeyPool._acquire_local``。这条链是整套 fail-open 的全部依据，断了就是全站 500。
        """

        class _TimedOutRedis:
            def __init__(self) -> None:
                self.calls = 0

            def eval(self, *_args: Any, **_kwargs: Any) -> Any:
                self.calls += 1
                raise redis.exceptions.TimeoutError("Timeout reading from socket（socket_timeout=2）")

        broken = _TimedOutRedis()
        monkeypatch.setattr(redis_lease, "get_redis_client", lambda: broken)
        pool = KeyPool(["sk-1", "sk-2"], concurrency_per_key=1, provider="law-gw")

        lease = pool.acquire_slot("m", timeout=0.0)
        assert broken.calls == 1, "必须真的打过 Redis eval（否则这条降级链没被验证）"
        assert lease is not None
        assert lease.distributed is False, "Redis 不可用时必须降级到进程内租约"
        assert pool.active_counts == [1, 0]
        pool.release_slot(lease, success=True, model="m")
        assert pool.active_counts == [0, 0]

    def test_renew_extends_active_lease_and_never_resurrects_released(self, fake_redis: _FakeRedisEval) -> None:
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")
        lease = pool.acquire_slot("m", timeout=0.0, lease_ttl=30.0)
        assert lease is not None
        before = fake_redis.zsets[lease.zset_key][lease.lease_id]

        assert pool.renew_slot(lease, lease_ttl=120.0) is True
        assert fake_redis.zsets[lease.zset_key][lease.lease_id] > before

        pool.release_slot(lease, success=True, model="m")
        # 已释放的租约续期必须返回 False，绝不能复活
        assert pool.renew_slot(lease, lease_ttl=120.0) is False
        assert pool.active_counts == [0]

    def test_key_scheduler_and_key_pool_share_same_redis_slots(self, fake_redis: _FakeRedisEval) -> None:
        """多答 KeyScheduler 占住的槽位，服务通道 KeyPool 必须实时可见。"""
        sched = KeyScheduler()
        sched.reset()
        leases = sched.allocate(["sk-1", "sk-2"], 1, concurrency=1, provider="law-gw")
        assert len(leases) == 1
        taken_key = leases[0].key

        pool = KeyPool(["sk-1", "sk-2"], concurrency_per_key=1, provider="law-gw")
        slot = pool.acquire_slot("m", timeout=0.0)
        assert slot is not None
        assert slot.key != taken_key, "KeyPool 与 KeyScheduler 必须共享同一组 Redis 槽位"

        leases[0].release()
        pool.release_slot(slot, success=True, model="m")
        assert pool.active_counts == [0, 0]


class TestCentralKeyBrokerASGI:
    @staticmethod
    def _provider(keys: list[str], concurrency: int = 2) -> OpenAIProviderConfig:
        return OpenAIProviderConfig(
            name="law-gw",
            base_url="http://gateway.local:4000/v1",
            api_keys=keys,
            default_model="kimi-2.6",
            extra_models=["kimi-2.6"],
            concurrency_per_key=concurrency,
            timeout=60,
            enabled=True,
        )

    def test_healthz_and_auth_and_ssrf_guard(self, fake_redis: _FakeRedisEval) -> None:
        provider = self._provider(["sk-secret-1"])

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        app = broker.create_broker_app(provider_loader=_load, auth_token="top-secret-token")

        async def _run() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://broker.local") as client:
                r = await client.get("/healthz")
                assert r.status_code == 200
                assert r.json() == {"ok": True, "redis": True}

                # 缺令牌被拒 401
                assert (await client.get("/broker/status")).status_code == 401
                # 错误令牌被拒 401
                assert (
                    await client.get("/broker/status", headers={"Authorization": "Bearer wrong"})
                ).status_code == 401
                # 合法令牌返回状态且绝不含明文 Key
                ok = await client.get("/broker/status", headers={"Authorization": "Bearer top-secret-token"})
                assert ok.status_code == 200
                assert "sk-secret-1" not in ok.text
                data = ok.json()
                assert data["providers"][0]["total_capacity"] == 2

                # 非白名单路径一律 403（防 SSRF/开放代理）
                bad_path = await client.post(
                    "/admin/internal",
                    headers={"Authorization": "Bearer top-secret-token"},
                    json={"model": "kimi-2.6"},
                )
                assert bad_path.status_code == 403

        asyncio.run(_run())

    def test_transparent_429_failover_and_streaming_release(self, fake_redis: _FakeRedisEval) -> None:
        """Key 1 返回 429 后 Broker 透明切换到 Key 2，客户端直接拿到 200 SSE，且结束后归还租约。"""
        provider = self._provider(["sk-bad", "sk-good"], concurrency=1)
        seen_auth: list[str] = []

        def _upstream_handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            seen_auth.append(auth)
            if auth == "Bearer sk-bad":
                return httpx.Response(
                    429,
                    headers={"retry-after": "60", "content-type": "application/json"},
                    json={"error": {"message": "rate limited"}},
                )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
            )

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_upstream_handler))
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream_client, auth_token="tok")

        async def _run() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://broker.local") as client:
                resp = await client.post(
                    "/v1/chat/completions",
                    headers={"Authorization": "Bearer tok"},
                    json={"model": "kimi-2.6", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
                )
                assert resp.status_code == 200
                assert b'"content":"ok"' in resp.content

                # 结束后 Redis 租约全部归零
                status = await client.get("/broker/status", headers={"Authorization": "Bearer tok"})
                assert status.json()["providers"][0]["active_total"] == 0
            await upstream_client.aclose()

        asyncio.run(_run())
        assert "Bearer sk-good" in seen_auth

    def test_client_400_passes_through_without_retry_or_cooldown(self, fake_redis: _FakeRedisEval) -> None:
        provider = self._provider(["sk-1", "sk-2"], concurrency=1)
        calls = 0

        def _upstream_handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(400, json={"error": {"message": "context too long"}})

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_upstream_handler))
        app = broker.create_broker_app(
            provider_loader=_load, http_client=upstream_client, auth_token="", allow_unauth=True
        )

        async def _run() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://broker.local") as client:
                resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
                assert resp.status_code == 400
                assert json.loads(resp.content)["error"]["message"] == "context too long"
            await upstream_client.aclose()

        asyncio.run(_run())
        assert calls == 1, "400 客户端错不该换 Key 重放"

    def test_broker_request_audit_log_has_caller_provider_status_without_secrets(
        self, fake_redis: _FakeRedisEval, caplog: pytest.LogCaptureFixture
    ) -> None:
        """逐请求审计：含 caller/provider/status 且不含 token 明文/请求体关键词。"""
        provider = self._provider(["sk-audit-upstream-key"])
        caller_token = "tok-placeholder-redis-audit"
        body_marker = "BODY-MARKER-NOT-FOR-LOGS"

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        def _handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}},
            )

        async def _run() -> None:
            upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
            app = broker.create_broker_app(
                provider_loader=_load,
                http_client=upstream_client,
                auth_identities={"redis-caller": caller_token},
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://broker.local"
            ) as client:
                with caplog.at_level("INFO", logger=broker.logger.name):
                    resp = await client.post(
                        "/v1/chat/completions",
                        headers={"Authorization": f"Bearer {caller_token}"},
                        json={"model": "kimi-2.6", "messages": [{"role": "user", "content": body_marker}]},
                    )
                    assert resp.status_code == 200
            await upstream_client.aclose()

        asyncio.run(_run())
        rows = [r for r in caplog.records if r.getMessage() == "broker_request"]
        assert rows
        row = rows[-1]
        assert getattr(row, "caller", "") == "redis-caller"
        assert getattr(row, "provider", "") == "law-gw"
        assert getattr(row, "status", None) == 200
        assert getattr(row, "tokens", None) == 3
        dumped = " ".join(f"{r.getMessage()} {vars(r)!r}" for r in rows)
        assert caller_token not in dumped
        assert "sk-audit-upstream-key" not in dumped
        assert body_marker not in dumped

    def test_returns_429_when_all_slots_busy(self, fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(WAIT_SECONDS_ENV, "0")
        # 光设池的 ``FACHUAN_KEY_WAIT_SECONDS`` 到不了这条路径：Broker 用**自己的**预算
        # （``broker_request_wait_seconds()``，默认 20s）显式传给 ``aacquire_slot(timeout=...)``。
        # 不把那个预算也归零，本用例就会白白真睡 20s 才断言 429（断言本身一字未改）。
        monkeypatch.setenv(broker.BROKER_REQUEST_WAIT_ENV, "0")
        monkeypatch.setenv(STRICT_LIMIT_ENV, "1")
        provider = self._provider(["sk-only"], concurrency=1)

        # 模拟另一进程已占满这把 Key 的唯一槽位
        other_pool = KeyPool(["sk-only"], concurrency_per_key=1, provider="law-gw")
        held = other_pool.acquire_slot("kimi-2.6", timeout=0.0)
        assert held is not None

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: pytest.fail("满槽时不应发往上游")))
        app = broker.create_broker_app(
            provider_loader=_load, http_client=upstream_client, auth_token="", allow_unauth=True
        )

        async def _run() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://broker.local") as client:
                resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
                assert resp.status_code == 429
                assert resp.headers.get("retry-after") == "5"
            await upstream_client.aclose()

        asyncio.run(_run())
        other_pool.release_slot(held, success=True, model="kimi-2.6")


class TestAgentBrokerRouting:
    def test_pi_and_gateway_cache_route_through_central_broker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("FACHUAN_PI_GATEWAY_URL", raising=False)
        monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
        expected_broker_tok = "broker-tok-xyz"
        upstream_key = "sk-upstream-1"
        monkeypatch.setenv(broker.BROKER_URL_ENV, "http://127.0.0.1:8012/v1")
        monkeypatch.setenv(broker.BROKER_TOKEN_ENV, expected_broker_tok)

        # 1) gateway_cache（codex / antigravity / claude / cline / opencode / qoder）
        gw = GatewaySettings(
            name="law-gw",
            base_url="http://upstream.internal:4000/v1",
            concurrency_per_key=3,
            api_keys=(upstream_key,),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
        )
        target = resolve_gateway_target(gw, "kimi-2.6", api_key=upstream_key)
        assert target is not None
        assert target.base_url == "http://127.0.0.1:8012/v1"
        assert target.api_key == expected_broker_tok
        assert upstream_key not in target.api_key

        # 2) pi models.json
        fake_provider = type(
            "_Prov",
            (),
            {
                "name": "law-gw",
                "base_url": "http://upstream.internal:4000/v1",
                "api_keys": upstream_key,
                "default_model": "kimi-2.6",
                "extra_models": "",
                "enable_thinking": False,
                "vision_model": "",
            },
        )()
        models_json = build_models_json("kimi-2.6", provider=fake_provider)
        assert models_json is not None
        fachuan = models_json["providers"]["fachuan"]
        assert fachuan["baseUrl"] == "http://127.0.0.1:8012/v1"
        assert fachuan["apiKey"] == expected_broker_tok


class TestBrokerTokenUsage:
    """经 Broker 的响应 usage 必须回传 KeyPool 的 60 秒窗口（V2-new-5：tpm 不再恒 0）。"""

    @staticmethod
    def _provider(keys: list[str], concurrency: int = 2) -> OpenAIProviderConfig:
        return OpenAIProviderConfig(
            name="law-gw",
            base_url="http://gateway.local:4000/v1",
            api_keys=keys,
            default_model="kimi-2.6",
            extra_models=["kimi-2.6"],
            concurrency_per_key=concurrency,
            timeout=60,
            enabled=True,
        )

    def test_non_stream_usage_recorded_in_key_pool_window(self, fake_redis: _FakeRedisEval) -> None:
        provider = self._provider(["sk-usage-nonstream"], concurrency=1)

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        def _handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "id": "chatcmpl-placeholder",
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
                },
            )

        async def _run() -> None:
            upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
            app = broker.create_broker_app(
                provider_loader=_load, http_client=upstream_client, auth_token="", allow_unauth=True
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://broker.local"
            ) as client:
                resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
                assert resp.status_code == 200
                status = await client.get("/broker/status")
                assert status.status_code == 200
                row = status.json()["providers"][0]
                assert row["tokens_60s_total"] == 18
                assert row["rate_snapshot"][0]["tokens_60s"] == 18
            await upstream_client.aclose()

        asyncio.run(_run())
        pool = shared_pool("law-gw", ["sk-usage-nonstream"], 1)
        rows = {item["index"]: item for item in pool.rate_snapshot()}
        assert rows[1]["tokens_60s"] == 18

    def test_stream_responses_usage_recorded_in_key_pool_window(self, fake_redis: _FakeRedisEval) -> None:
        """OpenAI responses 的 SSE 终态 ``response.completed`` 带 usage（input/output_tokens）。"""
        provider = self._provider(["sk-usage-stream"], concurrency=1)
        sse = (
            b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n'
            b'data: {"type":"response.completed","response":{"usage":{"input_tokens":9,'
            b'"output_tokens":4,"total_tokens":13}}}\n\n'
        )

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        def _handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse)

        async def _run() -> None:
            upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
            app = broker.create_broker_app(
                provider_loader=_load, http_client=upstream_client, auth_token="", allow_unauth=True
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://broker.local"
            ) as client:
                resp = await client.post("/v1/responses", json={"model": "kimi-2.6", "stream": True})
                assert resp.status_code == 200
                status = await client.get("/broker/status")
                row = status.json()["providers"][0]
                assert row["tokens_60s_total"] == 13
            await upstream_client.aclose()

        asyncio.run(_run())
        pool = shared_pool("law-gw", ["sk-usage-stream"], 1)
        rows = {item["index"]: item for item in pool.rate_snapshot()}
        assert rows[1]["tokens_60s"] == 13

    def test_anthropic_messages_usage_recorded(self, fake_redis: _FakeRedisEval) -> None:
        """Anthropic ``/v1/messages`` 非流式 ``input_tokens/output_tokens``。"""
        provider = self._provider(["sk-usage-anthropic"], concurrency=1)

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        def _handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "id": "msg-placeholder",
                    "type": "message",
                    "content": [{"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 6, "output_tokens": 4},
                },
            )

        async def _run() -> None:
            upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
            app = broker.create_broker_app(
                provider_loader=_load, http_client=upstream_client, auth_token="", allow_unauth=True
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://broker.local"
            ) as client:
                resp = await client.post("/v1/messages", json={"model": "kimi-2.6", "messages": []})
                assert resp.status_code == 200
            await upstream_client.aclose()

        asyncio.run(_run())
        pool = shared_pool("law-gw", ["sk-usage-anthropic"], 1)
        rows = {item["index"]: item for item in pool.rate_snapshot()}
        assert rows[1]["tokens_60s"] == 10

    def test_release_lease_receives_parsed_tokens(
        self, fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """回归：``_RequestBudget`` 必须把解析到的 usage 透传给 ``_release_lease(tokens=...)``。"""
        provider = self._provider(["sk-usage-kwargs"], concurrency=1)
        captured: list[int] = []
        original = broker._release_lease

        async def _spy(pool: KeyPool, lease: Any, **kwargs: Any) -> None:
            captured.append(int(kwargs.get("tokens", -1)))
            await original(pool, lease, **kwargs)

        monkeypatch.setattr(broker, "_release_lease", _spy)

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        def _handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}},
            )

        async def _run() -> None:
            upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
            app = broker.create_broker_app(
                provider_loader=_load, http_client=upstream_client, auth_token="", allow_unauth=True
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://broker.local"
            ) as client:
                resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
                assert resp.status_code == 200
            await upstream_client.aclose()

        asyncio.run(_run())
        assert captured == [7]
