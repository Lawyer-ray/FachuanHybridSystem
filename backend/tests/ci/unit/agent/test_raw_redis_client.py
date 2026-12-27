"""``event_bus.raw_redis_client()`` 的 Django 6.1 ``RedisCache`` 兼容回归（N-R3-09）。

## 背景

真机深测 R3 N-R3-09：dev 已配置 Redis（``RedisCache`` + ``redis://127.0.0.1:6379/0``），
但 ``raw_redis_client()`` 只认旧链 ``cache._cache._cache``；Django 6.1 的
``RedisCache._cache`` 是 ``RedisCacheClient`` 实例（没有 ``_cache`` 属性，原生客户端经
``get_client(write=True)`` 取），于是恒返回 ``None``，工具取消 / SSE 帧号回放 / 跨 worker
steer 路由 / 运行登记 / 并发闸门全部静默降级。

本文件用**真实**的 ``django.core.cache.backends.redis.RedisCache`` 实例 + monkeypatch
``RedisCacheClient.get_client`` 返回进程内 stub 验证（不连真实 Redis）：

1. Django 6.1 链下 ``raw_redis_client()`` 返回 ``get_client(write=True)`` 的客户端；
2. 旧链 ``cache._cache._cache`` 仍可回退（老 Django / 自定义后端）；
3. ``_redis_client()`` 的严格语义不变（非 Redis 后端抛 ``RuntimeError``）；
4. ``redis_cache_enabled()`` 为真却取不到客户端时限频打 WARNING；
5. ``tool_cancel._write_cancel_flag`` 与 ``event_bus.record_frame`` 经该客户端可用。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest
import redis
from django.core.cache.backends.redis import RedisCache, RedisCacheClient

from apps.agent.services import event_bus, tool_cancel

_LOGGER_NAME = "apps.agent.services.event_bus"


class _StubRedis(redis.Redis):
    """只实现取消旗标与 Stream 帧号用到的子集（不建连接池、不碰网络）。

    继承 ``redis.Redis`` 是为了过 ``event_bus.record_frame`` 的 ``isinstance`` 收敛；
    ``__init__`` 不调父类。
    """

    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.set_calls: list[tuple[str, str, int | None]] = []
        self.xadd_calls: list[dict[str, Any]] = []
        self.ttls: dict[str, int] = {}

    def set(self, name: str, value: str, ex: int | None = None, **kwargs: Any) -> bool:
        self.set_calls.append((name, str(value), ex))
        return True

    def incr(self, key: str, amount: int = 1) -> int:
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]

    def incrby(self, key: str, amount: int) -> int:
        self.counters[key] = self.counters.get(key, 0) + int(amount)
        return self.counters[key]

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str | None = None,
        **kwargs: Any,
    ) -> bytes:
        self.xadd_calls.append({"name": name, "id": id, "fields": dict(fields), "kwargs": kwargs})
        return str(id).encode()

    def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = int(ttl)
        return True


@pytest.fixture
def django6_redis_cache(monkeypatch: pytest.MonkeyPatch) -> tuple[RedisCache, _StubRedis, list[dict[str, Any]]]:
    """把 ``event_bus.cache`` 换成真实 Django 6.1 ``RedisCache`` 实例并桩掉 ``get_client``。

    不 patch 旧私有属性 ``_cache``：走的就是生产里 ``RedisCache._cache`` 是
    ``RedisCacheClient`` 实例、原生客户端只能经 ``get_client(write=True)`` 拿的真实路径。
    """
    stub = _StubRedis()
    calls: list[dict[str, Any]] = []

    def _fake_get_client(self: RedisCacheClient, key: Any = None, *, write: bool = False) -> _StubRedis:
        calls.append({"key": key, "write": write})
        return stub

    monkeypatch.setattr(RedisCacheClient, "get_client", _fake_get_client)
    cache = RedisCache("redis://127.0.0.1:6379/0", {})
    monkeypatch.setattr(event_bus, "cache", cache)
    return cache, stub, calls


# ── 取客户端的三种形态 ────────────────────────────────────────────────────


def test_raw_redis_client_works_with_real_django6_redis_cache(
    django6_redis_cache: tuple[RedisCache, _StubRedis, list[dict[str, Any]]],
) -> None:
    """Django 6.1 ``RedisCache``：经 ``_cache.get_client(write=True)`` 取到原生客户端。"""
    cache, stub, calls = django6_redis_cache
    # 确认拿到的确实是 Django 6.1 的 RedisCacheClient（没有旧链 ``_cache`` 属性）。
    assert isinstance(cache._cache, RedisCacheClient)
    assert not hasattr(cache._cache, "_cache")

    assert event_bus.raw_redis_client() is stub
    assert calls == [{"key": None, "write": True}]


def test_raw_redis_client_falls_back_to_legacy_cache_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """老 Django / 自定义后端：``cache._cache._cache`` 仍可回退。"""
    stub = _StubRedis()

    class _LegacyInner:
        def __init__(self) -> None:
            self._cache = stub

    class _LegacyCache:
        def __init__(self) -> None:
            self._cache = _LegacyInner()

    monkeypatch.setattr(event_bus, "cache", _LegacyCache())
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: True)

    assert event_bus.raw_redis_client() is stub


def test_raw_redis_client_supports_no_arg_get_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """只有无参 ``get_client()`` 的自定义后端：``TypeError`` 时退回无参调用。"""
    stub = _StubRedis()
    calls: list[str] = []

    class _NoArgHolder:
        def get_client(self) -> _StubRedis:
            calls.append("no-arg")
            return stub

    class _CustomCache:
        def __init__(self) -> None:
            self._cache = _NoArgHolder()

    monkeypatch.setattr(event_bus, "cache", _CustomCache())
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: True)

    assert event_bus.raw_redis_client() is stub
    assert calls == ["no-arg"]


def test_strict_redis_client_still_raises_on_non_redis_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """``_redis_client()`` 的抛错语义不能被 raw 兼容改动破坏。"""
    monkeypatch.setattr(event_bus, "cache", object())
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: False)

    with pytest.raises(RuntimeError):
        event_bus._redis_client()
    assert event_bus.raw_redis_client() is None


# ── 可观测性：配置了 Redis 却取不到客户端要留痕（限频） ────────────────────


def test_missing_client_warns_once_when_redis_configured(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``redis_cache_enabled()`` 为真但 client 为 None：打 WARNING，且高频重试不刷屏。"""
    monkeypatch.setattr(event_bus, "cache", object())
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: True)
    monkeypatch.setattr(event_bus, "_last_raw_redis_warning_at", 0.0)

    with caplog.at_level(logging.WARNING, logger=_LOGGER_NAME):
        assert event_bus.raw_redis_client() is None
        assert event_bus.raw_redis_client() is None

    records = [
        record
        for record in caplog.records
        if record.name == _LOGGER_NAME
        and record.levelno == logging.WARNING
        and "缓存后端配置为 Redis" in record.getMessage()
    ]
    assert len(records) == 1


