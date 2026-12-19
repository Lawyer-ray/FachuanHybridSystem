"""chat_records MCP 工具的 ID 形参必须是 UUID 字符串（对齐 Django UUIDField 主键）。

2026-12-19 审计 b-0307-f2：``ChatRecordRecording`` / ``ChatRecordScreenshot`` 主键是
``UUIDField``，``list_recordings`` / ``list_screenshots`` 返回给模型的 id 只有 UUID 字符串
形态；后端路由按 ``str`` 收 ID，``ScreenshotReorderIn.screenshot_ids`` 也是 ``list[str]``。
工具形参写成 ``int`` / ``list[int]`` 时模型拿到的 UUID 塞不进去、reorder 传整型必 422。
这些 ID 还会直接拼进 REST 路径（httpx 会折叠 ``..`` 段），故须与同文件 ``task_id``
一样按 UUID 白名单收敛。
"""

from __future__ import annotations

from typing import Any

import pytest
from mcp.server.mcpserver.utilities.func_metadata import func_metadata
from pydantic import ValidationError

from mcp_server.tools.chat_records import chat_records as cr

#: 占位 UUID，不含任何真实业务数据。
_UUID = "00000000-0000-4000-8000-000000000001"

_SINGLE_ID_TOOLS = [
    (cr.get_recording, "recording_id"),
    (cr.update_recording, "recording_id"),
    (cr.delete_recording, "recording_id"),
    (cr.extract_recording, "recording_id"),
    (cr.cancel_extract_recording, "recording_id"),
    (cr.reset_extract_recording, "recording_id"),
    (cr.update_screenshot, "screenshot_id"),
]


@pytest.mark.parametrize(("tool", "param"), _SINGLE_ID_TOOLS)
def test_single_id_tool_declares_uuid_string(tool: Any, param: str) -> None:
    """SDK 同款管道（func_metadata）生成的 inputSchema 是 string，且接受 UUID。"""
    arg_model = func_metadata(tool).arg_model
    assert arg_model.model_json_schema()["properties"][param]["type"] == "string"
    assert getattr(arg_model.model_validate({param: _UUID}), param) == _UUID


def test_reorder_screenshots_declares_uuid_string_list() -> None:
    """``screenshot_ids`` 是 ``list[str]``，对得上后端 ``ScreenshotReorderIn``。"""
    arg_model = func_metadata(cr.reorder_screenshots).arg_model
    assert arg_model.model_json_schema()["properties"]["screenshot_ids"]["items"]["type"] == "string"
    assert arg_model.model_validate({"project_id": 1, "screenshot_ids": [_UUID]}).screenshot_ids == [_UUID]


def test_tools_reject_non_uuid_id_before_building_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """非法 ID 不得拼进 REST 路径：白名单先抛 ``ValueError``，上游一次都不发。"""
    called: list[str] = []

    class _StubClient:
        def get(self, path: str) -> dict[str, Any]:
            called.append(path)
            return {"ok": True}

        def post(self, path: str, json: Any = None) -> dict[str, Any]:
            called.append(path)
            return {"ok": True}

        def patch(self, path: str, json: Any = None) -> dict[str, Any]:
            called.append(path)
            return {"ok": True}

    monkeypatch.setattr(cr, "client", _StubClient())
    for call in (
        lambda: cr.get_recording("../../export-types"),
        lambda: cr.update_screenshot("../x"),
        lambda: cr.reorder_screenshots(1, [_UUID, "../x"]),
    ):
        with pytest.raises(ValueError):
            call()
    assert called == []
    assert cr.get_recording(_UUID) == {"ok": True}
    assert called == [f"/chat-records/recordings/{_UUID}"]


def test_backend_reorder_schema_takes_uuid_strings() -> None:
    """后端契约对照：``ScreenshotReorderIn.screenshot_ids`` 收 UUID 字符串、拒整型。"""
    from apps.chat_records.schemas import ScreenshotReorderIn

    assert ScreenshotReorderIn.model_validate({"screenshot_ids": [_UUID]}).screenshot_ids == [_UUID]
    with pytest.raises(ValidationError):
        ScreenshotReorderIn.model_validate({"screenshot_ids": [1]})
