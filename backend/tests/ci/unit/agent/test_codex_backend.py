"""``CodexBackend`` —— 控制柄协议参数、capability 与 §3 边界回归。

本文件守两件 R6 实测踩过的事（N-R6-02）：

1. **``turn/steer`` 的字段名是 ``expectedTurnId`` 而不是 ``turnId``**。codex
   app-server 的 ``TurnSteerParams`` 必填 ``{threadId, expectedTurnId, input}``；
   漏了会被 JSON schema 拒为 ``Invalid request: missing field 'expectedTurnId'``
   （Android 真机 R6：``capabilities.steer=True`` 但插话必 500）。
2. **``turn/interrupt`` 的字段仍是 ``{threadId, turnId}``**（与 steer 不同名），
   且 ``capabilities.steer`` 保持 ``True`` —— 两套参数不是同一个 schema，不能
   「顺手统一」。``follow_up`` 复用 ``steer``，走同一路径同一组字段。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends import codex_backend as mod

pytestmark = [pytest.mark.unit]


class _FakeRpc:
    """记下每一次 ``request(method, params)`` 的桩（不碰子进程 / 不连网络）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], float]] = []

    async def request(self, method: str, params: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append((method, params, timeout))
        return {}


def _handle() -> tuple[Any, _FakeRpc]:
    rpc = _FakeRpc()
    state = mod._RunState()
    handle = mod.CodexHandle(
        run_id="run-codex-1",
        thread_id="thread-aaa",
        turn_id="turn-bbb",
        rpc=rpc,  # type: ignore[arg-type]
        state=state,
    )
    return handle, rpc


class TestCodexSteerProtocol:
    @pytest.mark.asyncio
    async def test_steer_sends_expected_turn_id(self) -> None:
        """N-R6-02：``turn/steer`` 必须带 ``expectedTurnId``（不是 ``turnId``），且保留 ``threadId``/``input``。"""
        handle, rpc = _handle()

        assert await handle.steer("先看违约条款") == "queued"

        assert len(rpc.calls) == 1
        method, params, _timeout = rpc.calls[0]
        assert method == "turn/steer"
        assert params == {
            "threadId": "thread-aaa",
            "expectedTurnId": "turn-bbb",
            "input": [{"type": "text", "text": "先看违约条款"}],
        }
        # 旧的错字段名不能同时发（严格 schema 会因未知字段再拒一次）
        assert "turnId" not in params

    @pytest.mark.asyncio
    async def test_follow_up_uses_the_same_steer_path(self) -> None:
        """app-server 没有独立 follow_up 语义：与 steer 同路径，同一组协议字段。"""
        handle, rpc = _handle()

        assert await handle.follow_up("干完再跑这条") == "queued"

        assert len(rpc.calls) == 1
        method, params, _ = rpc.calls[0]
        assert method == "turn/steer"
        assert params["expectedTurnId"] == "turn-bbb"
        assert params["input"] == [{"type": "text", "text": "干完再跑这条"}]

    @pytest.mark.asyncio
    async def test_abort_still_uses_turn_id_for_turn_interrupt(self) -> None:
        """``TurnInterruptParams`` 是 ``{threadId, turnId}``（没有 ``expectedTurnId``）——别跟着 steer 改。"""
        handle, rpc = _handle()

        assert await handle.abort() is True

        method, params, _ = rpc.calls[0]
        assert method == "turn/interrupt"
        assert params == {"threadId": "thread-aaa", "turnId": "turn-bbb"}


class TestCodexCapabilities:
    def test_steer_capability_stays_true_after_protocol_fix(self) -> None:
        """参数已按协议修好 → 不降级 ``capabilities.steer``（前端继续显示插话按钮）。"""
        backend = mod.CodexBackend()
        assert backend.capabilities.steer is True

    def test_approval_capability_tracks_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``capabilities.approval`` 与开关同源（第一版硬编码 True 的回归守卫）。"""
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        assert mod.CodexBackend().capabilities.approval is False
        monkeypatch.setenv(mod.APPROVAL_ENV, "1")
        assert mod.CodexBackend().capabilities.approval is True


class TestCodexToolNameNormalization:
    def test_normalize_tool_name(self) -> None:
        assert mod.normalize_tool_name({"server": "fachuan", "tool": "delete_case"}) == (
            "delete_case",
            "mcp__fachuan__delete_case",
        )
        assert mod.normalize_tool_name({"server": "other", "tool": "x"}) == ("x", "other__x")
        assert mod.normalize_tool_name({}) == ("", "")

    def test_error_from_rpc_classification(self) -> None:
        from apps.agent.backends.base import BackendErrorKind

        assert mod._error_from_rpc("turn/steer", {"message": "401 unauthorized"}).kind == BackendErrorKind.AUTH
        assert mod._error_from_rpc("turn/steer", {"message": "429 rate"}).kind == BackendErrorKind.RATE_LIMITED
        assert (
            mod._error_from_rpc("turn/steer", {"message": "context token limit"}).kind
            == BackendErrorKind.CONTEXT_OVERFLOW
        )
        unknown = mod._error_from_rpc("turn/steer", {"message": "boom"})
        assert unknown.kind == BackendErrorKind.UNKNOWN
        # 报错消息保留 method（便于日志定位是哪一步）
        assert "turn/steer" in unknown.message

    def test_session_dir_isolated_per_session(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(mod.HOME_ENV, str(tmp_path))
        a = mod.session_dir("sess-a")
        b = mod.session_dir("sess-b")
        assert a != b
        assert (a / "home").is_dir() and (b / "work").is_dir()

    def test_resolve_bin_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(mod.BIN_ENV, "fachuan-codex-fake-bin")
        assert mod.resolve_bin() == "fachuan-codex-fake-bin"

    def test_unsupported_run_options_rejected(self) -> None:
        from apps.agent.backends.base import BackendError

        ctx = SimpleNamespace(system_prompt="你是助手", max_turns=None)
        with pytest.raises(BackendError):
            mod._reject_unsupported_run_options(ctx)  # type: ignore[arg-type]
