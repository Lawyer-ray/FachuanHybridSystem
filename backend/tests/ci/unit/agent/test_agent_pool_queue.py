"""进程池排队可见性与排队超时（P1-1）。

背景：池容量是「限流器」不是缓存池。容量 4 时第 5 个用户开始排队，
旧实现用裸 `asyncio.Semaphore` 无限等——用户盯着转圈、HTTP 连接挂着、
最后两头超时且查不到原因。这里补三件事：排队位置可见、排队超时、
结束时排队计数归零。

R2 之后全机闸门从「固定计数 INCR/DECR + TTL 300」换成「带身份的 ZSET 租约」：
本文件同时守护租约语义（只删自己的 member、过期成员清理、心跳续期）、
Redis 路径下的 ``saturated`` / ``waiting`` / ``on_queued`` 真实性、
无 Redis 降级路径按进程数折算容量，以及 ``shared_mcp`` 用户级凭证复制默认关闭。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path
from typing import Any

import pytest

from apps.agent.pi import pool as pool_module
from apps.agent.pi.pool import PiProcessPool, PoolConfig, PoolQueueTimeoutError


class _StubSession:
    """不出真进程的会话桩；close 有微小延迟以模拟真实启动/关闭。"""

    def __init__(self, **kwargs: Any) -> None:
        self.closed = False

    async def start(self) -> None:
        await asyncio.sleep(0.05)

    async def close(self, *, abort_running: bool = False) -> None:
        self.closed = True


class _Clock:
    """可控时钟：让「租约过期 / 续期后不再过期」变成确定性断言。

    起点取真实 ``time.time()``：``_FakeZSetRedis`` 也被「池自己建的、用真实时钟的闸门」
    驱动，两套时间基准错开时会互相把对方写的租约当成过期成员清掉。
    """

    def __init__(self, start: float | None = None) -> None:
        self.now = time.time() if start is None else start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _sweep_expired(zset: dict[str, float], now_ms: float) -> None:
    """对应 Lua 里的 ``ZREMRANGEBYSCORE -inf now``：清掉 score <= now 的过期成员。"""
    for member, expire_at in list(zset.items()):
        if expire_at <= now_ms:
            del zset[member]


class _FakeZSetRedis:
    """内存版 redis：按脚本原文识别闸门的三段 Lua 并模拟 ZSET 租约语义。

    ``members[key] = {lease_id: expire_at_ms}``，另记键级 TTL 与每次 ``eval`` 的
    (脚本, 参数)，用来断言「key / TTL / lease_id 是同一条脚本一起发出去的」
    以及「release 只删自己的 member」。
    """

    def __init__(self) -> None:
        self.clock = _Clock()
        self.members: dict[str, dict[str, float]] = {}
        self.key_ttl_ms: dict[str, int] = {}
        self.eval_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fail_on: str | None = None  # "acquire" / "release" / "renew"
        self.error: BaseException = RuntimeError("redis 不可用")

    def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> int:
        assert numkeys == 1, f"闸门脚本只带一个 key，实际 numkeys={numkeys}"
        kind = self._kind(script)
        if self.fail_on == kind:
            raise self.error
        self.eval_calls.append((script, keys_and_args))
        key = keys_and_args[0]
        zset = self.members.setdefault(key, {})
        if kind == "acquire":
            now_ms, ttl_ms, size, lease_id = keys_and_args[1:]
            _sweep_expired(zset, float(now_ms))
            if len(zset) >= int(size):
                return 0
            zset[lease_id] = float(now_ms) + float(ttl_ms)
            self._extend_key_ttl(key, int(ttl_ms))
            return 1
        if kind == "release":
            return 1 if zset.pop(keys_and_args[1], None) is not None else 0
        # renew：只更新自己那条 member，member 不在就返回 0（不复活已回收的租约）
        lease_id, expire_at, ttl_ms = keys_and_args[1:]
        if lease_id not in zset:
            return 0
        zset[lease_id] = float(expire_at)
        self._extend_key_ttl(key, int(ttl_ms))
        return 1

    def occupy(self, key: str, count: int, *, prefix: str = "other-worker") -> None:
        """模拟别的 worker 占着 ``count`` 个执行位（score 设在远未来，不会被清过期）。"""
        zset = self.members.setdefault(key, {})
        for index in range(count):
            zset[f"{prefix}-{index}"] = self.clock() * 1000 + 10**9

    def _extend_key_ttl(self, key: str, ttl_ms: int) -> None:
        # 与 Lua 里的 ``PTTL < ttl_ms 才 PEXPIRE`` 同语义：键 TTL 只延长不缩短
        if self.key_ttl_ms.get(key, -1) < ttl_ms:
            self.key_ttl_ms[key] = ttl_ms

    def _kind(self, script: str) -> str:
        if script == pool_module._GATE_ACQUIRE_SCRIPT:
            return "acquire"
        if script == pool_module._GATE_RELEASE_SCRIPT:
            return "release"
        if script == pool_module._GATE_RENEW_SCRIPT:
            return "renew"
        raise AssertionError(f"未知闸门脚本：{script!r}")


def _install_fake_gate_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeZSetRedis:
    """让闸门拿到进程内 fake（``_redis_sync_client`` 每次调用才 import，替 event_bus 那层）。"""
    from apps.agent.services import event_bus

    fake = _FakeZSetRedis()
    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def _stub_pool_internals(monkeypatch: pytest.MonkeyPatch) -> Any:
    """替掉配置渲染与真进程，保留 acquire 的并发/排队逻辑不动。"""
    monkeypatch.setattr(pool_module, "write_pi_config", lambda *a, **k: None)
    monkeypatch.setattr(pool_module, "PiRpcSession", _StubSession)
    monkeypatch.setattr(
        pool_module, "layout", lambda: (Path("/tmp/stub-work"), Path("/tmp/stub-config"), Path("/tmp/stub-sessions"))
    )
    yield


class TestZSetLeaseGate:
    """全机并发闸门：ZSET 租约（member=lease_id，score=过期时间戳 ms）。"""

    KEY = "agent:pool:test_lease"

    def _gate(self, fake: _FakeZSetRedis, size: int, **kwargs: Any) -> Any:
        kwargs.setdefault("lease_ttl_s", 300)
        return pool_module._RedisGate(self.KEY, size, clock=fake.clock, **kwargs)

    def test_acquire_adds_own_member_with_expire_score(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = self._gate(fake, 4, lease_ttl_s=3600)

        assert gate.try_acquire() is True

        assert len(fake.eval_calls) == 1, "占位必须是单条 Lua 原子完成"
        script, args = fake.eval_calls[0]
        assert script == pool_module._GATE_ACQUIRE_SCRIPT
        key, now_ms, ttl_ms, size, lease_id = args
        assert (key, ttl_ms, size) == (self.KEY, 3_600_000, 4)
        assert lease_id == gate.lease_id, "ZSET member 必须是本租约的身份（uuid）"
        assert fake.members[self.KEY] == {gate.lease_id: now_ms + ttl_ms}
        assert fake.key_ttl_ms[self.KEY] == ttl_ms

    def test_lease_id_is_unique_per_gate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        first, second = self._gate(fake, 2), self._gate(fake, 2)

        assert first.lease_id != second.lease_id

    def test_default_ttl_covers_detached_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """默认租约 TTL 必须盖住 detached 任务上限，否则长任务的槽位会被提前回收。"""
        from apps.agent.services.chat.detached import DETACHED_TIMEOUT_S

        monkeypatch.delenv(pool_module.LEASE_TTL_ENV, raising=False)

        assert pool_module.resolve_lease_ttl() == pool_module.DEFAULT_LEASE_TTL_SECONDS == 3600
        assert pool_module.DEFAULT_LEASE_TTL_SECONDS > DETACHED_TIMEOUT_S

    def test_ttl_env_override_and_invalid_fallback(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        monkeypatch.setenv(pool_module.LEASE_TTL_ENV, "120")
        assert self._gate(fake, 1, lease_ttl_s=None).ttl_ms == 120_000

        monkeypatch.setenv(pool_module.LEASE_TTL_ENV, "很久")
        with caplog.at_level(logging.WARNING):
            assert pool_module.resolve_lease_ttl() == pool_module.DEFAULT_LEASE_TTL_SECONDS
        assert any(pool_module.LEASE_TTL_ENV in r.message for r in caplog.records)

    def test_full_capacity_returns_false_without_stealing_a_slot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        fake.occupy(self.KEY, 2)  # 两个执行位都被别的 worker 占着
        gate = self._gate(fake, 2)

        assert gate.try_acquire() is False  # 满员是正常排队信号，不是抛异常
        assert len(fake.members[self.KEY]) == 2, "自己没有留下租约，也没挤掉别人的"

        gate.release()  # 没占到租约，释放不得发 ZREM
        assert len(fake.members[self.KEY]) == 2
        assert len(fake.eval_calls) == 1

    def test_release_removes_only_own_member(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        fake.occupy(self.KEY, 1)
        gate = self._gate(fake, 2)

        assert gate.try_acquire() is True
        assert len(fake.members[self.KEY]) == 2

        gate.release()

        assert list(fake.members[self.KEY]) == ["other-worker-0"], "ZREM 只许删自己的 member"
        assert fake.eval_calls[-1] == (pool_module._GATE_RELEASE_SCRIPT, (self.KEY, gate.lease_id))

    def test_release_is_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = self._gate(fake, 1)

        assert gate.try_acquire() is True
        gate.release()
        gate.release()  # 重复释放不得再发一次 ZREM（迟到释放会误伤别人的槽位）

        releases = [c for c in fake.eval_calls if c[0] == pool_module._GATE_RELEASE_SCRIPT]
        assert len(releases) == 1

    def test_expired_member_is_swept_and_capacity_recovers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """进程被 SIGKILL 后没人续期：成员到 TTL 自动被清掉，容量自己回来。"""
        fake = _install_fake_gate_redis(monkeypatch)
        crashed = self._gate(fake, 1, lease_id="crashed-worker")
        assert crashed.try_acquire() is True

        gate = self._gate(fake, 1)
        assert gate.try_acquire() is False, "TTL 内确实还占着"

        fake.clock.advance(301)

        assert gate.try_acquire() is True
        assert list(fake.members[self.KEY]) == [gate.lease_id], "过期成员必须在判满之前被 ZREMRANGEBYSCORE 清掉"

    def test_renew_keeps_lease_held_past_original_ttl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """续期后持有时间可以超过占位时那一次 TTL。"""
        fake = _install_fake_gate_redis(monkeypatch)
        holder = self._gate(fake, 1)
        assert holder.try_acquire() is True

        fake.clock.advance(200)
        assert holder.renew() is True
        renewed_at_ms = int(fake.clock() * 1000)
        fake.clock.advance(200)  # 距占位 400s > 旧 TTL 300s，但距续期只有 200s

        other = self._gate(fake, 1)
        assert other.try_acquire() is False, "续期后租约必须仍在，不能被别的 worker 抢走"
        assert fake.members[self.KEY][holder.lease_id] == renewed_at_ms + holder.ttl_ms
        assert fake.key_ttl_ms[self.KEY] == holder.ttl_ms, "键 TTL 必须跟着续期延长，否则整个 ZSET 会蒸发"

    def test_renew_does_not_resurrect_reclaimed_lease(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        stale = self._gate(fake, 1)
        assert stale.try_acquire() is True

        fake.clock.advance(301)
        successor = self._gate(fake, 1)
        assert successor.try_acquire() is True

        assert stale.renew() is False, "member 已被回收时续期必须返回 False"
        assert list(fake.members[self.KEY]) == [successor.lease_id], "迟到的续期不得把别人的槽位塞回来"

    def test_eval_error_raises_unavailable_without_leak(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        fake.fail_on = "acquire"
        gate = self._gate(fake, 4)

        with pytest.raises(pool_module._RedisGateUnavailable):
            gate.try_acquire()

        assert fake.members.get(self.KEY, {}) == {}
        gate.release()
        assert fake.eval_calls == [], "脚本报错后不得盲补 ZREM/释放（不知道 ZADD 有没有落地）"

    def test_renew_error_raises_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = self._gate(fake, 1)
        assert gate.try_acquire() is True
        fake.fail_on = "renew"

        with pytest.raises(pool_module._RedisGateUnavailable):
            gate.renew()

    def test_release_failure_is_best_effort(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = self._gate(fake, 1)
        assert gate.try_acquire() is True
        fake.fail_on = "release"

        with caplog.at_level(logging.WARNING):
            gate.release()  # Redis 抖动不应中断调用方

        assert any("释放并发槽位失败" in r.message for r in caplog.records)

    def test_acquire_release_loop_leaves_zset_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = self._gate(fake, 2)

        for _ in range(5):
            assert gate.try_acquire() is True
            assert list(fake.members[self.KEY]) == [gate.lease_id]
            gate.release()
            assert fake.members[self.KEY] == {}


class TestPoolRedisPathVisibility:
    """Redis 路径下 ``waiting`` / ``saturated`` / ``on_queued`` 必须如实暴露（不能恒 0/False）。"""

    def test_acquire_holds_lease_and_releases_on_exit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)

        async def run() -> dict[str, float]:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=1))
            async with p.acquire():
                return dict(fake.members[pool_module._LEASE_KEY])

        held = asyncio.run(run())
        assert len(held) == 1, "Redis 路径必须真的在 ZSET 里占住一个 member"
        assert fake.members[pool_module._LEASE_KEY] == {}, "退出后必须 ZREM 干净"

    def test_free_gate_does_not_announce_queue(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        positions: list[int] = []

        async def run() -> tuple[bool, int]:
            p = PiProcessPool(PoolConfig(size=2, queue_timeout=1, on_queued=positions.append))
            async with p.acquire():
                await asyncio.sleep(0.01)
            return p.saturated, p.waiting

        assert asyncio.run(run()) == (False, 0)
        assert positions == []
        assert fake.members[pool_module._LEASE_KEY] == {}

    def test_full_gate_reports_waiting_and_saturated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        fake.occupy(pool_module._LEASE_KEY, 1)  # 别的 worker 把全机容量占满
        positions: list[int] = []

        async def run() -> tuple[int, bool, int]:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=0.15, on_queued=positions.append))

            async def waiter() -> None:
                with contextlib.suppress(PoolQueueTimeoutError):
                    async with p.acquire():
                        return None

            task = asyncio.create_task(waiter())
            await asyncio.sleep(0.06)
            snapshot = (p.waiting, p.saturated)
            await task
            return (*snapshot, p.waiting)

        waiting, saturated, waiting_after = asyncio.run(run())
        assert positions == [1], "Redis 路径满员时必须回调排队位置（pi_backend 的 on_queued 不能恒为 0）"
        assert (waiting, saturated) == (1, True), "waiting/saturated 在 Redis 路径必须如实为 True"
        assert waiting_after == 0, "超时退出后排队计数必须归零"

    def test_gate_error_degrades_to_in_process_semaphore(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """闸门脚本报错 → 降级进程内信号量；不得误报「容量已满」也不得留下租约。"""
        fake = _install_fake_gate_redis(monkeypatch)
        fake.fail_on = "acquire"

        async def run() -> bool:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=1))
            async with p.acquire():
                return True

        with caplog.at_level(logging.WARNING):
            assert asyncio.run(run()) is True
        assert fake.members.get(pool_module._LEASE_KEY, {}) == {}
        assert any("Redis 执行位闸门不可用" in r.message for r in caplog.records)


class TestPoolLeaseHeartbeat:
    """持有期间的心跳续期：长任务（detached 上限 1800s）不能因为没续期被清掉。"""

    def test_heartbeat_renews_while_holding(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        monkeypatch.setattr(pool_module, "_POOL_LEASE_HEARTBEAT_SECONDS", 0.02)

        async def run() -> None:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=1))
            async with p.acquire():
                await asyncio.sleep(0.1)

        asyncio.run(run())
        renews = [c for c in fake.eval_calls if c[0] == pool_module._GATE_RENEW_SCRIPT]
        assert renews, "持有期间必须有心跳 renew"
        assert all(c[1][1] != "" for c in renews), "续期必须带自己的 lease_id"
        assert fake.members[pool_module._LEASE_KEY] == {}

    def test_heartbeat_stops_after_release(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        monkeypatch.setattr(pool_module, "_POOL_LEASE_HEARTBEAT_SECONDS", 0.02)

        async def run() -> int:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=1))
            async with p.acquire():
                await asyncio.sleep(0.05)
            before = len(fake.eval_calls)
            await asyncio.sleep(0.1)
            return len(fake.eval_calls) - before

        assert asyncio.run(run()) == 0, "释放后心跳必须停掉（不能再往 ZSET 发 renew）"


class TestDegradedCapacity:
    """无 Redis 的降级路径：进程内信号量容量按进程数折算，至少 1。"""

    def _clear(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(pool_module.PROCESS_COUNT_ENV, raising=False)
        monkeypatch.delenv(pool_module.FALLBACK_PROCESS_COUNT_ENV, raising=False)

    def test_default_process_count_is_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear(monkeypatch)

        assert pool_module.process_count() == 1
        assert pool_module.degraded_capacity(4) == 4

    def test_agent_process_count_wins_over_llm(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear(monkeypatch)
        monkeypatch.setenv(pool_module.PROCESS_COUNT_ENV, "2")
        monkeypatch.setenv(pool_module.FALLBACK_PROCESS_COUNT_ENV, "5")

        assert pool_module.process_count() == 2
        assert pool_module.degraded_capacity(4) == 2

    def test_falls_back_to_llm_process_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear(monkeypatch)
        monkeypatch.setenv(pool_module.FALLBACK_PROCESS_COUNT_ENV, "3")

        assert pool_module.process_count() == 3
        assert pool_module.degraded_capacity(3) == 1

    def test_never_below_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear(monkeypatch)
        monkeypatch.setenv(pool_module.PROCESS_COUNT_ENV, "8")

        assert pool_module.degraded_capacity(4) == 1

    def test_invalid_value_falls_back_to_one(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        self._clear(monkeypatch)
        monkeypatch.setenv(pool_module.PROCESS_COUNT_ENV, "两")

        with caplog.at_level(logging.WARNING):
            assert pool_module.process_count() == 1
        assert any(pool_module.PROCESS_COUNT_ENV in r.message for r in caplog.records)

    def test_pool_semaphore_uses_folded_capacity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """2 个进程共享全机容量 2 → 每进程只给 1 个进程内槽位，后两个请求排队。"""
        self._clear(monkeypatch)
        monkeypatch.setenv(pool_module.PROCESS_COUNT_ENV, "2")
        positions: list[int] = []

        async def run() -> None:
            p = PiProcessPool(PoolConfig(size=2, queue_timeout=10, on_queued=positions.append))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.3)

            async def waiter() -> None:
                await asyncio.sleep(0.05)
                async with p.acquire():
                    await asyncio.sleep(0.01)

            await asyncio.gather(hold(), waiter(), waiter())

        asyncio.run(run())
        assert positions == [1, 2], f"折算后的进程内容量没生效: {positions}"


class TestCopyUserCredentialsDefaultOff:
    """``shared_mcp._copy_user_credentials``：默认不复制宿主目录凭证，也不许把凭据打进日志。"""

    SECRET_KEY = "sk-user-secret-value"  # pragma: allowlist secret
    SECRET_TOKEN = "user-secret-token-value"  # pragma: allowlist secret

    def _prepare(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Path]:
        from apps.agent.pi import shared_mcp

        source = tmp_path / "user-pi"
        source.mkdir()
        (source / "models.json").write_text(
            '{"providers": {"x": {"apiKey": "%s"}}}' % self.SECRET_KEY, encoding="utf-8"
        )
        (source / "auth.json").write_text('{"token": "%s"}' % self.SECRET_TOKEN, encoding="utf-8")
        monkeypatch.setenv("FACHUAN_PI_USER_DIR", str(source))
        monkeypatch.delenv(shared_mcp.COPY_USER_CREDENTIALS_ENV, raising=False)
        target = tmp_path / "cfg"
        target.mkdir()
        return shared_mcp, target

    def test_not_copied_by_default(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        shared_mcp, target = self._prepare(tmp_path, monkeypatch)

        with caplog.at_level(logging.DEBUG):
            shared_mcp._copy_user_credentials(target)

        assert not (target / "models.json").exists()
        assert not (target / "auth.json").exists()
        assert self.SECRET_KEY not in caplog.text
        assert self.SECRET_TOKEN not in caplog.text

    @pytest.mark.parametrize("value", ["true", "yes", "0", ""])
    def test_only_explicit_one_enables(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        shared_mcp, target = self._prepare(tmp_path, monkeypatch)
        monkeypatch.setenv(shared_mcp.COPY_USER_CREDENTIALS_ENV, value)

        assert shared_mcp.user_credentials_copy_enabled() is False
        shared_mcp._copy_user_credentials(target)
        assert not (target / "models.json").exists()

    def test_copied_when_explicitly_enabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        shared_mcp, target = self._prepare(tmp_path, monkeypatch)
        monkeypatch.setenv(shared_mcp.COPY_USER_CREDENTIALS_ENV, "1")

        with caplog.at_level(logging.DEBUG):
            shared_mcp._copy_user_credentials(target)

        assert (target / "models.json").exists()
        assert (target / "auth.json").exists()
        assert self.SECRET_KEY not in caplog.text, "凭据内容绝不进日志"
        assert self.SECRET_TOKEN not in caplog.text

    def test_db_rendered_models_json_not_overwritten(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        shared_mcp, target = self._prepare(tmp_path, monkeypatch)
        monkeypatch.setenv(shared_mcp.COPY_USER_CREDENTIALS_ENV, "1")
        (target / "models.json").write_text('{"rendered": "from-db"}', encoding="utf-8")

        shared_mcp._copy_user_credentials(target)

        assert (target / "models.json").read_text(encoding="utf-8") == '{"rendered": "from-db"}'
        assert (target / "auth.json").exists(), "未被数据库渲染的文件仍按开关复制"


class TestPoolQueueVisibility:
    def test_saturated_false_when_idle(self) -> None:
        async def run() -> bool:
            return PiProcessPool(PoolConfig(size=2)).saturated

        assert asyncio.run(run()) is False

    def test_saturated_true_when_all_slots_taken(self) -> None:
        positions: list[int] = []

        async def run() -> bool:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=5, on_queued=positions.append))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.3)

            async def second() -> None:
                await asyncio.sleep(0.05)
                async with p.acquire():
                    return None

            await asyncio.gather(hold(), second())
            return True

        assert asyncio.run(run()) is True
        # 第二个请求在池满时登记了排队，位置从 1 开始
        assert positions == [1]

    def test_queue_position_increments(self) -> None:
        """三个请求抢一个位置：后两个的排队位置要递增（1、2）。"""
        positions: list[int] = []

        async def run() -> None:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=10, on_queued=positions.append))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.4)

            async def waiter() -> None:
                await asyncio.sleep(0.05)
                async with p.acquire():
                    await asyncio.sleep(0.01)

            await asyncio.gather(hold(), waiter(), waiter())

        asyncio.run(run())
        assert positions == [1, 2], f"排队位置不递增: {positions}"

    def test_waiting_returns_to_zero_after_all_done(self) -> None:
        """并发结束后排队计数必须归零，否则前端会一直显示「排队中」。"""

        async def run() -> int:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=10))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.2)

            async def waiter() -> None:
                await asyncio.sleep(0.05)
                async with p.acquire():
                    await asyncio.sleep(0.01)

            await asyncio.gather(hold(), waiter())
            return p.waiting

        assert asyncio.run(run()) == 0

    def test_no_queue_announced_when_pool_free(self) -> None:
        """池没满时不该虚报排队。"""
        positions: list[int] = []

        async def run() -> None:
            p = PiProcessPool(PoolConfig(size=4, queue_timeout=5, on_queued=positions.append))
            async with p.acquire():
                await asyncio.sleep(0.01)

        asyncio.run(run())
        assert positions == []


class TestPoolQueueTimeout:
    def test_timeout_raises_readable_error(self) -> None:
        """排队超时必须抛可读异常，不能永久挂死。"""

        async def run() -> None:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=0.15))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.6)

            async def waiter() -> None:
                await asyncio.sleep(0.03)
                async with p.acquire():
                    return None

            await asyncio.gather(hold(), waiter())

        with pytest.raises(PoolQueueTimeoutError) as excinfo:
            asyncio.run(run())
        assert "排队超过" in str(excinfo.value)

    def test_zero_timeout_disables_limit(self) -> None:
        """queue_timeout=0 表示不限（内部批量场景）。"""

        async def run() -> bool:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=0))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.3)

            async def waiter() -> None:
                await asyncio.sleep(0.03)
                async with p.acquire():
                    return None

            await asyncio.gather(hold(), waiter())
            return True

        assert asyncio.run(run()) is True

    def test_timeout_does_not_leak_slot(self) -> None:
        """超时的请求不能占着信号量，否则池会被逐渐饿死。"""

        async def run() -> int:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=0.1))

            async def hold() -> None:
                async with p.acquire():
                    await asyncio.sleep(0.5)

            async def waiter() -> None:
                await asyncio.sleep(0.03)
                try:
                    async with p.acquire():
                        return None
                except PoolQueueTimeoutError:
                    return None

            await asyncio.gather(hold(), waiter())
            # 全部结束后池应可用
            async with p.acquire():
                return p.waiting

        assert asyncio.run(run()) == 0


class TestChatServiceQueueEvents:
    """chat_service 要把排队状态与排队超时翻译成前端能懂的事件。"""

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_emits_queued_activity_when_pool_saturated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services import chat_service
        from apps.agent.services.event_bus import EventBus

        class _Pool:
            waiting = 2
            saturated = True

            def acquire(self, **kwargs: Any) -> Any:
                class _A:
                    async def __aenter__(self) -> Any:
                        class _S:
                            async def prompt(self, m: str) -> None:
                                return None

                        return _S()

                    async def __aexit__(self, *exc: object) -> bool:
                        return False

                return _A()

        async def fake_stream(pi_session: Any, *, agent: str = "pi") -> Any:
            yield {"type": "delta", "content": "答"}
            yield {"type": "done"}

        async def fake_pool() -> Any:
            return _Pool()

        async def fake_model() -> str | None:
            return None

        monkeypatch.setattr("apps.agent.services.chat.pool.get_pool", fake_pool)
        monkeypatch.setattr("apps.agent.services.chat.pool._resolve_model", fake_model)
        monkeypatch.setattr("apps.agent.backends.pi_backend.stream_events", fake_stream)
        monkeypatch.setattr(EventBus, "_ensure_relay", lambda self: None)

        from asgiref.sync import sync_to_async

        session = await sync_to_async(AgentSession.objects.create)(title="t")
        events = [e async for e in chat_service.stream_chat(session=session, user_message="q", user_id=None)]

        queued = [e for e in events if e.get("status") == "queued"]
        assert len(queued) == 1
        assert queued[0]["position"] == 3  # waiting 2 人 + 自己

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_queue_timeout_becomes_friendly_message(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """排队超时给「请稍后重试」，不是堆栈也不是英文异常。"""
        from apps.agent.models import AgentSession
        from apps.agent.services import chat_service
        from apps.agent.services.event_bus import EventBus

        class _Pool:
            waiting = 0
            saturated = False

            def acquire(self, **kwargs: Any) -> Any:
                raise PoolQueueTimeoutError("agent 执行位已满，排队超过 60 秒（容量 4）")

        async def fake_pool() -> Any:
            return _Pool()

        async def fake_model() -> str | None:
            return None

        monkeypatch.setattr("apps.agent.services.chat.pool.get_pool", fake_pool)
        monkeypatch.setattr("apps.agent.services.chat.pool._resolve_model", fake_model)
        monkeypatch.setattr(EventBus, "_ensure_relay", lambda self: None)

        from asgiref.sync import sync_to_async

        session = await sync_to_async(AgentSession.objects.create)(title="t")
        events = [e async for e in chat_service.stream_chat(session=session, user_message="q", user_id=None)]

        errors = [e for e in events if e.get("type") == "error"]
        assert errors, "排队超时没有产出 error 事件"
        assert "稍后重试" in errors[0]["message"]