def test_missing_client_does_not_warn_when_redis_not_configured(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """开发环境 LocMemCache：取不到客户端本来就是约定行为，不打 WARNING。"""
    monkeypatch.setattr(event_bus, "cache", object())
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: False)
    monkeypatch.setattr(event_bus, "_last_raw_redis_warning_at", 0.0)

    with caplog.at_level(logging.WARNING, logger=_LOGGER_NAME):
        assert event_bus.raw_redis_client() is None

    assert not [
        record for record in caplog.records if record.name == _LOGGER_NAME and record.levelno >= logging.WARNING
    ]


# ── 调用方：取消旗标 / SSE 帧号经该客户端可用 ──────────────────────────────


def test_write_cancel_flag_returns_true_with_client_from_django_cache(
    django6_redis_cache: tuple[RedisCache, _StubRedis, list[dict[str, Any]]],
) -> None:
    """N-R3-09 用户可见症状：真实 RedisCache 下取消旗标必须写入成功（返回 True）。"""
    _cache, stub, _calls = django6_redis_cache

    assert tool_cancel._write_cancel_flag("sess-r3", "tc-42") is True
    assert len(stub.set_calls) == 1
    key, payload, ex = stub.set_calls[0]
    assert key == f"{tool_cancel.TOOL_CANCEL_KEY_PREFIX}sess-r3"
    assert ex == tool_cancel.TOOL_CANCEL_TTL_S == 300
    body = json.loads(payload)
    assert body["tool_call_id"] == "tc-42"
    assert body["reason"] == tool_cancel.CANCEL_REQUESTED_MESSAGE


def test_record_frame_uses_client_from_django_cache(
    django6_redis_cache: tuple[RedisCache, _StubRedis, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 RedisCache 下 ``record_frame`` 必须返回帧号并把 entry id 写成 ``{seq}-0``。"""
    _cache, stub, _calls = django6_redis_cache
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: True)

    seq = event_bus.record_frame("sess-r3-stream", {"type": "meta"})

    assert seq is not None and seq > 0
    assert [call["id"] for call in stub.xadd_calls] == [f"{seq}-0"]
    assert json.loads(stub.xadd_calls[0]["fields"]["data"]) == {"type": "meta"}
    stream_key = f"{event_bus._EVENT_STREAM_PREFIX}sess-r3-stream"
    assert stub.ttls[stream_key] == event_bus._EVENT_STREAM_TTL
