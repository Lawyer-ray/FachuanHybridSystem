"""中央 Key Broker 的入口护栏 / 等待预算 / 非阻塞归还 / workers 接线单测。

对应 ``apps/core/llm/broker.py`` 的六类真实缺陷，一条用例守一条：

1. **入口并发护栏**（``FACHUAN_KEY_BROKER_MAX_INFLIGHT``）：配额满时快速 429
   ``broker_overloaded``，而不是让「一起排队」自己变成负载；
2. **单请求等待预算**（``FACHUAN_KEY_BROKER_REQUEST_WAIT_SECONDS``）：满载时按预算返回，
   而不是「每把 Key 各等 ``key_wait_seconds()``（默认 15s）× 最多 4 次」；
3. **任何路径都释放租约**：客户端在**响应开始前**断开、生成器一次都没被迭代时，
   未启动的异步生成器不会执行 ``finally``（PEP 525），租约也必须归零、上游连接也要关掉；
4. **换 Key 重试**：任一时刻只有 1 个租约在飞，两次尝试用的是**不同** Key，结束后归零；
5. **workers 解析**：``FACHUAN_KEY_BROKER_WORKERS`` 夹在 1..32，且 ``>1`` 时 uvicorn
   必须吃 import string（app 对象无法跨进程传递）；
6. **既有安全约束不回归**：鉴权 401、路径白名单 403、``/broker/status`` 不含明文 Key、
   keyless 平台透传。

全部走 ``httpx.ASGITransport`` 或直接 ASGI 调用：**不起 uvicorn、不监听任何端口**。
"""

from __future__ import annotations

import asyncio
import hmac
import json
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from apps.core.llm import broker, key_health, redis_lease
from apps.core.llm.backends.base import OpenAIProviderConfig
from apps.core.llm.key_pool import STRICT_LIMIT_ENV, WAIT_SECONDS_ENV, KeyPool, reset_shared_pools, shared_pool

# 复用同目录已有的 Redis Lua 语义替身，而不是再写第二份假实现（两份迟早会漂）。
# 必须走包路径：``tests/ci/unit/core/llm`` 没有 ``__init__.py``，在 ``--import-mode=importlib``
# 下裸模块名只能靠「另一个文件先被收集」才存在，收集顺序一变就 ImportError。
from tests.ci.unit.core.llm.test_redis_lease_and_broker import _FakeRedisEval

_PROVIDER_NAME = "law-gw"


@pytest.fixture(autouse=True)
def _hermetic_broker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉开发机上可能存在的调参，让每条断言都是「默认值 + 本用例显式设定」的结果。"""
    for name in (
        broker.BROKER_MAX_INFLIGHT_ENV,
        broker.BROKER_CLIENT_RPM_ENV,
        broker.BROKER_OVERLOAD_WAIT_ENV,
        broker.BROKER_REQUEST_WAIT_ENV,
        broker.BROKER_WORKERS_ENV,
        broker.BROKER_TOKEN_ENV,
        broker.BROKER_TOKENS_ENV,
        broker.BROKER_ALLOW_UNAUTH_ENV,
        broker.BROKER_ALLOW_PROVIDER_OVERRIDE_ENV,
        "FACHUAN_PI_GATEWAY_KEY",
        WAIT_SECONDS_ENV,
        STRICT_LIMIT_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    # 默认不碰真实 Redis：per-caller 计数走进程内路径（需要 Redis 的用例自行注入 fake）。
    monkeypatch.setattr(broker, "_caller_redis_client", lambda: None)


class _AsyncFakeRedis:
    """把同步的 :class:`_FakeRedisEval` 包成 ``redis.asyncio`` 形态。

    **为什么必须包**：Broker 的异步路径只看 :func:`redis_lease.get_async_redis_client`，
    只给同步侧打替身会让异步断言打到**本机真实 Redis**——测试以为在验
    「另一进程已占满槽位」，实际两边记在两套账上。L5 把 ``aacquire_slot`` 改成真异步后，
    本文件两条用例就是这样变成 30s 超时的（脚本等一个永不出现的槽位）。
    """

    def __init__(self, inner: _FakeRedisEval) -> None:
        self._inner = inner
        #: 票据 ZSET（只记形状，够断言「登记了 / 注销了」）。
        self.tickets: dict[str, dict[str, float]] = {}

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        return self._inner.eval(script, numkeys, *keys_and_args)

    async def zadd(self, key: str, mapping: dict[str, float], *, nx: bool = False) -> int:
        bucket = self.tickets.setdefault(key, {})
        for member, score in mapping.items():
            if nx and member in bucket:
                continue
            bucket[str(member)] = float(score)
        return 1

    async def expire(self, _key: str, _seconds: float) -> int:
        return 1

    async def zrem(self, key: str, member: str) -> int:
        return 1 if self.tickets.get(key, {}).pop(str(member), None) is not None else 0

    async def delete(self, key: str) -> int:
        return 1 if self.tickets.pop(key, None) is not None else 0

    async def brpop(self, keys: list[str], timeout: float = 0) -> Any:
        """永远不会被唤醒：让「等待预算」用例真的靠 ``remaining`` 退出，而不是靠唤醒。"""
        await asyncio.sleep(min(float(timeout), 0.01))
        return None


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedisEval:
    """复用 ``test_redis_lease_and_broker.py`` 的 Lua 语义替身，让租约走「分布式」分支。"""
    fake = _FakeRedisEval()
    async_fake = _AsyncFakeRedis(fake)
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


def _provider(keys: list[str], concurrency: int = 2) -> OpenAIProviderConfig:
    return OpenAIProviderConfig(
        name=_PROVIDER_NAME,
        base_url="http://gateway.local:4000/v1",
        api_keys=keys,
        default_model="kimi-2.6",
        extra_models=["kimi-2.6"],
        concurrency_per_key=concurrency,
        timeout=60,
        enabled=True,
    )


def _pool(keys: list[str], concurrency: int = 2) -> KeyPool:
    """取 Broker 内部用的**同一个**池实例（``shared_pool`` 按配置内容寻址）。"""
    return shared_pool(_PROVIDER_NAME, keys, concurrency)


def _upstream_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _asgi_client(app: Any, *, timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://broker.local", timeout=timeout)


def _scope(
    path: str,
    body: bytes,
    *,
    method: str = "POST",
    content_length: bytes | bool | None = True,
) -> dict[str, Any]:
    """手工构造 ASGI scope（直接调 app 时用，便于完全控制 ``receive``）。

    ``content_length`` 默认按 ``len(body)`` 写；传 ``None`` 表示要模拟 chunked
    （不带 content-length 头）；传 ``bytes`` 表示要伪造一个与实拉字节不符的 CL 头。
    """
    headers: list[tuple[bytes, bytes]] = [
        (b"host", b"broker.local"),
        (b"content-type", b"application/json"),
    ]
    if content_length is True:
        headers.append((b"content-length", str(len(body)).encode()))
    elif isinstance(content_length, bytes):
        headers.append((b"content-length", content_length))
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "server": ("broker.local", 80),
        "client": ("127.0.0.1", 40000),
    }


_SSE_BODY = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'


class _ClientGone(OSError):
    """模拟 uvicorn 在客户端已断开时抛的 ``ClientDisconnect``（它是 ``OSError`` 子类）。"""


# ─── 1. 入口并发护栏 ──────────────────────────────────────────────────────────


def test_inflight_guard_rejects_with_429_broker_overloaded(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配额 2 + 同时 4 个请求：恰好 2 个打到上游，其余立刻 429 ``broker_overloaded``。"""
    monkeypatch.setenv(broker.BROKER_MAX_INFLIGHT_ENV, "2")
    monkeypatch.setenv(broker.BROKER_OVERLOAD_WAIT_ENV, "0.01")
    # 槽位充足（3 Key × 4）：卡住并发的只能是入口护栏，不能是 Key 槽位
    provider = _provider(["sk-1", "sk-2", "sk-3"], concurrency=4)
    entered: list[str] = []

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        gate = asyncio.Event()

        async def _handler(request: httpx.Request) -> httpx.Response:
            entered.append(request.headers.get("authorization", ""))
            await gate.wait()
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_SSE_BODY)

        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            # 0.2s 后放行「已进护栏」的那两个，让 gather 能收尾
            asyncio.get_running_loop().call_later(0.2, gate.set)
            responses = await asyncio.gather(
                *(client.post("/v1/chat/completions", json={"model": "kimi-2.6"}) for _ in range(4))
            )
        await upstream.aclose()

        rejected = [r for r in responses if r.status_code == 429]
        assert rejected, "配额 2 面对 4 个并发请求：必须至少 1 个快速 429，而不是全部排队"
        assert all(r.json()["error"]["code"] == "broker_overloaded" for r in rejected)
        assert all(r.headers.get("retry-after") == "1" for r in rejected)
        assert sum(1 for r in responses if r.status_code == 200) == 2
        assert len(entered) == 2, f"护栏必须把同时打到上游的请求卡在 2 个，实际 {len(entered)}"

    asyncio.run(_run())
    assert _pool(["sk-1", "sk-2", "sk-3"], 4).active_counts == [0, 0, 0]


