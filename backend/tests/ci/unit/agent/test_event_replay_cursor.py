"""帧序号 / SSE ``id:`` 行 / 断线回放游标的一致性单元测试。

这条链路此前有三个洞（本文件逐条钉住）：

1. ``_append_to_stream`` 不传 ``id=``，XADD 自生成**毫秒时间戳** entry id；而
   ``replay_events`` 拿帧号（``seq``）当 XRANGE 的 ``min`` —— 两个量纲对不上，
   游标恒失效，回放要么全量要么空。
2. ``_sse`` 支持 ``payload.pop("_seq")``，但全仓没有任何地方写这个键 → SSE 永远
   不发 ``id:`` 行，前端无从维护 ``lastEventId``。
3. ``replay_events`` 把 ``_origin``（跨 worker 去重标记）原样回放给前端。

测试用继承 ``redis.Redis`` 的进程内 fake，**不连真实 Redis**（本机/CI 的
``REDIS_URL`` 可能指向真实实例，连上去写别人的 Stream 比不测还糟）。
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
import redis

from apps.agent.api import chat_api
from apps.agent.services import event_bus


class _FakeRedis(redis.Redis):
    """只实现 ``record_frame`` / ``replay_events`` 用到的 Redis Stream 子集。

    继承 ``redis.Redis`` 是为了过 ``event_bus`` 的 ``isinstance`` 收敛；
    ``__init__`` 不调父类，不建连接池、不碰网络。
    """

    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.ttls: dict[str, int] = {}
        self.xadd_calls: list[dict[str, Any]] = []
        self.xrange_calls: list[dict[str, str]] = []
        self.failing: set[str] = set()

    def _maybe_fail(self, method: str) -> None:
        if method in self.failing:
            raise redis.exceptions.ConnectionError(f"{method} 不可用（fake）")

    def incr(self, key: str, amount: int = 1) -> int:
        self._maybe_fail("incr")
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]

    def incrby(self, key: str, amount: int) -> int:
        self._maybe_fail("incrby")
        self.counters[key] = self.counters.get(key, 0) + int(amount)
        return self.counters[key]

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str | None = None,
        **kwargs: Any,
    ) -> bytes:
        self._maybe_fail("xadd")
        self.xadd_calls.append({"name": name, "id": id, "fields": dict(fields), "kwargs": kwargs})
        self.streams.setdefault(name, []).append((str(id), {str(k): str(v) for k, v in fields.items()}))
        return str(id).encode()

    def expire(self, key: str, ttl: int) -> bool:
        self._maybe_fail("expire")
        self.ttls[key] = int(ttl)
        return True

    def xrange(self, name: str, min: str = "-", max: str = "+", **kwargs: Any) -> list[Any]:
        self._maybe_fail("xrange")
        self.xrange_calls.append({"name": name, "min": str(min), "max": str(max)})
        lower_text = str(min)
        exclusive = lower_text.startswith("(")
        lower_text = lower_text.lstrip("(")
        lower = None if lower_text in {"", "-"} else self._parse_id(lower_text)
        entries: list[Any] = []
        for entry_id, fields in self.streams.get(name, []):
            if lower is not None:
                current = self._parse_id(entry_id)
                if current < lower or (exclusive and current == lower):
                    continue
            # 原生客户端 decode_responses 默认 False：键值都是 bytes。
            entries.append((entry_id.encode(), {k.encode(): v.encode() for k, v in fields.items()}))
        return entries

    @staticmethod
    def _parse_id(entry_id: str) -> tuple[int, int]:
        ms, _, seq = entry_id.partition("-")
        return int(ms or 0), int(seq or 0)


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    """让 event_bus 认为 Redis 可用，并把它换成进程内 fake。"""
    fake = _FakeRedis()
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: True)
    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: fake)
    return fake


def _stream_key(session_id: str = "sid") -> str:
    return f"{event_bus._EVENT_STREAM_PREFIX}{session_id}"


# ── C1：record_frame ──────────────────────────────────────────────────────────


def test_record_frame_returns_increasing_seq_and_xadd_id(fake_redis: _FakeRedis) -> None:
    """帧号递增，XADD 的 entry id 必须是 ``{seq}-0``（不是毫秒自生成 id）。"""
    before_ms = int(time.time() * 1000)
    first = event_bus.record_frame("sid", {"type": "meta", "session_id": "sid"})
    second = event_bus.record_frame("sid", {"type": "done", "finish_reason": "ok"})

    assert first is not None and second is not None
    assert second > first
    # 首次使用必须从毫秒时钟之上起跳，否则新 id 小于旧毫秒 id，XADD 直接报错。
    assert first > before_ms
    assert [call["id"] for call in fake_redis.xadd_calls] == [f"{first}-0", f"{second}-0"]
    assert [call["fields"]["seq"] for call in fake_redis.xadd_calls] == [str(first), str(second)]
    assert json.loads(fake_redis.xadd_calls[0]["fields"]["data"]) == {"type": "meta", "session_id": "sid"}
    # TTL 只加在 Stream 上；帧号 key 不设过期（过期即计数掉回小值，id 立刻乱序）。
    assert fake_redis.ttls[_stream_key()] == event_bus._EVENT_STREAM_TTL
    assert f"{_stream_key()}:seq" not in fake_redis.ttls


def test_record_frame_continues_above_legacy_millisecond_ids(fake_redis: _FakeRedis) -> None:
    """老实现写下的毫秒 id 已在 Stream 里：新帧号必须继续在它们之上。"""
    legacy_ms = 1_700_000_000_000
    fake_redis.streams[_stream_key()] = [
        (f"{legacy_ms}-0", {"seq": "1", "data": json.dumps({"type": "meta"})}),
    ]

    seq = event_bus.record_frame("sid", {"type": "done"})

    assert seq is not None
    assert seq > legacy_ms


def test_append_to_stream_delegates_to_record_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    """总线发事件落 Stream 也走 record_frame——全仓唯一帧号来源。"""
    calls: list[tuple[str, dict[str, Any]]] = []

    def _record(session_id: str, event: dict[str, Any]) -> int:
        calls.append((session_id, event))
        return 9

    monkeypatch.setattr(event_bus, "record_frame", _record)
    event = {"type": "approval_request", "approval_id": "a-1"}

    event_bus._append_to_stream("sid", event)

    assert calls == [("sid", event)]


# ── C1：replay_events 游标与内部键 ────────────────────────────────────────────


def _seed_stream(fake_redis: _FakeRedis) -> None:
    fake_redis.streams[_stream_key()] = [
        ("4-0", {"seq": "4", "data": json.dumps({"type": "done", "_origin": "worker-a"})}),
        ("5-0", {"seq": "5", "data": json.dumps({"type": "activity", "_seq": 5, "status": "thinking"})}),
        (
            "6-0",
            {
                "seq": "6",
                "data": json.dumps(
                    {"type": "approval_request", "_origin": "worker-b", "_seq": 6, "approval_id": "a-1"}
                ),
            },
        ),
        ("7-0", {"seq": "7", "data": json.dumps({"type": "done", "finish_reason": "ok"})}),
    ]


def test_replay_returns_only_frames_after_cursor_and_strips_internal_keys(fake_redis: _FakeRedis) -> None:
    """``last_event_id=5`` 只回 seq>5 的帧，并剥掉 ``_origin`` / ``_seq``。"""
    _seed_stream(fake_redis)

    events = event_bus.replay_events("sid", 5)

    assert [event["type"] for event in events] == ["approval_request", "done"]
    assert events[0]["approval_id"] == "a-1"
    assert all(not any(str(key).startswith("_") for key in event) for event in events)
    # 排他下界：拿帧号直接当 XRANGE 的 min，不能再 +1 或按毫秒换算。
    assert fake_redis.xrange_calls[-1]["min"] == "(5"
    assert fake_redis.xrange_calls[-1]["name"] == _stream_key()


def test_replay_with_zero_cursor_returns_everything(fake_redis: _FakeRedis) -> None:
    _seed_stream(fake_redis)

    events = event_bus.replay_events("sid", 0)

    assert [event["type"] for event in events] == ["done", "activity", "approval_request", "done"]
    assert fake_redis.xrange_calls[-1]["min"] == "-"


# ── C2：_stamped / _sse ──────────────────────────────────────────────────────


def test_stamped_marks_control_frames_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """控制帧打 ``_seq``；delta 等过程帧不打号、不调 record_frame。"""
    recorded: list[tuple[str, dict[str, Any]]] = []

    def _record(session_id: str, event: dict[str, Any]) -> int:
        recorded.append((session_id, dict(event)))
        return 41

    monkeypatch.setattr(chat_api, "record_frame", _record)

    approval = {"type": "approval_request", "approval_id": "a-1"}
    assert chat_api._stamped("sid", approval) is approval
    assert approval["_seq"] == 41

    done = {"type": "done", "finish_reason": "ok"}
    chat_api._stamped("sid", done)
    assert done["_seq"] == 41

    delta = {"type": "delta", "content": "字"}
    assert chat_api._stamped("sid", delta) is delta
    assert "_seq" not in delta

    assert [event["type"] for _sid, event in recorded] == ["approval_request", "done"]


def test_stamped_skips_id_when_redis_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_api, "record_frame", lambda session_id, event: None)

    event = {"type": "meta", "session_id": "sid"}
    chat_api._stamped("sid", event)

    assert "_seq" not in event


def test_sse_emits_id_line_and_drops_internal_key() -> None:
    """``_sse`` 把 ``_seq`` 变成 ``id:`` 行，且不把内部键塞进 data。"""
    raw = chat_api._sse({"_seq": 7, "type": "done", "finish_reason": "ok"})

    assert raw.startswith(b"id: 7\n")
    assert b"data: " in raw
    assert b'"_seq"' not in raw
    # 没有帧号（非控制帧 / Redis 不可用）时不能冒出一条空的 ``id:`` 行。
    assert chat_api._sse({"type": "delta", "content": "字"}).startswith(b"data: ")


# ── 降级：Redis 不可用 / 异常都不许抛 ────────────────────────────────────────


def test_record_frame_and_replay_return_none_when_redis_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: False)

    assert event_bus.record_frame("sid", {"type": "meta"}) is None
    assert event_bus.replay_events("sid", 5) == []


def test_record_frame_and_replay_return_none_when_client_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: True)
    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: None)

    assert event_bus.record_frame("sid", {"type": "meta"}) is None
    assert event_bus.replay_events("sid", 5) == []


def test_record_frame_swallows_redis_errors(fake_redis: _FakeRedis) -> None:
    fake_redis.failing.add("xadd")

    assert event_bus.record_frame("sid", {"type": "meta"}) is None


def test_replay_swallows_redis_errors(fake_redis: _FakeRedis) -> None:
    fake_redis.failing.add("xrange")

    assert event_bus.replay_events("sid", 5) == []
