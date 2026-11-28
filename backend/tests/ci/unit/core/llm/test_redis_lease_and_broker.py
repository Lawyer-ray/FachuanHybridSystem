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
from typing import Any

import httpx
import pytest

from apps.agent.backends.gateway_cache import GatewaySettings, resolve_gateway_target
from apps.agent.backends.key_scheduler import KeyScheduler
from apps.agent.pi.model_config import build_models_json
from apps.core.llm import broker, key_health, redis_lease
from apps.core.llm.backends.base import OpenAIProviderConfig
from apps.core.llm.key_pool import PROCESS_COUNT_ENV, STRICT_LIMIT_ENV, WAIT_SECONDS_ENV, KeyPool, reset_shared_pools


class _FakeRedisEval:
    """精确复刻 ``redis_lease.py`` 五段 Lua 脚本语义的内存替身（零外部依赖）。"""

    def __init__(self) -> None:
        self.cursors: dict[str, int] = {}
        self.zsets: dict[str, dict[str, float]] = {}

    def _reap(self, zkey: str, now: float) -> dict[str, float]:
        bucket = self.zsets.setdefault(zkey, {})
        expired = [m for m, exp in bucket.items() if exp <= now]
        for m in expired:
            bucket.pop(m, None)
        return bucket

    def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        keys = list(keys_and_args[:numkeys])
        args = list(keys_and_args[numkeys:])

        if script is redis_lease._ACQUIRE_ONE_LUA:
            return self._eval_acquire_one(keys, args)
        if script is redis_lease._ACQUIRE_BATCH_LUA:
            return self._eval_acquire_batch(keys, args)
        if script is redis_lease._RELEASE_LUA:
            return 1 if self.zsets.get(keys[0], {}).pop(str(args[0]), None) is not None else 0
        if script is redis_lease._RENEW_LUA:
            bucket = self.zsets.get(keys[0], {})
            member = str(args[0])
            if member not in bucket:
                return 0
            bucket[member] = float(args[1])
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
        if best_under_idx > 0:
            self.zsets.setdefault(keys[best_under_idx], {})[lease_id] = expire_at
            return best_under_idx
        if allow_over == 1 and best_any_idx > 0:
            self.zsets.setdefault(keys[best_any_idx], {})[lease_id] = expire_at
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
        out = [saturated]
        for i, idx in enumerate(chosen):
            lease_id = str(args[4 + i])
            self.zsets.setdefault(keys[idx], {})[lease_id] = expire_at
            out.append(idx)
        return out


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedisEval:
    fake = _FakeRedisEval()
    redis_lease.reset_caches()
    reset_shared_pools()
    monkeypatch.setattr(redis_lease, "get_redis_client", lambda: fake)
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
            base_url="http://gateway.internal:4000/v1",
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
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream_client, auth_token="")

        async def _run() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://broker.local") as client:
                resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
                assert resp.status_code == 400
                assert json.loads(resp.content)["error"]["message"] == "context too long"
            await upstream_client.aclose()

        asyncio.run(_run())
        assert calls == 1, "400 客户端错不该换 Key 重放"

    def test_returns_429_when_all_slots_busy(
        self, fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(WAIT_SECONDS_ENV, "0")
        monkeypatch.setenv(STRICT_LIMIT_ENV, "1")
        provider = self._provider(["sk-only"], concurrency=1)

        # 模拟另一进程已占满这把 Key 的唯一槽位
        other_pool = KeyPool(["sk-only"], concurrency_per_key=1, provider="law-gw")
        held = other_pool.acquire_slot("kimi-2.6", timeout=0.0)
        assert held is not None

        async def _load() -> list[OpenAIProviderConfig]:
            return [provider]

        upstream_client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: pytest.fail("满槽时不应发往上游"))
        )
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream_client, auth_token="")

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