# ─── 2. 单请求等待预算 ────────────────────────────────────────────────────────


def test_request_wait_budget_caps_slot_wait(fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch) -> None:
    """池子满载时按 ``REQUEST_WAIT_SECONDS`` 返回 429，而不是每把 Key 各等 15s。"""
    monkeypatch.setenv(broker.BROKER_REQUEST_WAIT_ENV, "0.2")
    assert broker.broker_request_wait_seconds() == pytest.approx(0.2)
    provider = _provider(["sk-only"], concurrency=1)

    # 模拟另一进程已占满这把 Key 的唯一槽位
    other_pool = KeyPool(["sk-only"], concurrency_per_key=1, provider=_PROVIDER_NAME)
    held = other_pool.acquire_slot("kimi-2.6", timeout=0.0)
    assert held is not None

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(lambda _r: pytest.fail("满载时不应发往上游"))
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        started = time.monotonic()
        async with _asgi_client(app) as client:
            resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
        elapsed = time.monotonic() - started
        await upstream.aclose()

        assert resp.status_code == 429
        assert resp.json()["error"]["code"] == "rate_limit_error"
        # 预算 0.2s：老实现会等到 key_wait_seconds()（默认 15s）才放弃
        assert 0.15 <= elapsed < 2.0, f"等待预算没生效：耗时 {elapsed:.2f}s"

    try:
        asyncio.run(_run())
    finally:
        other_pool.release_slot(held, success=True, model="kimi-2.6")
    assert _pool(["sk-only"], 1).active_counts == [0]


# ─── 3. 提前断开也必须释放 ────────────────────────────────────────────────────


def test_disconnect_before_response_start_still_releases_lease(fake_redis: _FakeRedisEval) -> None:
    """客户端在响应开始前就消失 → 生成器一次都没被迭代，租约与上游连接依然必须收口。

    为什么非要“一次都没迭代”：未启动的异步生成器即使 ``aclose()`` 也不执行 ``finally``
    （PEP 525），而 ``stream_response`` 的第一行就是 ``send(http.response.start)``——
    客户端已断开时这一步就抛 ``ClientDisconnect``，``async for`` 永远进不去。
    旧实现的租约于是挂到 TTL（最长 600s），槽位白锁。
    """
    provider = _provider(["sk-1"], concurrency=1)
    upstream_responses: list[httpx.Response] = []

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        def _handler(_request: httpx.Request) -> httpx.Response:
            resp = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_SSE_BODY)
            upstream_responses.append(resp)
            return resp

        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        body = json.dumps({"model": "kimi-2.6"}).encode()
        sent: list[dict[str, Any]] = []
        receive_calls = 0

        async def _receive() -> dict[str, Any]:
            nonlocal receive_calls
            receive_calls += 1
            if receive_calls == 1:
                return {"type": "http.request", "body": body, "more_body": False}
            # 真实服务器上客户端“悄悄消失”就是这样：既没有更多请求体，也不上报 disconnect
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        async def _send(message: dict[str, Any]) -> None:
            sent.append(message)
            if message["type"] == "http.response.start":
                raise _ClientGone("client gone before the first byte")

        with pytest.raises(_ClientGone):
            await app(_scope("/v1/chat/completions", body), _receive, _send)
        await upstream.aclose()

        assert len(upstream_responses) == 1, "必须先真的占到租约并发上游，否则本用例什么都没证明"
        assert [m["type"] for m in sent] == ["http.response.start"], "生成器一次都不该被迭代"
        assert upstream_responses[0].is_closed, "客户端提前断开时上游连接也必须关掉"

    asyncio.run(_run())
    assert _pool(["sk-1"], 1).active_counts == [0], "生成器一次都没跑也必须把租约还回去"


