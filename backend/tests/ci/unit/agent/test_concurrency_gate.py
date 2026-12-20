"""``ConcurrencyGate`` —— 进程内信号量 + 可选 Redis ZSET 租约的并发闸门。

不连真 Redis：闸门只经 ``event_bus.raw_redis_client`` 取客户端，本文件在**那一层**
打桩并按脚本语义模拟 ZSET（含过期清理），所以断言的是「闸门怎么用 Redis」，
而不是「本机 Redis 能不能用」。
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from apps.agent.backends import concurrency_gate
from apps.agent.backends.concurrency_gate import LEASE_TTL_SECONDS, ConcurrencyGate


class _FakeLeaseRedis:
    """内存版 redis：只实现闸门用到的 ``eval``（三个租约脚本按语义模拟）。

    记录每次 ``eval`` 的 (脚本, 参数)，用来断言上限 / TTL 是跟着同一条脚本一起
    发出去的（而不是先 ``ZCARD`` 再 ``ZADD`` 两次往返）。
    """

    def __init__(self) -> None:
        #: key → {member: 过期时刻(ms)}，等价于一个 ZSET。
        self.leases: dict[str, dict[str, float]] = {}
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
        zset = self.leases.setdefault(key, {})
        if kind == "acquire":
            now, limit, expire_at, member, _pexpire_ms = keys_and_args[1:]
            for stale in [m for m, exp in zset.items() if exp <= now]:
                del zset[stale]
            if len(zset) >= limit:
                return 0
            zset[member] = expire_at
            return 1
        if kind == "renew":
            member, expire_at, _pexpire_ms = keys_and_args[1:]
            if member not in zset:
                return 0
            zset[member] = expire_at
            return 1
        member = keys_and_args[1]
        return 1 if zset.pop(member, None) is not None else 0

    def _kind(self, script: str) -> str:
        if script == concurrency_gate._ACQUIRE_SCRIPT:
            return "acquire"
        if script == concurrency_gate._RELEASE_SCRIPT:
            return "release"
        if script == concurrency_gate._RENEW_SCRIPT:
            return "renew"
        raise AssertionError(f"未知闸门脚本：{script!r}")


def _install_fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeLeaseRedis:
    """让闸门拿到进程内 fake（``_redis_client`` 每次调用才 import，替 event_bus 那层）。"""
    from apps.agent.services import event_bus

    fake = _FakeLeaseRedis()
    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def _no_real_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认无 Redis（缓存后端是 LocMem 时的真实形态）：闸门走进程内那层。"""
    from apps.agent.services import event_bus

    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: None)


class TestInProcessFallback:
    """Redis 不可用时，进程内信号量就是唯一那道闸（本地 / 单测不会变成无上限）。"""

    def test_size_bounds_concurrent_acquisitions(self) -> None:
        gate = ConcurrencyGate("unit", 2)
        assert gate.try_acquire() is True
        assert gate.try_acquire() is True
        assert gate.try_acquire() is False  # 满员是返回 False，不是抛异常
        assert gate.held == 2
        gate.release()
        assert gate.try_acquire() is True

    def test_release_without_acquire_is_noop(self) -> None:
        gate = ConcurrencyGate("unit", 1)
        gate.release()  # 不得把信号量减到超额（BoundedSemaphore 会直接抛 ValueError）
        assert gate.held == 0
        assert gate.try_acquire() is True

    def test_size_zero_is_clamped_to_one(self) -> None:
        assert ConcurrencyGate("unit", 0).size == 1

    def test_name_and_key_are_exposed(self) -> None:
        gate = ConcurrencyGate("dsh_harness", 4)
        assert gate.name == "dsh_harness"
        assert gate.key == f"{concurrency_gate.KEY_PREFIX}dsh_harness"


class TestRedisLease:
    """Redis 可用时追加 ZSET 租约层，容量跨 worker 共享。"""

    def test_acquire_writes_lease_with_limit_and_ttl_in_one_eval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 2, heartbeat_seconds=0)

        assert gate.try_acquire() is True

        assert len(fake.eval_calls) == 1
        script, args = fake.eval_calls[0]
        assert script == concurrency_gate._ACQUIRE_SCRIPT
        key, now_ms, limit, expire_at, member, pexpire_ms = args
        assert key == gate.key
        assert limit == 2
        assert pexpire_ms == int(LEASE_TTL_SECONDS * 1000)
        assert expire_at - now_ms == int(LEASE_TTL_SECONDS * 1000)
        assert fake.leases[gate.key][member] == expire_at

    def test_global_capacity_full_returns_false_and_returns_in_process_slot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 2, heartbeat_seconds=0)
        # 别的 worker 已占满这两个执行位（租约远未过期）
        fake.leases[gate.key] = {"other-a": 9e15, "other-b": 9e15}

        assert gate.try_acquire() is False

        assert gate.held == 0  # 没占到：不能留下半占的进程内配额
        # 「进程内那格已归还」的证明：别人腾出一格后立刻能占到
        fake.leases[gate.key] = {"other-a": 9e15}
        assert gate.try_acquire() is True
        assert gate.held == 1

    def test_release_removes_only_own_lease(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 3, heartbeat_seconds=0)
        fake.leases[gate.key] = {"other": 9e15}

        assert gate.try_acquire() is True
        assert gate.try_acquire() is True
        assert len(fake.leases[gate.key]) == 3

        gate.release()
        gate.release()
        assert list(fake.leases[gate.key]) == ["other"]
        assert gate.held == 0

    def test_expired_leases_are_pruned_before_counting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 1, heartbeat_seconds=0)
        # 被 kill 的 worker 留下的僵尸租约（过期时刻在过去）
        fake.leases[gate.key] = {"dead-worker": 1.0}

        assert gate.try_acquire() is True

        assert len(fake.leases[gate.key]) == 1
        assert "dead-worker" not in fake.leases[gate.key]


