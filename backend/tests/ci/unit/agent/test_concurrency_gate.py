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
    """内存版 redis：只实现闸门用到的 ``eval``（两个租约脚本按语义模拟）。

    记录每次 ``eval`` 的 (脚本, 参数)，用来断言上限 / TTL 是跟着同一条脚本一起
    发出去的（而不是先 ``ZCARD`` 再 ``ZADD`` 两次往返）。
    """

    def __init__(self) -> None:
        #: key → {member: 过期时刻(ms)}，等价于一个 ZSET。
        self.leases: dict[str, dict[str, float]] = {}
        self.eval_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fail_on: str | None = None  # "acquire" / "release"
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
        member = keys_and_args[1]
        return 1 if zset.pop(member, None) is not None else 0

    def _kind(self, script: str) -> str:
        if script == concurrency_gate._ACQUIRE_SCRIPT:
            return "acquire"
        if script == concurrency_gate._RELEASE_SCRIPT:
            return "release"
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
        gate = ConcurrencyGate("unit", 2)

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
        gate = ConcurrencyGate("unit", 2)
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
        gate = ConcurrencyGate("unit", 3)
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
        gate = ConcurrencyGate("unit", 1)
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
        gate = ConcurrencyGate("unit", 1)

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
        gate = ConcurrencyGate("unit", 1)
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
        gate = ConcurrencyGate("unit", 1)
        assert gate.try_acquire() is True
        fake.fail_on = None

        gate.release()

        # 降级占位没有 Redis 租约，释放时不该凭空 ZREM 一个不存在的 member
        assert all(script != concurrency_gate._RELEASE_SCRIPT for script, _ in fake.eval_calls)
        assert gate.held == 0