def test_upstream_transport_error_releases_lease(fake_redis: _FakeRedisEval) -> None:
    """上游传输异常（``httpx.ReadError``）路径同样归还租约，并回 502。"""
    provider = _provider(["sk-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        def _handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ReadError("client went away mid-flight")

        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
        await upstream.aclose()

        assert resp.status_code == 502
        assert resp.json()["error"]["code"] == "bad_gateway"

    asyncio.run(_run())
    assert _pool(["sk-1"], 1).active_counts == [0]


# ─── 4. 换 Key 重试 ───────────────────────────────────────────────────────────


def test_key_failover_uses_distinct_keys_and_settles_to_zero(fake_redis: _FakeRedisEval) -> None:
    """上游 429 一次后第二次 200：换的是另一把 Key，且任一时刻只有 1 个租约在飞。"""
    provider = _provider(["sk-1", "sk-2"], concurrency=1)
    pool = _pool(["sk-1", "sk-2"], 1)
    seen_auth: list[str] = []
    inflight_at_upstream: list[int] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization", ""))
        inflight_at_upstream.append(sum(pool.active_counts))
        if len(seen_auth) == 1:
            return httpx.Response(
                429,
                headers={"retry-after": "60", "content-type": "application/json"},
                json={"error": {"message": "rate limited"}},
            )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_SSE_BODY)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            resp = await client.post(
                "/v1/chat/completions",
                json={"model": "kimi-2.6", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
            assert resp.status_code == 200
            assert b'"content":"ok"' in resp.content
        await upstream.aclose()

    asyncio.run(_run())
    assert len(seen_auth) == 2, f"应当恰好换一次 Key（429 → 200），实际 {len(seen_auth)} 次上游调用"
    assert len(set(seen_auth)) == 2, "两次尝试必须用不同的 Key"
    assert inflight_at_upstream == [1, 1], "第一个租约必须在换 Key 前归还：任一时刻只该有 1 个在飞"
    assert pool.active_counts == [0, 0]


# ─── 5. workers 解析与 uvicorn 接线 ──────────────────────────────────────────


@pytest.mark.parametrize(("raw", "expected"), [("1", 1), ("3", 3), ("999", 32), ("0", 1), ("-2", 1), ("abc", 1)])
def test_resolve_workers_clamps_between_1_and_32(raw: str, expected: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.BROKER_WORKERS_ENV, raw)
    assert broker._resolve_workers() == expected


def test_resolve_workers_defaults_to_single_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(broker.BROKER_WORKERS_ENV, raising=False)
    assert broker._resolve_workers() == 1


@pytest.mark.parametrize(("workers", "expect_import_string"), [("1", False), ("3", True)])
def test_main_hands_uvicorn_import_string_only_for_multiple_workers(
    workers: str,
    expect_import_string: bool,
    fake_redis: _FakeRedisEval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``workers > 1`` 时 uvicorn 只能吃 import string；单 worker 保持传 app 对象（不监听端口）。"""
    import uvicorn

    captured: dict[str, Any] = {}

    def _fake_run(app: Any, **kwargs: Any) -> None:
        captured["app"] = app
        captured.update(kwargs)

    monkeypatch.setattr(uvicorn, "run", _fake_run)
    monkeypatch.setenv(broker.BROKER_WORKERS_ENV, workers)
    monkeypatch.setenv(broker.BROKER_HOST_ENV, "127.0.0.1")
    # C-08：回环同样必须有令牌（或显式 allow-unauth）；这里走正常带令牌路径。
    monkeypatch.setenv(broker.BROKER_TOKEN_ENV, "test-broker-token")

    broker.main()

    if expect_import_string:
        assert captured["app"] == "apps.core.llm.broker:build_app"
        assert captured["workers"] == 3
    else:
        assert not isinstance(captured["app"], str), "单 worker 保持传 app 对象"
        assert "workers" not in captured


# ─── 6. 既有行为不回归 ────────────────────────────────────────────────────────


def test_existing_auth_path_and_status_guards_intact(fake_redis: _FakeRedisEval) -> None:
    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(lambda _r: pytest.fail("鉴权/白名单拒绝时不应发往上游"))
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="top-secret-token")
        async with _asgi_client(app) as client:
            # 缺令牌 / 错误令牌一律 401
            assert (await client.get("/broker/status")).status_code == 401
            assert (
                await client.post("/v1/chat/completions", headers={"Authorization": "Bearer wrong"}, json={})
            ).status_code == 401
            # 非白名单路径 403（防开放代理/SSRF）
            forbidden = await client.post(
                "/admin/internal",
                headers={"Authorization": "Bearer top-secret-token"},
                json={"model": "kimi-2.6"},
            )
            assert forbidden.status_code == 403
            assert forbidden.json()["error"]["code"] == "forbidden_path"
            # 合法令牌可读状态，且响应里绝不含明文 Key
            ok = await client.get("/broker/status", headers={"Authorization": "Bearer top-secret-token"})
            assert ok.status_code == 200
            assert "sk-secret-1" not in ok.text
            assert ok.json()["providers"][0]["total_capacity"] == 1
        await upstream.aclose()

    asyncio.run(_run())


def test_keyless_provider_passthrough_stays_lease_free(fake_redis: _FakeRedisEval) -> None:
    """无 Key 平台（本地免鉴权 vLLM）照旧直连透传，不占槽位也不带 authorization。"""
    provider = OpenAIProviderConfig(
        name=_PROVIDER_NAME,
        base_url="http://gateway.local:4000/v1",
        api_keys=[],
        default_model="local-vllm",
        extra_models=["local-vllm"],
        concurrency_per_key=0,
        timeout=60,
        enabled=True,
    )
    seen_auth: list[str | None] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization"))
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            resp = await client.post("/v1/models", json={"model": "local-vllm"})
            assert resp.status_code == 200
            assert resp.json() == {"data": []}
        await upstream.aclose()

    asyncio.run(_run())
    assert seen_auth == [None], "keyless 透传不能凭空塞 authorization 头"


# ─── 7. C-08：默认强制鉴权（回环也不开无鉴权口）────────────────────────────────


def test_missing_token_rejects_status_and_proxy_by_default(fake_redis: _FakeRedisEval) -> None:
    """没有令牌且未显式 opt-in：/broker/status 与 /v1/* 一律 401（C-08）。"""
    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(lambda _r: pytest.fail("无令牌不应发往上游"))
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="")
        async with _asgi_client(app) as client:
            status = await client.get("/broker/status")
            assert status.status_code == 401
            assert status.json()["error"]["code"] == "authentication_error"
            proxied = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
            assert proxied.status_code == 401
            assert proxied.json()["error"]["code"] == "authentication_error"
            # 带任意令牌仍是 401（预期的令牌为空，无法匹配）
            wrong = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": "Bearer anything"},
                json={"model": "kimi-2.6"},
            )
            assert wrong.status_code == 401
        await upstream.aclose()

    asyncio.run(_run())


def test_allow_unauth_opt_in_permits_requests_only_when_explicit(fake_redis: _FakeRedisEval) -> None:
    """显式 allow_unauth=True（或 env=1）才放行无令牌请求；env 未设时仍 401。"""
    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(
            lambda _r: httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})
        )
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            assert (await client.get("/broker/status")).status_code == 200
            assert (await client.post("/v1/models", json={"model": "kimi-2.6"})).status_code == 200
        await upstream.aclose()

    asyncio.run(_run())


def test_allow_unauth_env_opt_in_and_token_still_wins(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1`` 时无令牌放行；配了令牌则仍要求令牌。"""
    monkeypatch.setenv(broker.BROKER_ALLOW_UNAUTH_ENV, "1")
    assert broker.broker_allow_unauth() is True

    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(
            lambda _r: httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})
        )
        open_app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="")
        async with _asgi_client(open_app) as client:
            assert (await client.get("/broker/status")).status_code == 200
        token_app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="tok")
        async with _asgi_client(token_app) as client:
            assert (await client.get("/broker/status")).status_code == 401
            assert (await client.get("/broker/status", headers={"Authorization": "Bearer tok"})).status_code == 200
        await upstream.aclose()

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("YES", True),
        ("on", True),
        ("", False),
        ("0", False),
        ("false", False),
        ("random", False),
    ],
)
def test_broker_allow_unauth_env_parsing(raw: str, expected: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.BROKER_ALLOW_UNAUTH_ENV, raw)
    assert broker.broker_allow_unauth() is expected


def test_ensure_safe_binding_requires_token_even_on_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """回环监听同样必须配令牌；未配且未显式 opt-in → 拒绝启动（C-08）。"""
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    monkeypatch.delenv(broker.BROKER_ALLOW_UNAUTH_ENV, raising=False)
    for host in ("127.0.0.1", "localhost", "::1"):
        with pytest.raises(RuntimeError, match=broker.BROKER_TOKEN_ENV):
            broker._ensure_safe_binding(host)


def test_ensure_safe_binding_allows_explicit_loopback_opt_in_with_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """显式 ``FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1`` + 回环 → 放行且打 WARNING；非回环仍拒绝。"""
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    monkeypatch.setenv(broker.BROKER_ALLOW_UNAUTH_ENV, "1")
    with caplog.at_level("WARNING", logger=broker.logger.name):
        broker._ensure_safe_binding("127.0.0.1")
    assert any("无鉴权启动" in record.getMessage() for record in caplog.records)
    # 非回环地址即使 opt-in 也绝不放行无鉴权启动
    with pytest.raises(RuntimeError, match="非回环"):
        broker._ensure_safe_binding("0.0.0.0")


def test_ensure_safe_binding_passes_with_token_on_any_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.BROKER_TOKEN_ENV, "test-broker-token")
    monkeypatch.delenv(broker.BROKER_ALLOW_UNAUTH_ENV, raising=False)
    checked = 0
    for host in ("127.0.0.1", "0.0.0.0", "10.0.0.5"):
        broker._ensure_safe_binding(host)
        checked += 1
    assert checked == 3
    assert broker.broker_token() == "test-broker-token"


def test_main_refuses_startup_without_token_on_loopback(
    monkeypatch: pytest.MonkeyPatch, fake_redis: _FakeRedisEval
) -> None:
    """``main()`` 在回环 + 无 token + 无 opt-in 时必须抛错，不能静默起成无鉴权服务。"""
    monkeypatch.setenv(broker.BROKER_HOST_ENV, "127.0.0.1")
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv(broker.BROKER_TOKENS_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    monkeypatch.delenv(broker.BROKER_ALLOW_UNAUTH_ENV, raising=False)
    with pytest.raises(RuntimeError, match=broker.BROKER_TOKEN_ENV):
        broker.main()


# ─── 8. C-08 增强：每客户端独立凭据（FACHUAN_KEY_BROKER_TOKENS）────────────────


def test_independent_client_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.BROKER_CLIENT_RPM_ENV, "1")
    app = broker.KeyBrokerApp(auth_tokens=["client-a", "client-b"])
    # 仅替换 broker 模块的时钟，不影响 asyncio 事件循环。
    monkeypatch.setattr(broker, "time", SimpleNamespace(monotonic=lambda: 119.0))
    assert app._client_retry_after({"authorization": "Bearer client-a"}) == 0
    assert app._client_retry_after({"x-api-key": "client-a"}) == 1
    assert app._client_retry_after({"x-api-key": "client-b"}) == 0
    monkeypatch.setattr(broker, "time", SimpleNamespace(monotonic=lambda: 120.0))
    assert app._client_retry_after({"x-api-key": "client-a"}) == 0


def test_client_rpm_before_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.BROKER_CLIENT_RPM_ENV, "1")

    monkeypatch.setattr(broker, "time", SimpleNamespace(monotonic=lambda: 65.0))

    async def load() -> list[OpenAIProviderConfig]:
        return []

    async def run() -> None:
        app = broker.create_broker_app(provider_loader=load, auth_tokens=["client-a", "client-b"])
        async with _asgi_client(app) as client:

            async def request(token: str) -> httpx.Response:
                return await client.post("/v1/models", headers={"x-api-key": token}, json={})

            assert (await request("unknown")).status_code == 401
            assert (await request("client-a")).status_code == 503  # 到达空平台列表
            limited = await request("client-a")
            assert limited.status_code == 429
            assert 1 <= int(limited.headers["retry-after"]) <= 60
            assert (await request("client-b")).status_code == 503

    asyncio.run(run())


def test_broker_auth_tokens_parses_many_and_compat_single(monkeypatch: pytest.MonkeyPatch) -> None:
    """多令牌（``name:token`` 逗号分隔，也接受裸 token）与单 token 合并去重。"""
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, "pi:tok-pi, dsh:tok-dsh , , bare-token")
    monkeypatch.setenv(broker.BROKER_TOKEN_ENV, "tok-single")
    assert broker.broker_auth_tokens() == ("tok-pi", "tok-dsh", "bare-token", "tok-single")

    # 重复令牌只保留一份（同一凭据配了两个调用方名不重复计数）
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, "a:dup,b:dup")
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    assert broker.broker_auth_tokens() == ("dup",)

    # 两边都空 → 空元组（是否放行只看 ALLOW_UNAUTH，默认拒绝）
    monkeypatch.delenv(broker.BROKER_TOKENS_ENV, raising=False)
    assert broker.broker_auth_tokens() == ()


def test_broker_auth_tokens_accepts_legacy_gateway_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """未设 FACHUAN_KEY_BROKER_TOKEN 时兼容旧名 FACHUAN_PI_GATEWAY_KEY。"""
    monkeypatch.delenv(broker.BROKER_TOKENS_ENV, raising=False)
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.setenv("FACHUAN_PI_GATEWAY_KEY", "legacy-gateway")
    assert broker.broker_auth_tokens() == ("legacy-gateway",)


def test_broker_auth_identities_preserves_caller_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """``broker_auth_identities`` 保留调用方名（不再丢弃 ``_name``），裸令牌与单令牌各有稳定名。"""
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, "pi:tok-pi, dsh:tok-dsh, bare-token")
    monkeypatch.setenv(broker.BROKER_TOKEN_ENV, "tok-single")
    assert broker.broker_auth_identities() == {
        "pi": "tok-pi",
        "dsh": "tok-dsh",
        "unnamed": "bare-token",
        "default": "tok-single",
    }
    # 同名/重复令牌不静默丢弃：同名候补后缀，重复令牌只保留首次出现
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, "pi:tok-1,pi:tok-2,other:tok-1")
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    assert broker.broker_auth_identities() == {"pi": "tok-1", "pi-2": "tok-2"}
    assert broker.broker_auth_tokens() == ("tok-1", "tok-2")


def test_check_auth_returns_caller_name_and_none_when_unauthenticated() -> None:
    """``_check_auth`` 命中返回调用方名；错/缺令牌返回 ``None``；``allow_unauth`` 返回匿名标记。"""
    identities = {"pi": "tok-placeholder-pi", "dsh": "tok-placeholder-dsh"}
    assert broker._check_auth({"authorization": "Bearer tok-placeholder-pi"}, identities) == "pi"
    assert broker._check_auth({"x-api-key": "tok-placeholder-dsh"}, identities) == "dsh"
    assert broker._check_auth({"authorization": "Bearer wrong"}, identities) is None
    assert broker._check_auth({}, identities) is None
    assert broker._check_auth({}, identities, allow_unauth=True) is None
    assert broker._check_auth({}, {}, allow_unauth=True) == "anonymous"
    # 原语义：候选为空时只看 allow_unauth，不看请求头
    assert broker._check_auth({"authorization": "Bearer anything"}, {}, allow_unauth=True) == "anonymous"
    # 单个字符串 / 裸令牌集合仍兼容（名字按 default / unnamed 归一）
    assert broker._check_auth({"authorization": "Bearer tok-single"}, "tok-single") == "default"
    assert broker._check_auth({"authorization": "Bearer tok-a"}, ["tok-a", "tok-b"]) == "unnamed"


def test_check_auth_non_ascii_token_is_rejected_without_type_error() -> None:
    """非 ASCII 令牌（含 ASGI 头经 latin-1 解码的 obs-text）返回 ``None``，不抛 ``TypeError``。"""
    identities = {"pi": "tok-placeholder-pi", "dsh": "tok-placeholder-dsh"}
    for headers in (
        {"authorization": "Bearer \u00e9"},
        {"authorization": "Bearer \u00c3\u00a9"},
        {"authorization": "Bearer \u00ff\u0080"},
        {"x-api-key": "\u00ff\u0080"},
        {"x-api-key": "\u4e2d\u6587\u4ee4\u724c"},
        # 代理码位：surrogateescape 会抛 UnicodeEncodeError，surrogatepass 恒可编码
        {"authorization": "Bearer \ud800"},
    ):
        assert broker._check_auth(headers, identities) is None
    assert broker._check_auth({"authorization": "Bearer \u00e9"}, "tok-placeholder-pi") is None
    # 合法 ASCII 令牌不受影响
    assert broker._check_auth({"authorization": "Bearer tok-placeholder-pi"}, identities) == "pi"


def test_check_auth_non_ascii_token_still_compares_every_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 ASCII 令牌也走完全部候选的常数时间比较，不提前 return。"""
    calls: list[tuple[Any, Any]] = []
    real_compare_digest = hmac.compare_digest

    def _counting_compare_digest(a: Any, b: Any) -> bool:
        calls.append((a, b))
        return real_compare_digest(a, b)

    monkeypatch.setattr(broker, "hmac", SimpleNamespace(compare_digest=_counting_compare_digest))
    identities = {"pi": "tok-placeholder-pi", "dsh": "tok-placeholder-dsh", "ops": "tok-placeholder-ops"}

    assert broker._check_auth({"authorization": "Bearer \u00e9"}, identities) is None
    assert len(calls) == len(identities)
    assert all(isinstance(a, bytes) and isinstance(b, bytes) for a, b in calls)

    calls.clear()
    assert broker._check_auth({"authorization": "Bearer tok-placeholder-pi"}, identities) == "pi"
    assert len(calls) == len(identities)


def test_non_ascii_auth_headers_return_401_not_500(fake_redis: _FakeRedisEval) -> None:
    """ASGI 级：非 ASCII Authorization / x-api-key 返回 401（修复前为 500 / 未捕获 TypeError）。"""
    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(lambda _r: pytest.fail("非 ASCII 令牌不应发往上游"))
        app = broker.create_broker_app(
            provider_loader=_load,
            http_client=upstream,
            auth_identities={"pi": "tok-placeholder-pi", "dsh": "tok-placeholder-dsh"},
        )
        async with _asgi_client(app) as client:
            # 原始 ASGI header bytes：utf-8 的 é 与 obs-text 字节，Starlette 按 latin-1 解码成非 ASCII str
            status = await client.get("/broker/status", headers=[(b"authorization", b"Bearer \xc3\xa9")])
            assert status.status_code == 401
            assert status.json()["error"]["code"] == "authentication_error"

            proxied = await client.post(
                "/v1/models",
                headers=[(b"authorization", b"Bearer \xc3\xa9")],
                json={"model": "kimi-2.6"},
            )
            assert proxied.status_code == 401
            assert proxied.json()["error"]["code"] == "authentication_error"

            bad_key = await client.post(
                "/v1/models",
                headers=[(b"x-api-key", b"\xff\x80")],
                json={"model": "kimi-2.6"},
            )
            assert bad_key.status_code == 401
            assert bad_key.json()["error"]["code"] == "authentication_error"

            # 合法 ASCII 令牌与 /healthz 不受影响
            ok = await client.get("/broker/status", headers={"Authorization": "Bearer tok-placeholder-pi"})
            assert ok.status_code == 200
            assert (await client.get("/healthz")).status_code == 200
        await upstream.aclose()

    asyncio.run(_run())


def test_multi_token_app_accepts_any_expected_token_and_rejects_others(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
) -> None:
    """多令牌：任一合法 token 通过（Bearer 或 x-api-key），错 token / 空 token 401。"""
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, "pi:tok-pi,dsh:tok-dsh")
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv(broker.BROKER_ALLOW_UNAUTH_ENV, raising=False)
    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(
            lambda _r: httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})
        )
        # 不传 auth_token：走 env（broker_auth_tokens）的真实接线
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream)
        async with _asgi_client(app) as client:
            assert (await client.get("/broker/status", headers={"Authorization": "Bearer tok-pi"})).status_code == 200
            assert (await client.get("/broker/status", headers={"Authorization": "Bearer tok-dsh"})).status_code == 200
            assert (
                await client.post("/v1/models", headers={"x-api-key": "tok-dsh"}, json={"model": "kimi-2.6"})
            ).status_code == 200
            # 错 token / 无 token 一律 401（fail-closed）
            assert (await client.get("/broker/status", headers={"Authorization": "Bearer wrong"})).status_code == 401
            assert (await client.get("/broker/status")).status_code == 401
            assert (
                await client.post("/v1/models", headers={"Authorization": "Bearer wrong"}, json={"model": "kimi-2.6"})
            ).status_code == 401
        await upstream.aclose()

    asyncio.run(_run())


def test_multi_token_startup_guard_passes_without_single_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """只配多令牌（不配单令牌）：启动守卫应放行（含非回环地址）。"""
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    monkeypatch.delenv(broker.BROKER_ALLOW_UNAUTH_ENV, raising=False)
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, "pi:tok-pi,dsh:tok-dsh")
    checked = 0
    for host in ("127.0.0.1", "0.0.0.0", "10.0.0.5"):
        broker._ensure_safe_binding(host)
        checked += 1
    assert checked == 3
    assert broker.broker_auth_tokens() == ("tok-pi", "tok-dsh")


def test_multi_token_rejected_when_only_blank_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    """多令牌配置全是空项/空令牌 → 等同于未配令牌，回环仍拒绝启动（fail-closed）。"""
    monkeypatch.delenv(broker.BROKER_TOKEN_ENV, raising=False)
    monkeypatch.delenv("FACHUAN_PI_GATEWAY_KEY", raising=False)
    monkeypatch.delenv(broker.BROKER_ALLOW_UNAUTH_ENV, raising=False)
    monkeypatch.setenv(broker.BROKER_TOKENS_ENV, " , pi: , : ,")
    assert broker.broker_auth_tokens() == ()
    with pytest.raises(RuntimeError, match=broker.BROKER_TOKEN_ENV):
        broker._ensure_safe_binding("127.0.0.1")


# ─── 9. V2-new-7 / V2-new-8：未声明模型 fail-closed + 公网明文拒绝 ──────────────


def test_unknown_model_rejected_with_model_not_declared(fake_redis: _FakeRedisEval) -> None:
    """显式模型未被任何启用平台声明：503 model_not_declared，绝不回落最高优先级平台。"""
    provider = _provider(["sk-secret-1"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        seen: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            return httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})

        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            resp = await client.post("/v1/chat/completions", json={"model": "unknown-model"})
            assert resp.status_code == 503
            assert resp.json()["error"]["code"] == "model_not_declared"
            assert seen == [], "未声明模型不应发往任何上游"
            # 未指定模型（空 model）仍允许按默认平台选择
            ok = await client.post("/v1/models", json={})
            assert ok.status_code == 200
            assert seen == ["/v1/models"]
        await upstream.aclose()

    asyncio.run(_run())


def test_public_http_upstream_rejected_by_broker(fake_redis: _FakeRedisEval) -> None:
    """公网明文 HTTP base_url 不转发（provider_misconfigured）。"""
    provider = OpenAIProviderConfig(
        name=_PROVIDER_NAME,
        base_url="http://198.51.100.20:8000/v1",
        api_keys=["dummy-key"],
        default_model="kimi-2.6",
        extra_models=["kimi-2.6"],
        concurrency_per_key=1,
        timeout=60,
        enabled=True,
    )

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(lambda _r: pytest.fail("公网明文 HTTP 不应转发上游"))
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            resp = await client.post("/v1/chat/completions", json={"model": "kimi-2.6"})
            assert resp.status_code == 503
            assert resp.json()["error"]["code"] == "provider_misconfigured"
        await upstream.aclose()

    asyncio.run(_run())


# ─── 10. 调用方身份审计 + provider 覆盖开关 ───────────────────────────────────


def test_broker_request_audit_records_caller_provider_status_without_secrets(
    fake_redis: _FakeRedisEval, caplog: pytest.LogCaptureFixture
) -> None:
    """逐请求 ``broker_request`` 审计含 caller/provider/model/status/duration_ms，且不含令牌/请求体。"""
    provider = _provider(["dummy-upstream-audit-key"], concurrency=1)
    caller_token = "tok-audit-placeholder"
    body_sentinel = "BODY-SENTINEL-DO-NOT-LOG"

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(
            lambda _r: httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"data": [], "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}},
            )
        )
        app = broker.create_broker_app(
            provider_loader=_load,
            http_client=upstream,
            auth_identities={"pi-agent": caller_token},
        )
        async with _asgi_client(app) as client:
            with caplog.at_level("INFO", logger=broker.logger.name):
                ok = await client.post(
                    "/v1/chat/completions",
                    headers={"Authorization": f"Bearer {caller_token}"},
                    json={"model": "kimi-2.6", "messages": [{"role": "user", "content": body_sentinel}]},
                )
                assert ok.status_code == 200
                denied = await client.post(
                    "/v1/chat/completions",
                    headers={"Authorization": "Bearer wrong-token"},
                    json={"model": "kimi-2.6", "messages": [{"role": "user", "content": body_sentinel}]},
                )
                assert denied.status_code == 401
        await upstream.aclose()

    asyncio.run(_run())

    audits = [r for r in caplog.records if r.getMessage() == "broker_request"]
    ok_rows = [r for r in audits if getattr(r, "status", None) == 200]
    assert ok_rows, "成功请求必须落一条 broker_request 审计"
    row = ok_rows[-1]
    assert getattr(row, "caller", "") == "pi-agent"
    assert getattr(row, "provider", "") == _PROVIDER_NAME
    assert getattr(row, "model", "") == "kimi-2.6"
    assert isinstance(getattr(row, "duration_ms", None), (int, float))
    assert getattr(row, "tokens", None) == 5
    denied_rows = [r for r in audits if getattr(r, "status", None) == 401]
    assert denied_rows, "401 错误路径也要落审计"
    assert getattr(denied_rows[-1], "caller", "") == "unauthenticated"
    for record in audits:
        dumped = f"{record.getMessage()} {vars(record)!r}"
        assert caller_token not in dumped
        assert "dummy-upstream-audit-key" not in dumped
        assert body_sentinel not in dumped


def test_provider_override_env_switch(fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch) -> None:
    """``x-fachuan-provider`` 默认保持允许（不破坏多平台）；显式关闭后回 403 并落审计。"""
    provider = _provider(["dummy-upstream-key"], concurrency=1)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(
            lambda _r: httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})
        )
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            allowed = await client.post(
                "/v1/models",
                headers={"x-fachuan-provider": _PROVIDER_NAME},
                json={"model": "kimi-2.6"},
            )
            assert allowed.status_code == 200
            monkeypatch.setenv(broker.BROKER_ALLOW_PROVIDER_OVERRIDE_ENV, "0")
            blocked = await client.post(
                "/v1/models",
                headers={"x-fachuan-provider": _PROVIDER_NAME},
                json={"model": "kimi-2.6"},
            )
            assert blocked.status_code == 403
            assert blocked.json()["error"]["code"] == "provider_override_forbidden"
        await upstream.aclose()

    asyncio.run(_run())


def test_broker_request_audit_survives_sensitive_data_filter() -> None:
    """``SensitiveDataFilter`` 不得把审计字段误打码（caller/provider/model/status/duration_ms/tokens 保留）。"""
    import logging

    from apps.core.infrastructure.logging import SensitiveDataFilter

    record = logging.LogRecord(
        name=broker.logger.name,
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="broker_request",
        args=(),
        exc_info=None,
    )
    record.caller = "pi-agent"
    record.provider = "law-gw"
    record.model = "kimi-2.6"
    record.status = 200
    record.duration_ms = 12.5
    record.tokens = 42
    record.method = "POST"
    record.path = "/v1/chat/completions"
    record.provider_override = True
    SensitiveDataFilter().filter(record)
    assert record.caller == "pi-agent"
    assert record.provider == "law-gw"
    assert record.model == "kimi-2.6"
    assert record.status == 200
    assert record.duration_ms == 12.5
    assert record.tokens == 42
    assert record.path == "/v1/chat/completions"
    assert record.provider_override is True


# ─── 9. per-caller RPM 跨 worker 共享（Redis 优先，回退进程内）──────────────────


class _FakeCallerRedis:
    """只实现 per-caller 计数所需原语的 Redis 替身（``incr``/``incrby``/``expire``/``get``）。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.counters: dict[str, int] = {}
        self.expires: dict[str, int] = {}
        self.fail = fail

    def incr(self, key: str) -> int:
        if self.fail:
            raise ConnectionError("redis unavailable")
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def incrby(self, key: str, amount: int) -> int:
        if self.fail:
            raise ConnectionError("redis unavailable")
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]

    def expire(self, key: str, seconds: int) -> bool:
        if self.fail:
            raise ConnectionError("redis unavailable")
        self.expires[key] = int(seconds)
        return True

    def get(self, key: str) -> Any:
        if self.fail:
            raise ConnectionError("redis unavailable")
        return self.counters.get(key)


def test_caller_rpm_shared_across_app_instances_via_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两个 KeyBrokerApp 实例用同一 fake Redis：共享同一窗口计数，超限返回 retry-after。"""
    monkeypatch.setenv(broker.BROKER_CLIENT_RPM_ENV, "2")
    monkeypatch.setattr(broker, "time", SimpleNamespace(monotonic=lambda: 125.0))
    fake = _FakeCallerRedis()
    monkeypatch.setattr(broker, "_caller_redis_client", lambda: fake)

    app_a = broker.KeyBrokerApp(auth_tokens={"pi": "tok-a"})
    app_b = broker.KeyBrokerApp(auth_tokens={"pi": "tok-a"})
    # 两个实例交替请求，同一 caller 的计数累计在同一个 Redis 键上
    assert app_a._client_retry_after({"authorization": "Bearer tok-a"}, caller="pi") == 0
    assert app_b._client_retry_after({"authorization": "Bearer tok-a"}, caller="pi") == 0
    retry = app_a._client_retry_after({"authorization": "Bearer tok-a"}, caller="pi")
    assert retry == 55  # 60 - (125 % 60)
    # 另一个 caller 独立计数
    assert app_b._client_retry_after({"authorization": "Bearer tok-b"}, caller="dsh") == 0
    assert fake.counters["broker:caller:rpm:pi:2"] == 3
    assert fake.expires["broker:caller:rpm:pi:2"] == 120


def test_caller_rpm_redis_error_falls_back_to_inprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis 抛异常时回退进程内计数，仍能限流（不会因 Redis 故障失守）。"""
    monkeypatch.setenv(broker.BROKER_CLIENT_RPM_ENV, "1")
    monkeypatch.setattr(broker, "time", SimpleNamespace(monotonic=lambda: 61.0))
    monkeypatch.setattr(broker, "_caller_redis_client", lambda: _FakeCallerRedis(fail=True))

    app = broker.KeyBrokerApp(auth_tokens=["client-a"])
    assert app._client_retry_after({"x-api-key": "client-a"}) == 0
    assert app._client_retry_after({"x-api-key": "client-a"}) == 59
    assert app._client_counts["client-a"] == 1


def test_caller_rpm_zero_disables_counting_even_with_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """FACHUAN_KEY_BROKER_CLIENT_RPM=0：完全不计数不拦，也不碰 Redis。"""
    monkeypatch.setenv(broker.BROKER_CLIENT_RPM_ENV, "0")
    fake = _FakeCallerRedis()
    monkeypatch.setattr(broker, "_caller_redis_client", lambda: fake)

    app = broker.KeyBrokerApp(auth_tokens=["client-a"])
    for _ in range(5):
        assert app._client_retry_after({"x-api-key": "client-a"}) == 0
    assert fake.counters == {}
    assert app._client_counts == {}


def test_caller_tokens_and_status_callers_via_redis(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
) -> None:
    """拿到 usage 后累加 per-caller tokens（Redis 键）且 /broker/status 暴露 callers 快照。"""
    provider = _provider(["sk-caller-tokens"], concurrency=1)
    fake = _FakeCallerRedis()
    monkeypatch.setattr(broker, "_caller_redis_client", lambda: fake)

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}},
        )

    async def _run() -> None:
        upstream = _upstream_client(_handler)
        app = broker.create_broker_app(
            provider_loader=_load,
            http_client=upstream,
            auth_tokens={"pi": "tok-pi"},
        )
        async with _asgi_client(app) as client:
            resp = await client.post(
                "/v1/chat/completions", headers={"Authorization": "Bearer tok-pi"}, json={"model": "kimi-2.6"}
            )
            assert resp.status_code == 200
            status = await client.get("/broker/status", headers={"Authorization": "Bearer tok-pi"})
            assert status.status_code == 200
            callers = status.json()["callers"]
            assert callers["pi"]["rpm"] == 0  # client_rpm 默认 0，不计数
            assert callers["pi"]["tokens"] == 15
        await upstream.aclose()

    asyncio.run(_run())
    window = int(time.monotonic()) // 60
    assert fake.counters[f"broker:caller:tokens:pi:{window}"] == 15
    assert fake.expires[f"broker:caller:tokens:pi:{window}"] == 120


# ─── 11. 请求体上限前置：stream 增量读，超限即停（087-be-core-2）──────────────────


def _run_proxy_asgi(
    app: Any,
    *,
    scope: dict[str, Any],
    chunks: list[bytes],
) -> tuple[list[dict[str, Any]], int]:
    """直接调 ASGI app：手工喂多个 ``http.request`` 分片，返回（发出的 ASGI 消息, receive 次数）。"""
    sent: list[dict[str, Any]] = []
    receive_calls = 0
    response_complete = asyncio.Event()

    async def _receive() -> dict[str, Any]:
        nonlocal receive_calls
        idx = receive_calls
        receive_calls += 1
        if idx < len(chunks):
            return {"type": "http.request", "body": chunks[idx], "more_body": idx + 1 < len(chunks)}
        if idx == len(chunks) and chunks:
            return {"type": "http.request", "body": b"", "more_body": False}
        # 与真实服务器 / httpx.ASGITransport 一致：请求体交完后，流式响应的
        # listen_for_disconnect 会再调 receive；等响应完成才返 http.disconnect。
        await response_complete.wait()
        return {"type": "http.disconnect"}

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body", False):
            response_complete.set()

    asyncio.run(app(scope, _receive, _send))
    return sent, receive_calls


def _response_of(sent: list[dict[str, Any]]) -> tuple[int, dict[str, str], bytes]:
    status = int(sent[0]["status"])
    headers = {k.decode().lower(): v.decode() for k, v in sent[0]["headers"]}
    body = b"".join(m.get("body", b"") for m in sent[1:] if m["type"] == "http.response.body")
    return status, headers, body


def test_chunked_body_over_limit_rejected_early_with_413(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """无 Content-Length（chunked）大包：增量读累计到超限就 413，不再消费剩余分片。

    修复前 ``await request.body()`` 会先把所有分片读进内存，再比较长度 → 即使最终也是 413，
    ``receive`` 已被全部读完，超限时早已吃下整包。这里用 ``receive_calls < 分片总数`` 锁住
    「超限即停」这一修复点（修复前该断言必失败）。
    """
    monkeypatch.setattr(broker, "_MAX_BODY_BYTES", 1024)

    async def _load() -> list[OpenAIProviderConfig]:
        pytest.fail("413 路径不应加载 provider")

    app = broker.create_broker_app(
        provider_loader=_load,
        http_client=_upstream_client(lambda _r: pytest.fail("413 路径不应发往上游")),
        auth_token="",
        allow_unauth=True,
    )
    chunk = b"x" * 400  # 每片 400B；3 片（1200B）就超过 1024 上限
    chunks = [chunk] * 10
    scope = _scope("/v1/chat/completions", b"", content_length=None)  # chunked：无 CL 头

    with caplog.at_level("INFO", logger=broker.logger.name):
        sent, receive_calls = _run_proxy_asgi(app, scope=scope, chunks=chunks)

    status, headers, body = _response_of(sent)
    assert status == 413
    assert json.loads(body)["error"]["code"] == "payload_too_large"
    assert receive_calls == 3, f"超限后不应继续消费分片（共 10 片，实际 receive {receive_calls} 次）"
    assert headers.get("connection") == "close", "没读完请求体就拒，必须带 connection: close"
    audits = [r for r in caplog.records if r.getMessage() == "broker_request"]
    assert audits and getattr(audits[-1], "status", None) == 413, "413 也必须落 broker_request 审计"


def test_lying_content_length_still_caught_by_incremental_read(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
) -> None:
    """伪小 Content-Length（谎报 10 字节）绕过头部预检：增量读仍能超限即停、413。"""
    monkeypatch.setattr(broker, "_MAX_BODY_BYTES", 1024)

    async def _load() -> list[OpenAIProviderConfig]:
        pytest.fail("413 路径不应加载 provider")

    app = broker.create_broker_app(
        provider_loader=_load,
        http_client=_upstream_client(lambda _r: pytest.fail("413 路径不应发往上游")),
        auth_token="",
        allow_unauth=True,
    )
    chunks = [b"y" * 400] * 10
    scope = _scope("/v1/chat/completions", b"", content_length=b"10")

    sent, receive_calls = _run_proxy_asgi(app, scope=scope, chunks=chunks)

    status, _, body = _response_of(sent)
    assert status == 413
    assert json.loads(body)["error"]["code"] == "payload_too_large"
    assert receive_calls == 3, "伪小 CL 也必须走增量读并在超限处停下，不能读完整包再判"


def test_honest_content_length_over_limit_rejected_without_reading_body(
    fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch
) -> None:
    """诚实 Content-Length 超限：保留头部预检，不读 body 即 413。"""
    monkeypatch.setattr(broker, "_MAX_BODY_BYTES", 1024)

    async def _load() -> list[OpenAIProviderConfig]:
        pytest.fail("413 路径不应加载 provider")

    app = broker.create_broker_app(
        provider_loader=_load,
        http_client=_upstream_client(lambda _r: pytest.fail("413 路径不应发往上游")),
        auth_token="",
        allow_unauth=True,
    )
    # CL 诚实声明 1025（> 1024）；stream 不提供任何分片，若去读就会被卡住/读到空
    scope = _scope("/v1/chat/completions", b"", content_length=b"1025")

    sent, receive_calls = _run_proxy_asgi(app, scope=scope, chunks=[])

    status, headers, body = _response_of(sent)
    assert status == 413
    assert json.loads(body)["error"]["code"] == "payload_too_large"
    assert headers.get("connection") == "close"
    assert receive_calls == 0, "头部预检命中时不应读取任何 body 分片"


def test_chunked_body_at_limit_forwards_intact(fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch) -> None:
    """边界不回归：chunked 多分片、总量恰好 = 上限时正常转发，body 原样送到上游。"""
    monkeypatch.setattr(broker, "_MAX_BODY_BYTES", 1024)
    provider = _provider(["sk-body-limit-2"], concurrency=1)
    payload = json.dumps({"model": "kimi-2.6", "messages": [{"role": "user", "content": "hi"}]}).encode()
    assert len(payload) <= 1024
    seen_bodies: list[bytes] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(request.content)
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    app = broker.create_broker_app(
        provider_loader=_load,
        http_client=_upstream_client(_handler),
        auth_token="",
        allow_unauth=True,
    )
    # 5 个分片（含空分片）拼起来就是完整 payload，无 content-length 头
    chunks = [payload[:10], b"", payload[10:50], payload[50:90], payload[90:]]
    scope = _scope("/v1/chat/completions", b"", content_length=None)

    sent, _ = _run_proxy_asgi(app, scope=scope, chunks=chunks)

    status, _, _ = _response_of(sent)
    assert status == 200
    assert len(seen_bodies) == 1
    assert seen_bodies[0] == payload, "增量读汇总后的 body 必须与原请求逐字节一致"


def test_body_at_exact_limit_boundary(fake_redis: _FakeRedisEval, monkeypatch: pytest.MonkeyPatch) -> None:
    """边界：恰好等于上限（诚实 CL）放行转发，上限 +1 回 413；两种都走完整代理链路。"""
    monkeypatch.setattr(broker, "_MAX_BODY_BYTES", 256)
    provider = _provider(["sk-body-limit-3"], concurrency=1)

    def _body_of_size(size: int) -> bytes:
        prefix = b'{"model":"kimi-2.6","pad":"'
        suffix = b'"}'
        pad_len = size - len(prefix) - len(suffix)
        return prefix + b"a" * pad_len + suffix

    assert len(_body_of_size(256)) == 256

    async def _load() -> list[OpenAIProviderConfig]:
        return [provider]

    async def _run() -> None:
        upstream = _upstream_client(
            lambda _r: httpx.Response(200, headers={"content-type": "application/json"}, json={"data": []})
        )
        app = broker.create_broker_app(provider_loader=_load, http_client=upstream, auth_token="", allow_unauth=True)
        async with _asgi_client(app) as client:
            ok = await client.post(
                "/v1/chat/completions",
                headers={"content-type": "application/json"},
                content=_body_of_size(256),
            )
            assert ok.status_code == 200, f"恰好 256 字节应放行，实际 {ok.status_code}: {ok.text}"
            too_big = await client.post(
                "/v1/chat/completions",
                headers={"content-type": "application/json"},
                content=_body_of_size(257),
            )
            assert too_big.status_code == 413
            assert too_big.json()["error"]["code"] == "payload_too_large"
        await upstream.aclose()

    asyncio.run(_run())
    assert _pool(["sk-body-limit-3"], 1).active_counts == [0]
