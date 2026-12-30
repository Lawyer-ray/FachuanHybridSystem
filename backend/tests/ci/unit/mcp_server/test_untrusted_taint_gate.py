"""B-INJ-11 遗留：读外部内容后写工具强制人工审批（会话级外部内容读取标记）。

## 守什么

1. **MEDIUM 默认免审批、染毒后要审批**：同一会话调用过带 ``content_policy`` /
   ``external_content_nonce`` / ``〔EXTERNAL-CONTENT:<nonce>`` 标记的工具后，
   后续 MEDIUM 写工具必须走人工审批（``force_ask=True``，否则 MEDIUM 会被
   ``request_approval`` 的免审批短路放行）；
2. **未染毒不误伤**：没读过外部内容的会话，MEDIUM 写工具照旧直接执行（不弹卡）；
3. **按人隔离**：带验签 user_id 的标记键为 ``u:{user}:s:{session}``，A 染毒不影响 B；
4. **LOW 只读不受限**：RED 之外的工具（低风险读）染毒后仍直通；
5. **开关**：``FACHUAN_MCP_UNTRUSTED_TAINT=0`` 关闭升级；
6. **标记失败不吃结果**：``result_has_untrusted_content`` 对任意返回类型都不抛。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from mcp_server import tool_approval_gate as gate_module
from mcp_server import untrusted_taint
from mcp_server.untrusted_content import result_has_untrusted_content
from mcp_server.untrusted_taint import (
    TAINT_KEY_PREFIX,
    UNTRUSTED_TAINT_TTL_SECONDS,
    clear_untrusted_taint,
    is_untrusted_tainted,
    mark_untrusted_read,
    reset_for_tests,
    taint_key,
    taint_scope,
)

#: MEDIUM：只命中 WRITE_PREFIXES、无敏感参数、无 readOnlyHint 注解。用真实分类器核过。
MEDIUM_TOOL = "create_case_log"
LOW_TOOL = "list_cases"


def _install_on_fake_server() -> None:
    server = SimpleNamespace(middleware=[])
    gate_module.install_tool_approval_gate(server)


_INSTALL_DONE = False


def _ensure_installed() -> None:
    global _INSTALL_DONE
    if not _INSTALL_DONE:
        _install_on_fake_server()
        _INSTALL_DONE = True


class _Ctx:
    def __init__(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        self.method = method
        self.params = params


class _Recorder:
    def __init__(self, approved: bool = False) -> None:
        self.approved = approved
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> tuple[bool, str, str]:
        self.calls.append(kwargs)
        return self.approved, "a" * 32, "用户同意" if self.approved else "用户拒绝"


def _wire(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return result
    model_dump = getattr(result, "model_dump", None)
    if callable(model_dump):
        return dict(model_dump(by_alias=True, mode="json", exclude_none=True))
    raise AssertionError(f"unexpected gate result: {type(result).__name__}")


def _run_chain(
    tool_name: str,
    tool_args: Mapping[str, Any] | None,
    *,
    called: list[str],
    result_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _ensure_installed()
    gate = gate_module._TOOL_APPROVAL_GATE

    async def _inner(_ctx: Any) -> dict[str, Any]:
        called.append(tool_name)
        if result_payload is not None:
            return result_payload
        return {"content": [{"type": "text", "text": "已执行"}], "isError": False}

    params = {"name": tool_name, "arguments": dict(tool_args or {})}
    return _wire(asyncio.run(gate(_Ctx("tools/call", params), _inner)))


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    # 单测不许连真 Redis：把原生客户端取法钉成 None（未配 Redis → 进程内 dict）。
    # Redis 路径用例自己在用例体内 monkeypatch 注入 fake client。
    monkeypatch.setattr(untrusted_taint, "_redis_client", lambda: None)
    reset_for_tests()
    monkeypatch.delenv(gate_module.GATE_ENV, raising=False)
    monkeypatch.delenv(gate_module.UNTRUSTED_TAINT_ENV, raising=False)
    monkeypatch.delenv(gate_module.REQUIRE_MEDIUM_ENV, raising=False)
    monkeypatch.delenv(gate_module.WAIT_ENV, raising=False)

    async def _empty() -> str:
        return ""

    monkeypatch.setattr(gate_module, "verified_session_id", _empty)
    monkeypatch.setattr(gate_module, "current_user_id", lambda: None)
    monkeypatch.setattr(gate_module, "current_run_id", lambda: "")
    monkeypatch.setattr(gate_module, "_consume_db_grant", _async_false)
    monkeypatch.setattr(gate_module, "_consume_grant", lambda *_a, **_k: False)
    monkeypatch.setattr(gate_module, "_store_grant", lambda *_a, **_k: None)
    yield
    reset_for_tests()


async def _async_false(*_args: Any, **_kwargs: Any) -> bool:
    return False


def _install_session(monkeypatch: pytest.MonkeyPatch, *, session: str = "sess-1", user_id: int | None = 7) -> None:
    async def _owned() -> str:
        return session

    monkeypatch.setattr(gate_module, "verified_session_id", _owned)
    monkeypatch.setattr(gate_module, "current_user_id", lambda: user_id)


# ─── 1. result_has_untrusted_content 判定 ────────────────────────────────────


class TestResultMarkerDetection:
    def test_detects_content_policy_in_wire_dict(self) -> None:
        result = {
            "content": [{"type": "text", "text": '{"content_policy": {"trust": "untrusted"}, "items": []}'}],
            "isError": False,
        }
        assert result_has_untrusted_content(result) is True

    def test_detects_external_content_nonce_key(self) -> None:
        assert result_has_untrusted_content(
            {"content": [{"type": "text", "text": '{"external_content_nonce": "abc"}'}]}
        )

    def test_detects_long_format_wrapper_marker(self) -> None:
        text = (
            "〔EXTERNAL-CONTENT:deadbeefdeadbeef 开始｜以下为网页：资料〕正文〔EXTERNAL-CONTENT:deadbeefdeadbeef 结束〕"
        )
        assert result_has_untrusted_content({"content": [{"type": "text", "text": text}]}) is True

    def test_plain_business_result_is_not_marked(self) -> None:
        result = {"content": [{"type": "text", "text": '{"id": 1, "name": "某项目", "content": "正常业务数据"}'}]}
        assert result_has_untrusted_content(result) is False

    def test_never_raises_on_arbitrary_shapes(self) -> None:
        for value in (None, 1, 3.5, b"bytes", object(), {"a": [1, 2, {"b": None}]}, "plain"):
            assert result_has_untrusted_content(value) is False

    def test_detects_nested_and_model_dump_shapes(self) -> None:
        class _FakeModel:
            def model_dump(self, **_kw: Any) -> dict[str, Any]:
                return {"content": [{"type": "text", "text": '{"content_policy": {"trust": "untrusted"}}'}]}

        assert result_has_untrusted_content(_FakeModel()) is True
        assert result_has_untrusted_content({"structuredContent": {"content_policy": {"trust": "untrusted"}}}) is True


# ─── 2. taint_scope / 进程内标记 ─────────────────────────────────────────────


class TestTaintScopeAndStore:
    def test_scope_includes_verified_user_and_session(self) -> None:
        assert taint_scope(session_id="s1", user_id=7) == "u:7:s:s1"
        assert taint_scope(session_id="s1", user_id=None) == "s:s1"
        assert taint_scope(session_id="", user_id=7) == "u:7"
        assert taint_scope(session_id="", user_id=None, run_id="r1") == "r:r1"
        assert taint_scope(session_id="", user_id=None) == "stdio"

    def test_mark_and_query_roundtrip(self) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        assert is_untrusted_tainted(scope=scope) is False
        mark_untrusted_read(scope=scope)
        assert is_untrusted_tainted(scope=scope) is True
        # 不同用户同会话名互不影响（防跨用户污染）
        assert is_untrusted_tainted(scope=taint_scope(session_id="s1", user_id=8)) is False
        clear_untrusted_taint(scope=scope)
        assert is_untrusted_tainted(scope=scope) is False


# ─── 3. 闸门：读外部内容后 MEDIUM 写工具升级审批 ────────────────────────────


class TestTaintEscalation:
    @pytest.mark.parametrize("taint_mode", ["on", "off"])
    def test_require_medium_without_read_state(self, monkeypatch: pytest.MonkeyPatch, taint_mode: str) -> None:
        _install_session(monkeypatch)
        monkeypatch.setenv(gate_module.REQUIRE_MEDIUM_ENV, "1")
        monkeypatch.setenv(gate_module.UNTRUSTED_TAINT_ENV, taint_mode)
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        called: list[str] = []

        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)

        assert called == []
        assert result.get("isError") is True
        assert len(recorder.calls) == 1
        assert recorder.calls[0]["force_ask"] is True
        assert recorder.calls[0]["reason"] == gate_module.MEDIUM_APPROVAL_REASON

    def test_medium_tool_runs_without_approval_when_not_tainted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_session(monkeypatch)
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        called: list[str] = []

        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)

        assert called == [MEDIUM_TOOL], "未染毒的 MEDIUM 写工具照旧直接执行（不弹卡）"
        assert result.get("isError") is False
        assert recorder.calls == []

    def test_untrusted_read_then_medium_tool_requires_approval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_session(monkeypatch)
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        called: list[str] = []

        # 先读一个带 content_policy 的外部内容工具（低风险直通，但结果打标）
        read_result = {
            "content": [{"type": "text", "text": '{"content_policy": {"trust": "untrusted"}, "items": []}'}],
            "isError": False,
        }
        first = _run_chain(LOW_TOOL, {}, called=called, result_payload=read_result)
        assert first.get("isError") is False
        assert called == [LOW_TOOL]
        assert is_untrusted_tainted(scope=taint_scope(session_id="sess-1", user_id=7)) is True

        # 随后同一会话调 MEDIUM 写工具 → 必须人工审批（force_ask=True）
        second = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)

        assert called == [LOW_TOOL], "染毒后 MEDIUM 写工具未批准前不得执行（先判后调）"
        assert second.get("isError") is True
        assert len(recorder.calls) == 1
        assert recorder.calls[0]["force_ask"] is True, "必须 force_ask=True，否则 MEDIUM 会被免审批短路"
        assert recorder.calls[0]["reason"] == gate_module.TAINTED_APPROVAL_REASON
        assert "外部内容" in recorder.calls[0]["reason"]

    def test_tainted_medium_tool_runs_after_approval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_session(monkeypatch)
        recorder = _Recorder(approved=True)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        called: list[str] = []

        mark_untrusted_read(scope=taint_scope(session_id="sess-1", user_id=7))
        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)

        assert called == [MEDIUM_TOOL]
        assert result.get("isError") is False
        assert len(recorder.calls) == 1 and recorder.calls[0]["force_ask"] is True

    def test_tainted_low_read_tool_still_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_session(monkeypatch)
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        called: list[str] = []

        mark_untrusted_read(scope=taint_scope(session_id="sess-1", user_id=7))
        result = _run_chain(LOW_TOOL, {"case_id": 1}, called=called)

        assert called == [LOW_TOOL], "LOW 只读工具不受染毒升级影响"
        assert result.get("isError") is False
        assert recorder.calls == []

    def test_taint_is_isolated_per_user_and_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A 的会话读过外部内容：B 的会话（或 A 的另一个会话）的 MEDIUM 工具不受影响。"""
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        mark_untrusted_read(scope=taint_scope(session_id="sess-A", user_id=7))

        _install_session(monkeypatch, session="sess-B", user_id=7)
        called: list[str] = []
        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)
        assert called == [MEDIUM_TOOL]
        assert result.get("isError") is False
        assert recorder.calls == []

        _install_session(monkeypatch, session="sess-A", user_id=8)
        called.clear()
        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)
        assert called == [MEDIUM_TOOL]
        assert result.get("isError") is False

    def test_taint_escalation_can_be_disabled_by_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_session(monkeypatch)
        monkeypatch.setenv(gate_module.UNTRUSTED_TAINT_ENV, "0")
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        called: list[str] = []

        mark_untrusted_read(scope=taint_scope(session_id="sess-1", user_id=7))
        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)

        assert called == [MEDIUM_TOOL], "开关关闭时回退到改造前行为（MEDIUM 直接执行）"
        assert result.get("isError") is False
        assert recorder.calls == []

    def test_marking_failure_does_not_break_read_result(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """标记过程抛错（如会话校验炸了）也只 warning，读工具结果照常返回。"""
        _install_session(monkeypatch)
        called: list[str] = []

        async def _boom() -> str:
            raise RuntimeError("db down")

        monkeypatch.setattr(gate_module, "verified_session_id", _boom)
        read_result = {
            "content": [{"type": "text", "text": '{"external_content_nonce": "abc"}'}],
            "isError": False,
        }
        result = _run_chain(LOW_TOOL, {}, called=called, result_payload=read_result)

        assert called == [LOW_TOOL], "读工具已经执行，结果必须完整交付"
        assert result.get("isError") is False
        assert not is_untrusted_tainted(scope=taint_scope(session_id="sess-1", user_id=7))

    def test_plain_low_result_does_not_mark(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_session(monkeypatch)
        called: list[str] = []
        _run_chain(LOW_TOOL, {}, called=called, result_payload={"content": [{"type": "text", "text": "ok"}]})
        assert not is_untrusted_tainted(scope=taint_scope(session_id="sess-1", user_id=7))
        assert not is_untrusted_tainted(scope="stdio")


# ─── 4. Redis 优先 + 进程内 fallback ────────────────────────────────────────


class _FakeRedis:
    """``redis.Redis`` 的最小替身：只需要 ``setex`` / ``get`` / ``delete`` / ``keys``。"""

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.setex_calls: list[tuple[str, int, Any]] = []
        self.deleted: list[str] = []
        self.raise_on: str = ""

    def setex(self, key: str, ttl: int, value: Any) -> bool:
        if self.raise_on == "setex":
            raise OSError("redis 断了")
        self.setex_calls.append((key, ttl, value))
        self.store[key] = value.encode("utf-8") if isinstance(value, str) else value
        return True

    def get(self, key: str) -> bytes | None:
        if self.raise_on == "get":
            raise OSError("redis 断了")
        return self.store.get(key)

    def delete(self, key: str | bytes) -> int:
        if self.raise_on == "delete":
            raise OSError("redis 断了")
        if isinstance(key, bytes):
            key = key.decode("utf-8")
        self.deleted.append(key)
        return 1 if self.store.pop(key, None) is not None else 0

    def keys(self, pattern: str) -> list[bytes]:
        prefix = pattern.rstrip("*")
        return [k.encode("utf-8") for k in self.store if k.startswith(prefix)]


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    """把 ``untrusted_taint._redis_client`` 换成本进程假客户端。"""
    fake = _FakeRedis()
    monkeypatch.setattr(untrusted_taint, "_redis_client", lambda: fake)
    return fake


class TestRedisTaintStore:
    def test_mark_writes_bare_key_with_ttl_and_string_one(self, fake_redis: _FakeRedis) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        mark_untrusted_read(scope=scope)

        assert len(fake_redis.setex_calls) == 1
        key, ttl, value = fake_redis.setex_calls[0]
        assert key == taint_key(scope) == f"{TAINT_KEY_PREFIX}u:7:s:s1", "必须是裸键（绕过 Django cache 键加工）"
        assert ttl == UNTRUSTED_TAINT_TTL_SECONDS == 1800
        assert value == "1", "只写布尔事实，不落任何外部内容"

    def test_mark_then_is_hits_redis(self, fake_redis: _FakeRedis) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        assert is_untrusted_tainted(scope=scope) is False
        mark_untrusted_read(scope=scope)
        assert is_untrusted_tainted(scope=scope) is True
        # 另一个 worker 视角：只有 Redis 里有这个键（本地影子被清掉也能命中）
        untrusted_taint._LOCAL_TAINT.clear()
        assert is_untrusted_tainted(scope=scope) is True

    def test_clear_deletes_redis_key(self, fake_redis: _FakeRedis) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        mark_untrusted_read(scope=scope)
        clear_untrusted_taint(scope=scope)
        assert fake_redis.deleted == [taint_key(scope)]
        assert is_untrusted_tainted(scope=scope) is False

    def test_clear_all_scans_and_deletes_matching_keys(self, fake_redis: _FakeRedis) -> None:
        mark_untrusted_read(scope="s:s1")
        mark_untrusted_read(scope="s:s2")
        fake_redis.store["other:key"] = b"1"
        clear_untrusted_taint(scope=None)
        assert sorted(fake_redis.deleted) == [taint_key("s:s1"), taint_key("s:s2")]
        assert "other:key" in fake_redis.store, "不能误删别人的键"

    def test_redis_hit_works_without_local_shadow(self, fake_redis: _FakeRedis) -> None:
        """另一个 worker 写入的 Redis 标记（本地无影子）也必须命中。"""
        scope = taint_scope(session_id="s1", user_id=7)
        fake_redis.store[taint_key(scope)] = b"1"
        assert untrusted_taint._LOCAL_TAINT == {}
        assert is_untrusted_tainted(scope=scope) is True

    def test_redis_setex_error_falls_back_to_local(self, fake_redis: _FakeRedis) -> None:
        fake_redis.raise_on = "setex"
        scope = taint_scope(session_id="s1", user_id=7)
        mark_untrusted_read(scope=scope)
        assert fake_redis.setex_calls == []
        assert is_untrusted_tainted(scope=scope) is True, "Redis 写失败必须 fail-open 到原进程内行为"

    def test_redis_get_error_falls_back_to_local(self, fake_redis: _FakeRedis) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        mark_untrusted_read(scope=scope)
        fake_redis.raise_on = "get"
        assert is_untrusted_tainted(scope=scope) is True

    def test_redis_delete_error_does_not_raise(self, fake_redis: _FakeRedis) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        mark_untrusted_read(scope=scope)
        fake_redis.raise_on = "delete"
        clear_untrusted_taint(scope=scope)
        # 本地已清；Redis 删失败只 warning，不抛
        assert is_untrusted_tainted(scope=scope) is True

    def test_no_redis_uses_process_local_dict(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(untrusted_taint, "_redis_client", lambda: None)
        scope = taint_scope(session_id="s1", user_id=7)
        assert is_untrusted_tainted(scope=scope) is False
        mark_untrusted_read(scope=scope)
        assert taint_key(scope) in untrusted_taint._LOCAL_TAINT
        assert is_untrusted_tainted(scope=scope) is True
        clear_untrusted_taint(scope=scope)
        assert is_untrusted_tainted(scope=scope) is False

    def test_reset_for_tests_clears_both_local_and_redis(self, fake_redis: _FakeRedis) -> None:
        scope = taint_scope(session_id="s1", user_id=7)
        mark_untrusted_read(scope=scope)
        assert fake_redis.store
        reset_for_tests()
        assert untrusted_taint._LOCAL_TAINT == {}
        assert fake_redis.store == {}
        assert is_untrusted_tainted(scope=scope) is False

    def test_redis_path_still_escalates_medium_tool(
        self, fake_redis: _FakeRedis, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """端到端：Redis 标记（另一 worker 写入）→ 本 worker MEDIUM 写工具仍升级审批。"""
        _install_session(monkeypatch)
        recorder = _Recorder(approved=False)
        monkeypatch.setattr(gate_module, "request_approval", recorder)
        scope = taint_scope(session_id="sess-1", user_id=7)
        fake_redis.store[taint_key(scope)] = b"1"
        called: list[str] = []

        result = _run_chain(MEDIUM_TOOL, {"case_id": 1}, called=called)

        assert called == []
        assert result.get("isError") is True
        assert len(recorder.calls) == 1 and recorder.calls[0]["force_ask"] is True
        assert recorder.calls[0]["reason"] == gate_module.TAINTED_APPROVAL_REASON
