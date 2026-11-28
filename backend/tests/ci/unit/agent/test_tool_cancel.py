"""单点取消（``acp3-contract.md`` §C11 / §C13）：编排侧入口 + 总线控制帧。

## 被测的五件事

1. 成功路径：``POST /agent/sessions/{id}/tools/{tool_call_id}/cancel`` 回
   ``ok=True`` 且把 ``tool_call_id`` 原样带回；同一会话的总线上出现**一条**
   ``tool_cancelled`` 帧，``fachuan:toolcancel:{session}`` 也真的落盘了
   （TTL 300、JSON 形状与 MCP 侧 ``cancellation.request_cancel`` 同源）；
2. 这一轮根本没在跑：``ok=False`` + 一句人话，且**什么都没写**——那条 key 有 5 分钟
   TTL，给空闲会话写进去等于给下一次工具调用埋雷；
3. Redis 挂掉（``set`` 抛错）：``ok=False`` 不 500，且不推帧（界面不该先绿后红）；
4. 别人的会话 404（不是 403），响应体里不含会话的任何东西；
5. 未登录拿不到任何东西。

全部离线：Redis 用继承 ``redis.Redis`` 的进程内 fake（同 ``test_event_replay_cursor``
的做法，**不连真实实例**）；总线用真 ``EventBus`` 的订阅队列断言；不起任何后端进程。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
import redis

from apps.agent.models import AgentSession
from apps.agent.services import event_bus, tool_cancel
from apps.agent.services.running_registry import RUNNING_KEY

TEST_PASSWORD = "x-test-12345678"  # pragma: allowlist secret
BASE = "/api/v1/agent/sessions"


class _FakeRedis(redis.Redis):
    """只实现本文件用到的子集（hash + string）。

    继承 ``redis.Redis`` 是为了过 ``event_bus.record_frame`` 的 ``isinstance`` 收敛；
    ``__init__`` 不调父类，不建连接池、不碰网络。``hgetall`` 刻意回 bytes
    （原生客户端 ``decode_responses=False``），证明读路径真的解了码。
    """

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.strings: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.failing: set[str] = set()

    def _maybe_fail(self, method: str) -> None:
        if method in self.failing:
            raise redis.exceptions.ConnectionError(f"{method} 不可用（fake）")

    def hset(self, name: str, key: str, value: str) -> int:
        self._maybe_fail("hset")
        bucket = self.hashes.setdefault(name, {})
        is_new = 0 if key in bucket else 1
        bucket[key] = value
        return is_new

    def hdel(self, name: str, *keys: str) -> int:
        self._maybe_fail("hdel")
        bucket = self.hashes.get(name, {})
        removed = 0
        for key in keys:
            removed += 1 if bucket.pop(key, None) is not None else 0
        return removed

    def hgetall(self, name: str) -> dict[bytes, bytes]:
        self._maybe_fail("hgetall")
        return {field.encode(): value.encode() for field, value in self.hashes.get(name, {}).items()}

    def expire(self, name: str, ttl: int) -> bool:
        self._maybe_fail("expire")
        self.ttls[name] = int(ttl)
        return True

    def set(self, name: str, value: str, ex: int | None = None, **kwargs: Any) -> bool:
        self._maybe_fail("set")
        self.strings[name] = str(value)
        if ex is not None:
            self.ttls[name] = int(ex)
        return True


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    """把裸 Redis 换成进程内 fake，并显式关掉跨进程分发。

    ``redis_cache_enabled()`` 必须打成 ``False``：否则 ``EventBus.publish`` 会绕过
    打桩、经 Django 缓存写**真实** Redis（本机/CI 可能配了 ``REDIS_URL``），中继协程
    也会在不同事件循环里互相踩。

    两把 ``_lock`` 每例换新：``EventBus`` / ``LiveSessionRegistry`` 都是进程级单例，
    内部的 ``asyncio.Lock`` 一旦被某个循环用过就绑死那个循环（换循环再竞争直接
    RuntimeError），而本文件既有 pytest-asyncio 的循环、也有 ``Client`` 为 async 视图
    另起的循环。
    """
    from apps.agent.services.live_sessions import get_live_registry

    fake = _FakeRedis()
    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: fake)
    monkeypatch.setattr(event_bus, "redis_cache_enabled", lambda: False)
    monkeypatch.setattr(event_bus.get_bus(), "_lock", asyncio.Lock())
    monkeypatch.setattr(get_live_registry(), "_lock", asyncio.Lock())
    return fake


def _make_user(username: str) -> tuple[Any, Any]:
    """建一个已登录的律师 + 客户端（与会话端点的真实鉴权路径一致）。"""
    from django.test import Client

    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"单点取消所-{username}")
    user = Lawyer.objects.create_user(username=username, password=TEST_PASSWORD, law_firm=firm)
    client = Client()
    client.force_login(user)
    return user, client


def _seed_running_turn(fake: _FakeRedis, session_id: str) -> None:
    """往注册表塞一条「本会话有一轮在跑」（= 可能有工具在飞）。"""
    run_id = f"{session_id}:pi:1"
    fake.hashes.setdefault(RUNNING_KEY, {})[run_id] = json.dumps(
        {
            "run_id": run_id,
            "session_id": session_id,
            "agent": "pi",
            "turn": 1,
            "started_at": "2026-01-02T03:04:05+00:00",
        }
    )


class TestCancelRunningTool:
    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_publishes_tool_cancelled_frame_and_writes_flag(self, fake_redis: _FakeRedis) -> None:
        """成功：旗标落地（MCP 侧据此停）**且**总线上有控制帧（界面据此结算那一行）。"""
        session = await AgentSession.objects.acreate(title="有工具在跑", origin="chat")
        session_id = str(session.session_id)
        bus = event_bus.get_bus()
        # SSE 连接还挂着 = 这一轮没结束（``_turn_in_flight`` 的订阅者信号）
        queue = await bus.register(session_id)
        try:
            result = await tool_cancel.cancel_running_tool(session, "tc-1", name="web_search")
            frame = await asyncio.wait_for(queue.get(), timeout=1.0)
        finally:
            await bus.unregister(session_id, queue)

        assert result == {"ok": True, "reason": tool_cancel.CANCEL_REQUESTED_MESSAGE}
        assert frame["type"] == "tool_cancelled"
        assert frame["tool_call_id"] == "tc-1"
        assert frame["name"] == "web_search"
        assert frame["reason"] == tool_cancel.CANCEL_REQUESTED_MESSAGE
        # 旗标形状与 MCP 侧 ``mcp_server/cancellation.py`` 同源（同一个 key、同一段 JSON）
        key = f"{tool_cancel.TOOL_CANCEL_KEY_PREFIX}{session_id}"
        payload = json.loads(fake_redis.strings[key])
        assert payload["tool_call_id"] == "tc-1"
        assert payload["reason"] == tool_cancel.CANCEL_REQUESTED_MESSAGE
        assert isinstance(payload["ts"], float)
        assert fake_redis.ttls[key] == tool_cancel.TOOL_CANCEL_TTL_S == 300

    @pytest.mark.asyncio
    async def test_idle_session_is_refused_without_arming_the_flag(self, fake_redis: _FakeRedis) -> None:
        """这一轮没在跑：不写旗标（否则 5 分钟内下一次工具调用会被当成「用户取消」）。"""
        session = SimpleNamespace(session_id="sess-idle")

        result = await tool_cancel.cancel_running_tool(session, "tc-1")

        assert result["ok"] is False
        assert result["reason"] == "该会话当前没有正在运行的一轮，没有可取消的工具"
        assert fake_redis.strings == {}

    @pytest.mark.asyncio
    async def test_redis_failure_reports_reason_and_publishes_nothing(self, fake_redis: _FakeRedis) -> None:
        """Redis 挂掉：``ok=False`` + 一句人话，且不推帧（界面不能先变绿再变红）。"""
        session = SimpleNamespace(session_id="sess-broken")
        bus = event_bus.get_bus()
        queue = await bus.register("sess-broken")
        fake_redis.failing.add("set")
        try:
            result = await tool_cancel.cancel_running_tool(session, "tc-1")
            published = queue.empty()
        finally:
            await bus.unregister("sess-broken", queue)

        assert result["ok"] is False
        assert "缓存不可用" in result["reason"]
        assert published is True


class TestCancelEndpoint:
    @pytest.mark.django_db
    def test_owner_cancels_and_gets_tool_call_id_back(self, fake_redis: _FakeRedis) -> None:
        """HTTP 成功路径：200 + 三元组回执，旗标里是前端传来的那个 id。"""
        user, client = _make_user("tool-cancel-owner")
        session = AgentSession.objects.create(title="跑着", origin="chat", user=user)
        session_id = str(session.session_id)
        _seed_running_turn(fake_redis, session_id)

        response = client.post(f"{BASE}/{session_id}/tools/tc-9/cancel")

        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        assert response.json() == {
            "ok": True,
            "reason": tool_cancel.CANCEL_REQUESTED_MESSAGE,
            "tool_call_id": "tc-9",
        }
        stored = json.loads(fake_redis.strings[f"{tool_cancel.TOOL_CANCEL_KEY_PREFIX}{session_id}"])
        assert stored["tool_call_id"] == "tc-9"

    @pytest.mark.django_db
    def test_other_users_session_is_404(self, fake_redis: _FakeRedis) -> None:
        """别人的会话必须 404（不是 403）：连「这个 id 存在」都不该泄露，也不许写旗标。"""
        owner, owner_client = _make_user("tool-cancel-owner-2")
        session = AgentSession.objects.create(title="别人的会话", origin="chat", user=owner)
        session_id = str(session.session_id)
        _seed_running_turn(fake_redis, session_id)
        _, intruder = _make_user("tool-cancel-intruder")

        response = intruder.post(f"{BASE}/{session_id}/tools/tc-1/cancel")

        assert response.status_code == 404
        # 不只看状态码：响应体里不许出现这位会话的任何东西，且取消旗标一个字都没写
        assert "别人的会话" not in response.content.decode()
        assert fake_redis.strings == {}
        # 对照：owner 本人打同一个 id 是 200（证明 404 是归属判定的结论，不是坏路由）
        assert owner_client.post(f"{BASE}/{session_id}/tools/tc-1/cancel").json()["tool_call_id"] == "tc-1"

    def test_requires_auth(self, api_client: Any) -> None:
        import uuid

        response = api_client.post(f"{BASE}/{uuid.uuid4()}/tools/tc-1/cancel")

        assert response.status_code in (401, 403)
        assert "reason" not in response.json()
