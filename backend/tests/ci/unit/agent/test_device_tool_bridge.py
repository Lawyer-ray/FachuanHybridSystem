"""MAC-15 端侧受控 Local MCP 桥：SSE 契约 + 回执端点 + 白名单/归属/截断。

全部离线（无 DB、无 Redis）：测的是契约、fail-closed 边界与等待者语义，不是
Redis 或 ORM 实现。归属校验复用 ``ui_api`` 同口径的进程内映射，并在无共享缓存
时也一样拒绝凭空编的 ``call_id``。
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from apps.agent.api import device_tool_api
from apps.agent.sse_types import EVENT_MODELS, AgentStreamEvent, DeviceToolCallEvent, generate_ts

#: 端侧编译期白名单三类工具（与 ``LocalDeviceTool`` 枚举逐字一致）。
_WHITELIST = (
    "local_folder_list_and_grep",
    "local_vision_ocr_extract",
    "local_docx_export_with_template",
)


@pytest.fixture(autouse=True)
def _clean_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    """每个用例独立的等待表与归属表，且关掉共享缓存（用例按需开）。"""
    device_tool_api._FUTURES.clear()
    device_tool_api._DISPATCH_SESSIONS.clear()
    monkeypatch.setattr(device_tool_api, "redis_cache_enabled", lambda: False)
    yield
    device_tool_api._FUTURES.clear()
    device_tool_api._DISPATCH_SESSIONS.clear()


def _user(user_id: int = 7) -> Any:
    return SimpleNamespace(pk=user_id)


def _make_result(**kwargs: Any) -> device_tool_api.DeviceToolResultIn:
    """构造合法回执（默认填齐必填项），各用例只覆盖自己关心的一两个字段。"""
    fields: dict[str, Any] = {"tool_name": "local_folder_list_and_grep", "status": "ok", "output": "示例结果"}
    fields.update(kwargs)
    return device_tool_api.DeviceToolResultIn(**fields)


async def _owned_session(*, session_id: str, user_id: int | None) -> Any:
    return SimpleNamespace(session_id=session_id, user_id=user_id)


# ── SSE 契约 ────────────────────────────────────────────────────


def test_device_tool_call_event_serializes_and_union_discriminates() -> None:
    """新事件必须带 type/字段、属于联合类型，并且继承 _RunScoped（agent/run_id）。"""
    event = DeviceToolCallEvent(
        type="device_tool_call",
        call_id="call-1",
        tool_name="local_folder_list_and_grep",
        tool_args={"subpath": "尽调材料", "keyword": "股权"},
        run_id="s-1:pi:1",
        agent="pi",
    )
    dumped = event.model_dump()
    assert dumped["type"] == "device_tool_call"
    assert dumped["call_id"] == "call-1"
    assert dumped["tool_name"] == "local_folder_list_and_grep"
    assert dumped["tool_args"] == {"subpath": "尽调材料", "keyword": "股权"}
    assert dumped["requires_approval"] is True
    assert dumped["agent"] == "pi"
    assert dumped["run_id"] == "s-1:pi:1"

    parsed = TypeAdapter(AgentStreamEvent).validate_python(dumped)
    assert isinstance(parsed, DeviceToolCallEvent)
    assert parsed.call_id == "call-1"

    assert DeviceToolCallEvent in EVENT_MODELS
    ts = generate_ts()
    assert "type: 'device_tool_call'" in ts
    assert "requires_approval?: boolean" in ts


def test_device_tool_call_requires_approval_defaults_true_and_rejects_missing_args() -> None:
    """缺省 requires_approval=true（客户端强制确认）；tool_args 是必填对象。"""
    event = DeviceToolCallEvent(
        type="device_tool_call",
        call_id="call-2",
        tool_name="local_vision_ocr_extract",
        tool_args={"path": "扫描件/合同.pdf", "page": 1},
    )
    assert event.requires_approval is True
    assert event.agent == ""
    with pytest.raises(ValidationError):
        DeviceToolCallEvent(type="device_tool_call", call_id="call-3", tool_name="local_vision_ocr_extract")


# ── 白名单与截断 ────────────────────────────────────────────────


def test_device_tool_result_accepts_only_whitelisted_tool_names_and_status() -> None:
    """白名单外的 tool_name / 非法 status 一律在契约层 422，不转发给等待方。"""
    for tool_name in _WHITELIST:
        payload = _make_result(tool_name=tool_name)
        assert payload.tool_name == tool_name

    with pytest.raises(ValidationError):
        _make_result(tool_name="local_shell_exec")
    with pytest.raises(ValidationError):
        _make_result(tool_name="local_folder_list_and_grep", status="running")
    with pytest.raises(ValidationError):
        _make_result(tool_name="local_folder_list_and_grep", call_id="bad id!")


def test_device_tool_output_is_scrubbed_and_truncated_server_side() -> None:
    """服务端复检不可信输出：去控制字符、脱敏并截断到上限（含标记），结构化超限降级为字符串。"""
    huge = "示例内容" * 2000
    payload = _make_result(output=huge)
    assert isinstance(payload.output, str)
    assert len(payload.output) == device_tool_api.MAX_OUTPUT_CHARS
    assert payload.output.endswith(device_tool_api.TRUNCATION_MARKER)
    assert payload.output.startswith("示例内容")

    cleaned = _make_result(output="目录\x07结果\n合同.docx")
    assert cleaned.output == "目录结果\n合同.docx"

    huge_dict = {"items": ["示例甲公司" * 1000]}
    structured = _make_result(output=huge_dict)
    assert isinstance(structured.output, str), "超限的结构化输出降级为截断后的 JSON 字符串"
    assert len(structured.output) <= device_tool_api.MAX_OUTPUT_CHARS
    assert structured.output.endswith(device_tool_api.TRUNCATION_MARKER)

    small = _make_result(output={"files": 1})
    assert small.output == {"files": 1}


# ── 回执端点 ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_submit_result_wakes_waiter_with_normalized_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """端到端：登记等待者 → POST 回执 → 唤醒等待方并拿到原样字段（输出已清洗截断）。"""
    monkeypatch.setattr(device_tool_api, "_current_user", lambda _request: _user(7))
    monkeypatch.setattr(device_tool_api, "get_session", _owned_session)

    call_id = uuid.uuid4().hex
    await device_tool_api.register_device_tool_call(call_id, "sess-device-1")
    waiting = asyncio.create_task(device_tool_api.wait_device_tool_result(call_id, 1.0))

    payload = _make_result(
        call_id=call_id,
        tool_name="local_vision_ocr_extract",
        status="ok",
        output="第 1 页\x07 示例甲公司",
        duration_ms=37,
    )
    result = await device_tool_api.submit_device_tool_result(object(), call_id, payload)

    assert result == {"accepted": True, "success": True, "note": ""}
    received = await asyncio.wait_for(waiting, 1.0)
    assert received == {
        "call_id": call_id,
        "tool_name": "local_vision_ocr_extract",
        "status": "ok",
        "output": "第 1 页 示例甲公司",
        "duration_ms": 37,
    }


@pytest.mark.asyncio
async def test_resolve_is_idempotent_and_keeps_first_result() -> None:
    """重复回执（前端网络重试）不覆盖第一次结果，第二次返回 success=false。"""
    call_id = uuid.uuid4().hex
    await device_tool_api.register_device_tool_call(call_id, "sess-device-1")
    first = {"call_id": call_id, "status": "ok", "output": "第一次"}
    second = {"call_id": call_id, "status": "denied", "output": "第二次"}

    assert await device_tool_api.resolve_device_tool_result(call_id, first) is True
    assert await device_tool_api.resolve_device_tool_result(call_id, second) is False
    assert await device_tool_api.wait_device_tool_result(call_id, 0.2) == first


@pytest.mark.asyncio
async def test_unknown_call_id_is_rejected_without_shared_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """无 Redis 时凭空编的 call_id 不得放行（A-14 同口径 fail-closed）。"""
    monkeypatch.setattr(device_tool_api, "_current_user", lambda _request: _user(7))
    payload = _make_result()

    result = await device_tool_api.submit_device_tool_result(object(), uuid.uuid4().hex, payload)

    assert result["accepted"] is False
    assert result["success"] is False
    assert "归属" in result["error"]


@pytest.mark.asyncio
async def test_result_for_other_users_session_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """旧归属映射命中但会话不属于当前用户（get_session 按 user_id 查无）→ 拒绝。"""
    monkeypatch.setattr(device_tool_api, "_current_user", lambda _request: _user(9))
    device_tool_api.mark_dispatch_session("call-owned-by-7", "sess-owned-by-7")

    async def _no_session(*, session_id: str, user_id: int | None) -> None:
        return None

    monkeypatch.setattr(device_tool_api, "get_session", _no_session)
    result = await device_tool_api.submit_device_tool_result(object(), "call-owned-by-7", _make_result())

    assert result["accepted"] is False
    assert result["success"] is False
    assert "无权" in result["error"]


@pytest.mark.asyncio
async def test_unauthenticated_and_mismatched_call_id_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """未登录与 path/body call_id 不一致都直接拒收，不触碰等待表。"""
    monkeypatch.setattr(device_tool_api, "_current_user", lambda _request: None)
    unauth = await device_tool_api.submit_device_tool_result(object(), "call-any", _make_result())
    assert unauth["accepted"] is False
    assert "未登录" in unauth["error"]

    monkeypatch.setattr(device_tool_api, "_current_user", lambda _request: _user(7))
    mismatch = await device_tool_api.submit_device_tool_result(
        object(), "call-path", _make_result(call_id="call-other")
    )
    assert mismatch["accepted"] is False
    assert "不一致" in mismatch["error"]


@pytest.mark.asyncio
async def test_timeout_returns_none_and_late_result_reports_not_delivered(monkeypatch: pytest.MonkeyPatch) -> None:
    """等待窗口到：不抛异常返回 None；迟到的回执 accepted=true / success=false（有 note）。"""
    monkeypatch.setattr(device_tool_api, "_current_user", lambda _request: _user(7))
    monkeypatch.setattr(device_tool_api, "get_session", _owned_session)

    call_id = uuid.uuid4().hex
    await device_tool_api.register_device_tool_call(call_id, "sess-device-1")
    assert await device_tool_api.wait_device_tool_result(call_id, 0.05) is None

    late = await device_tool_api.submit_device_tool_result(object(), call_id, _make_result(output="迟到结果"))
    assert late["accepted"] is True
    assert late["success"] is False
    assert "超时" in late["note"]
