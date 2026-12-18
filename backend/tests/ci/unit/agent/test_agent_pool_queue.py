"""进程池排队可见性与排队超时（P1-1）。

背景：池容量是「限流器」不是缓存池。容量 4 时第 5 个用户开始排队，
旧实现用裸 `asyncio.Semaphore` 无限等——用户盯着转圈、HTTP 连接挂着、
最后两头超时且查不到原因。这里补三件事：排队位置可见、排队超时、
结束时排队计数归零。
"""

from __future__ import annotations

import asyncio
import logging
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


class _FakeGateRedis:
    """内存版 redis 客户端：只实现闸门用到的 ``eval``（脚本按原文识别）。

    记录每次 ``eval`` 的 (脚本, 参数)，用来断言 key 与 TTL 300 是跟着同一条
    脚本一起发出去的（而不是原实现的 INCR + EXPIRE 两次往返）。
    """

    def __init__(self) -> None:
        self.values: dict[str, int] = {}
        self.ttl: dict[str, int] = {}
        self.eval_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fail_on: str | None = None  # "acquire" / "release"
        self.error: BaseException = RuntimeError("redis 不可用")

    def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> int:
        assert numkeys == 1, f"闸门脚本只带一个 key，实际 numkeys={numkeys}"
        if self.fail_on is not None and self._kind(script) == self.fail_on:
            raise self.error
        self.eval_calls.append((script, keys_and_args))
        key = keys_and_args[0]
        if script == pool_module._GATE_ACQUIRE_SCRIPT:
            current = self.values.get(key, 0) + 1
            self.values[key] = current
            self.ttl[key] = int(keys_and_args[1])
            return current
        # 只减不落负：与 pool._GATE_RELEASE_SCRIPT 同语义
        current = self.values.get(key, 0)
        if current > 0:
            current -= 1
            self.values[key] = current
        return current

    def _kind(self, script: str) -> str:
        if script == pool_module._GATE_ACQUIRE_SCRIPT:
            return "acquire"
        if script == pool_module._GATE_RELEASE_SCRIPT:
            return "release"
        raise AssertionError(f"未知闸门脚本：{script!r}")


def _install_fake_gate_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeGateRedis:
    """让闸门拿到进程内 fake（``_redis_sync_client`` 每次调用才 import，替 event_bus 那层）。"""
    from apps.agent.services import event_bus

    fake = _FakeGateRedis()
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


class TestRedisGate:
    """全机并发闸门：INCR+EXPIRE 单条 Lua 原子占位，释放只减不落负。"""

    KEY = "agent:pool:test_gate"

    def test_acquire_sends_key_and_ttl_in_single_eval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = pool_module._RedisGate(self.KEY, 4)

        assert gate.try_acquire() is True

        assert len(fake.eval_calls) == 1
        script, args = fake.eval_calls[0]
        assert script == pool_module._GATE_ACQUIRE_SCRIPT
        assert args == (self.KEY, 300)
        assert fake.values[self.KEY] == 1
        assert fake.ttl[self.KEY] == 300

    def test_full_capacity_returns_false_and_returns_extra_slot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        fake.values[self.KEY] = 2  # 两个执行位都被别的 worker 占着
        gate = pool_module._RedisGate(self.KEY, 2)

        assert gate.try_acquire() is False  # 满员是正常排队信号，不是抛异常
        assert fake.values[self.KEY] == 2  # 自己多占的那一格已归还

        gate.release()  # 没占到槽位，释放不得再减
        assert fake.values[self.KEY] == 2

    def test_eval_error_raises_unavailable_without_leak(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        fake.fail_on = "acquire"
        gate = pool_module._RedisGate(self.KEY, 4)

        with pytest.raises(pool_module._RedisGateUnavailable):
            gate.try_acquire()

        assert fake.values.get(self.KEY, 0) == 0
        gate.release()
        assert fake.eval_calls == [], "脚本报错后不得盲补 DECR/释放（不知道 INCR 有没有落地）"

    def test_release_never_goes_negative(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = pool_module._RedisGate(self.KEY, 1)
        assert gate.try_acquire() is True
        fake.values.pop(self.KEY)  # 模拟计数已被 TTL 归零（进程崩溃后迟到的 release）

        gate.release()

        assert fake.values.get(self.KEY, 0) == 0
        assert fake.eval_calls[-1][0] == pool_module._GATE_RELEASE_SCRIPT

    def test_release_failure_is_best_effort(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = pool_module._RedisGate(self.KEY, 1)
        assert gate.try_acquire() is True
        fake.fail_on = "release"

        with caplog.at_level(logging.WARNING):
            gate.release()  # Redis 抖动不应中断调用方

        assert any("释放并发槽位失败" in r.message for r in caplog.records)

    def test_acquire_release_loop_keeps_counter_accurate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_gate_redis(monkeypatch)
        gate = pool_module._RedisGate(self.KEY, 2)

        for _ in range(5):
            assert gate.try_acquire() is True
            assert fake.values[self.KEY] == 1
            gate.release()
            assert fake.values[self.KEY] == 0

    def test_pool_degrades_when_gate_eval_fails(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """闸门脚本报错 → 降级进程内信号量；不得误报「容量已满」也不得泄漏计数。"""
        fake = _install_fake_gate_redis(monkeypatch)
        fake.fail_on = "acquire"

        async def run() -> bool:
            p = PiProcessPool(PoolConfig(size=1, queue_timeout=1))
            async with p.acquire():
                return True

        with caplog.at_level(logging.WARNING):
            assert asyncio.run(run()) is True
        assert fake.values.get(pool_module._GLOBAL_SEM_KEY, 0) == 0
        assert any("Redis 执行位闸门不可用" in r.message for r in caplog.records)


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
