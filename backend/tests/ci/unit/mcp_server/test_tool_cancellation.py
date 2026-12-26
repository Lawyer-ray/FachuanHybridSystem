"""协作式取消（单点取消 A lane）的契约门禁。

## 为什么要有这道门禁

取消是「增值能力」，它的四类失效在线上都不会报错，只会静默变差：

1. **``should_abort()`` 不纯**：它每个上游请求前都被调（550 个 sync 工具 ×
   每次重试）。一旦它去碰 Redis，取消能力就变成「所有工具都多一跳阻塞 IO」，
   Redis 抖动时全库工具一起卡死。这里钉死「无 context 恒 False」「token 置位后
   True」「置位能被 ``to_thread`` 工作线程读到」，并且用例里**不给**它任何 Redis。
2. **取消请求写不下来**：agent 侧写 Redis，MCP 侧读同一个**裸**键
   （``fachuan:toolcancel:{session}``）。键名 / JSON / TTL 任一处漂移，两边就
   永远对不上，表现成「点了停止没反应」。Redis 挂掉时又必须返回 ``False``
   （否则「点停止」变成 500）。
3. **检查点没接上**：``client.get`` / ``post`` 是 sync 工具唯一的通用退出口，
   漏了它整条链路等于只有 3 个 async 工具能停。
4. **闸门自己改语义**：anyio 的 task group 会把**任何**穿过它的异常包成
   ``ExceptionGroup``（实测），而 SDK 的 dispatcher 按异常类型决定回哪个
   JSON-RPC 错误——被包一层就从「未知工具」变成「服务器内部错误」。不取消时的
   行为必须逐字不变。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest import mock

import anyio
import httpx
import pytest

from mcp_server import cancellation
from mcp_server.cancellation import (
    CANCEL_TTL_SECONDS,
    CancelToken,
    ToolCancelled,
    bind_token,
    cancel_key,
    clear_cancel,
    pending_cancel,
    request_cancel,
    should_abort,
    unbind_token,
)


class _FakeRedis:
    """``redis.Redis`` 的最小替身：只需要 ``set`` / ``get`` / ``delete``。"""

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.set_calls: list[tuple[str, Any, int | None]] = []
        self.deleted: list[str] = []
        self.raise_on: str = ""

    def set(self, key: str, value: Any, ex: int | None = None) -> bool:
        if self.raise_on == "set":
            raise OSError("redis 断了")
        self.set_calls.append((key, value, ex))
        self.store[key] = value.encode("utf-8") if isinstance(value, str) else value
        return True

    def get(self, key: str) -> bytes | None:
        if self.raise_on == "get":
            raise OSError("redis 断了")
        return self.store.get(key)

    def delete(self, key: str) -> int:
        if self.raise_on == "delete":
            raise OSError("redis 断了")
        self.deleted.append(key)
        return 1 if self.store.pop(key, None) is not None else 0


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    """把 ``cancellation`` 的原生 Redis 取法换成本进程假客户端。"""
    fake = _FakeRedis()
    monkeypatch.setattr(cancellation, "_redis_client", lambda: fake)
    return fake


def _fresh_client(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, mock.MagicMock]:
    """一个不发网络请求的 ``FachuanClient``（``_headers`` 也避开鉴权链路）。"""
    from mcp_server.client import FachuanClient

    fc = FachuanClient()
    fake_http = mock.MagicMock(spec=httpx.Client)
    fc._http = fake_http
    monkeypatch.setattr(fc, "_headers", lambda: {"Authorization": "Bearer test"})
    return fc, fake_http


def _with_token(token: CancelToken) -> Any:
    """在当前 context 里装上 token，返回复位句柄（调用方在 ``finally`` 里 ``unbind_token``）。"""
    return bind_token(token)


class TestShouldAbortIsPureMemory:
    """``should_abort()`` 必须是纯内存读：无 context 恒 False，置位后 True。"""

    def test_without_context_is_false(self) -> None:
        assert should_abort() is False

    def test_false_before_set_and_true_after_set(self) -> None:
        token = CancelToken()
        handle = _with_token(token)
        try:
            assert should_abort() is False
            token.set()
            assert should_abort() is True
        finally:
            unbind_token(handle)

    def test_reset_restores_previous_state(self) -> None:
        token = CancelToken()
        token.set()
        handle = _with_token(token)
        assert should_abort() is True
        unbind_token(handle)
        assert should_abort() is False, "复位后不能把上一轮的旗标漏给后续请求"

    def test_cancelled_token_is_visible_from_worker_thread(self) -> None:
        """watcher 在事件循环里置位、工具在 ``to_thread`` 工作线程里读——必须可见。

        ``to_thread`` 传的是 context **拷贝**，``ContextVar.set()`` 在拷贝上改不到
        父上下文；能做到这一点靠的是「共享同一个 token 对象」。
        """

        async def _run() -> bool:
            token = CancelToken()
            handle = _with_token(token)
            try:
                token.set()
                return await anyio.to_thread.run_sync(should_abort)
            finally:
                unbind_token(handle)

        assert asyncio.run(_run()) is True


class TestRequestCancel:
    """写旗标：键 / JSON / TTL 与 agent 侧写入方必须逐字一致；失败只返回 False。"""

    def test_writes_bare_key_with_ttl_and_json(self, fake_redis: _FakeRedis) -> None:
        assert request_cancel("sess-1", tool_call_id="call-9", reason="用户点了停止") is True

        assert len(fake_redis.set_calls) == 1
        key, raw, ex = fake_redis.set_calls[0]
        assert key == "fachuan:toolcancel:sess-1", "必须是裸键：Django cache 会给键加前缀，两边就对不上了"
        assert ex == CANCEL_TTL_SECONDS == 300
        payload = json.loads(raw)
        assert payload["tool_call_id"] == "call-9"
        assert payload["reason"] == "用户点了停止"
        assert isinstance(payload["ts"], float)

    def test_returns_false_without_redis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(cancellation, "_redis_client", lambda: None)
        assert request_cancel("sess-1", tool_call_id="call-9") is False

    def test_returns_false_and_does_not_raise_when_redis_dies(self, fake_redis: _FakeRedis) -> None:
        fake_redis.raise_on = "set"
        assert request_cancel("sess-1", tool_call_id="call-9") is False

    def test_empty_session_is_not_written(self, fake_redis: _FakeRedis) -> None:
        assert request_cancel("  ") is False
        assert fake_redis.set_calls == []

    def test_round_trip_then_clear(self, fake_redis: _FakeRedis) -> None:
        request_cancel("sess-1", tool_call_id="call-9", reason="stop")
        flag = pending_cancel("sess-1")
        assert flag is not None
        assert (flag["tool_call_id"], flag["reason"]) == ("call-9", "stop")

        clear_cancel("sess-1")
        assert pending_cancel("sess-1") is None
        assert fake_redis.deleted == [cancel_key("sess-1")]

    def test_pending_cancel_survives_broken_payload(self, fake_redis: _FakeRedis) -> None:
        fake_redis.store[cancel_key("sess-1")] = b"not-json"
        assert pending_cancel("sess-1") is None
        fake_redis.store[cancel_key("sess-1")] = b"[1, 2]"
        assert pending_cancel("sess-1") is None

    def test_pending_cancel_returns_none_when_redis_dies(self, fake_redis: _FakeRedis) -> None:
        fake_redis.raise_on = "get"
        assert pending_cancel("sess-1") is None

    def test_clear_cancel_is_idempotent(self, fake_redis: _FakeRedis) -> None:
        clear_cancel("sess-1")
        clear_cancel("sess-1")
        assert fake_redis.deleted == [cancel_key("sess-1"), cancel_key("sess-1")]

    def test_clear_cancel_swallows_redis_failure(self, fake_redis: _FakeRedis) -> None:
        fake_redis.store[cancel_key("sess-1")] = b'{"tool_call_id": "call-9"}'
        fake_redis.raise_on = "delete"
        clear_cancel("sess-1")  # 不抛（Redis 挂了也不能影响工具收尾）
        assert pending_cancel("sess-1") is not None, "删除失败时旗标还在，只能靠 TTL 兜底"


class TestClientCheckpoint:
    """``client.get`` / ``post`` 是 550 个 sync 工具唯一的通用退出口。"""

    def test_get_raises_tool_cancelled_after_token_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fc, fake_http = _fresh_client(monkeypatch)
        token = CancelToken()
        token.set()
        handle = _with_token(token)
        try:
            with pytest.raises(ToolCancelled) as exc_info:
                fc.get("/cases/")
        finally:
            unbind_token(handle)
        assert "已按用户要求取消" in str(exc_info.value)
        fake_http.get.assert_not_called()

    def test_post_raises_tool_cancelled_after_token_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fc, fake_http = _fresh_client(monkeypatch)
        token = CancelToken()
        token.set()
        handle = _with_token(token)
        try:
            with pytest.raises(ToolCancelled):
                fc.post("/cases/", json={"name": "x"})
        finally:
            unbind_token(handle)
        fake_http.post.assert_not_called()

    def test_get_is_unchanged_without_cancel(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """不取消时逐字不变：照常发请求、照常返回 JSON。"""
        fc, fake_http = _fresh_client(monkeypatch)
        fake_http.get.return_value = httpx.Response(
            200,
            json={"items": []},
            request=httpx.Request("GET", "http://testserver/api/v1/cases/"),
        )

        assert fc.get("/cases/") == {"items": []}
        assert fake_http.get.call_count == 1

    def test_get_retry_backoff_checkpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """退避那 0.5s 里被取消：第二次尝试不再发出。"""
        from mcp_server import client as client_mod

        fc, fake_http = _fresh_client(monkeypatch)
        fake_http.get.return_value = httpx.Response(
            503,
            request=httpx.Request("GET", "http://testserver/api/v1/cases/"),
        )
        token = CancelToken()
        handle = _with_token(token)
        try:
            # 第一次 503 后进入退避；把 sleep 换成「退避期间用户点了停止」。
            monkeypatch.setattr(client_mod.time, "sleep", lambda _seconds: token.set())
            with pytest.raises(ToolCancelled):
                fc.get("/cases/")
        finally:
            unbind_token(handle)
        assert fake_http.get.call_count == 1, "取消后不该再发第二次请求"


class TestGateInstallIsIdempotent:
    """``install_tool_cancel_gate`` 装两次不能把中间件挂两遍（否则轮询翻倍）。"""

    def test_install_twice_appends_once(self) -> None:
        from mcp.server.mcpserver import MCPServer

        from mcp_server.tool_cancel_gate import ToolCancelGateMiddleware, install_tool_cancel_gate

        server = MCPServer("取消闸门幂等测试")
        before = len(server.middleware)
        assert install_tool_cancel_gate(server) is True
        assert install_tool_cancel_gate(server) is False
        assert len(server.middleware) == before + 1
        assert sum(isinstance(item, ToolCancelGateMiddleware) for item in server.middleware) == 1


class _Ctx:
    """``ServerRequestContext`` 的最小替身（闸门只读 ``.method``）。"""

    def __init__(self, method: str = "tools/call") -> None:
        self.method = method


class TestGateBehaviour:
    """闸门本体：无会话透传、异常原样透传、watcher 命中后工具真的被取消。"""

    @staticmethod
    def _run_gate(inner: Any) -> Any:
        from mcp_server.tool_cancel_gate import ToolCancelGateMiddleware

        return asyncio.run(ToolCancelGateMiddleware()(_Ctx(), inner))

    @staticmethod
    def _session(value: str) -> Any:
        """把闸门的会话归属校验（C-07）替身成固定返回值：无身份 / 越权 → 空串。"""

        async def _owned() -> str:
            return value

        return _owned

    def test_passes_through_without_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server import tool_cancel_gate

        seen: list[bool] = []

        async def _inner(_ctx: Any) -> dict[str, Any]:
            seen.append(should_abort())
            return {"ok": True}

        monkeypatch.setattr(tool_cancel_gate, "verified_session_id", self._session(""))
        assert self._run_gate(_inner) == {"ok": True}
        assert seen == [False], "无会话时不该装 token（也起不了 watcher）"

    def test_foreign_session_passes_through_without_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """会话头不属于当前用户（C-07）→ 按无会话透传，不在他人旗标上装 watcher。"""
        from mcp_server import tool_cancel_gate

        seen: list[bool] = []

        async def _inner(_ctx: Any) -> dict[str, Any]:
            seen.append(should_abort())
            return {"ok": True}

        monkeypatch.setattr(tool_cancel_gate, "verified_session_id", self._session(""))
        assert self._run_gate(_inner) == {"ok": True}
        assert seen == [False]

    def test_non_tool_method_passes_through(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server import tool_cancel_gate

        async def _inner(_ctx: Any) -> dict[str, Any]:
            return {"tools": []}

        monkeypatch.setattr(tool_cancel_gate, "verified_session_id", self._session("sess-1"))
        result = asyncio.run(tool_cancel_gate.ToolCancelGateMiddleware()(_Ctx("tools/list"), _inner))
        assert result == {"tools": []}

    def test_tool_exception_is_passed_through_unchanged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """anyio task group 会把异常包成 ExceptionGroup——闸门必须还原成原异常。"""
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_server import tool_cancel_gate

        monkeypatch.setattr(tool_cancel_gate, "verified_session_id", self._session("sess-1"))
        monkeypatch.setattr(tool_cancel_gate, "pending_cancel", lambda _session_id: None)

        async def _inner(_ctx: Any) -> dict[str, Any]:
            raise ToolError("Error executing tool list_cases: boom")

        with pytest.raises(ToolError) as exc_info:
            self._run_gate(_inner)
        assert not isinstance(exc_info.value, BaseExceptionGroup), "异常不能被 anyio 包成 ExceptionGroup"

    def test_watcher_hit_aborts_the_tool(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """旗标命中 → token 置位 → 工具的检查点读到 → consume 掉 → 结束后复位。"""
        from mcp_server import tool_cancel_gate

        cleared: list[str] = []
        monkeypatch.setattr(tool_cancel_gate, "verified_session_id", self._session("sess-1"))
        monkeypatch.setattr(tool_cancel_gate, "POLL_INTERVAL_SECONDS", 0.01)
        monkeypatch.setattr(
            tool_cancel_gate,
            "pending_cancel",
            lambda _session_id: {"tool_call_id": "call-9", "reason": "stop"},
        )
        monkeypatch.setattr(tool_cancel_gate, "clear_cancel", lambda session_id: cleared.append(session_id))

        async def _inner(_ctx: Any) -> dict[str, Any]:
            for _ in range(500):  # 最多等 5s；watcher 首次轮询在 10ms 后
                if should_abort():
                    return {"aborted": True}
                await anyio.sleep(0.01)
            return {"aborted": False}

        assert self._run_gate(_inner) == {"aborted": True}
        assert cleared == ["sess-1"], "命中后必须 consume 掉旗标，否则下一个工具会被误杀"
        assert should_abort() is False, "工具结束后 token 必须复位"