class TestDegradation:
    """Redis 故障时降级为进程内那层：不误报满员，也不静默变成无上限。"""

    def test_redis_error_falls_back_to_in_process(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_redis(monkeypatch)
        fake.fail_on = "acquire"
        gate = ConcurrencyGate("unit", 1, heartbeat_seconds=0)

        with caplog.at_level(logging.WARNING):
            assert gate.try_acquire() is True

        assert gate.held == 1
        assert any("并发闸门 Redis 租约不可用" in r.message for r in caplog.records)
        # 降级后本进程上限仍然生效
        assert gate.try_acquire() is False
        gate.release()
        assert gate.held == 0
        assert fake.leases.get(gate.key, {}) == {}

    def test_release_error_is_best_effort(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 1, heartbeat_seconds=0)
        assert gate.try_acquire() is True
        fake.fail_on = "release"

        with caplog.at_level(logging.WARNING):
            gate.release()  # Redis 抖动不应中断调用方收尾

        assert gate.held == 0
        assert any("释放并发闸门租约失败" in r.message for r in caplog.records)
        # 进程内那一格确实还回去了（漏还会表现为「本进程永久满」）。
        # Redis 侧那条租约 ZREM 没成功，靠 TTL 自愈；所以看进程内层就把 Redis 拿掉。
        from apps.agent.services import event_bus

        monkeypatch.setattr(event_bus, "raw_redis_client", lambda: None)
        assert gate.try_acquire() is True

    def test_degraded_release_does_not_touch_redis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_redis(monkeypatch)
        fake.fail_on = "acquire"
        gate = ConcurrencyGate("unit", 1, heartbeat_seconds=0)
        assert gate.try_acquire() is True
        fake.fail_on = None

        gate.release()

        # 降级占位没有 Redis 租约，释放时不该凭空 ZREM 一个不存在的 member
        assert all(script != concurrency_gate._RELEASE_SCRIPT for script, _ in fake.eval_calls)
        assert gate.held == 0


class TestLeaseHeartbeat:
    """持有期间心跳续期：dsh 一轮上限 1800s，TTL 300s 不续期就会被别的 worker 回收。"""

    def test_ttl_is_shorter_than_task_ceiling_and_heartbeat_much_shorter_than_ttl(self) -> None:
        from apps.agent.services.chat.detached import DETACHED_TIMEOUT_S

        assert concurrency_gate.LEASE_TTL_SECONDS < DETACHED_TIMEOUT_S  # 靠心跳，不靠超长 TTL
        assert concurrency_gate.HEARTBEAT_SECONDS < concurrency_gate.LEASE_TTL_SECONDS

    def test_heartbeat_push_score_of_own_lease_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 2, heartbeat_seconds=0.01)
        assert gate.try_acquire() is True
        key = gate.key
        other = fake.leases[key][next(iter(fake.leases[key]))]

        import time

        deadline = time.time() + 2
        renewed = False
        while time.time() < deadline:
            if any(script == concurrency_gate._RENEW_SCRIPT for script, _ in fake.eval_calls):
                renewed = True
                break
            time.sleep(0.02)
        assert renewed, "心跳线程未发续期脚本"
        member = next(iter(fake.leases[key]))
        assert fake.leases[key][member] > other  # score 被推到更晚
        # 别人的 member 不能被续期脚本碰上：续期参数只带自己的 member
        renew_calls = [args for script, args in fake.eval_calls if script == concurrency_gate._RENEW_SCRIPT]
        assert all(args[1] == member for args in renew_calls)
        gate.release()
        gate._heartbeat_thread and gate._heartbeat_thread.join(timeout=1)

    def test_heartbeat_stops_after_release_and_restarts_on_next_acquire(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 2, heartbeat_seconds=0.01)
        assert gate.try_acquire() is True
        gate.release()
        assert gate._heartbeat_thread is None  # 释放即清引用，下一个 acquire 才能重建

        calls_before = len(fake.eval_calls)
        assert gate.try_acquire() is True
        assert gate._heartbeat_thread is not None
        assert gate._heartbeat_thread.is_alive() or len(fake.eval_calls) > calls_before
        gate.release()

    def test_renew_returns_zero_when_member_already_gone(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 1, heartbeat_seconds=0)
        assert gate.try_acquire() is True
        fake.leases[gate.key] = {}  # 租约已被回收 / 键被清空

        with caplog.at_level(logging.WARNING):
            gate._renew_members([m for m in gate._leases if m is not None])

        assert any("并发闸门租约已失效" in r.message for r in caplog.records)
        gate.release()

    def test_renew_error_does_not_raise(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_redis(monkeypatch)
        gate = ConcurrencyGate("unit", 1, heartbeat_seconds=0)
        assert gate.try_acquire() is True
        fake.fail_on = "renew"

        with caplog.at_level(logging.WARNING):
            gate._renew_members([m for m in gate._leases if m is not None])

        assert any("并发闸门租约续期失败" in r.message for r in caplog.records)
        gate.release()
