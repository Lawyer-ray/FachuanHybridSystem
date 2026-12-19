"""案件文件夹扫描 MCP 工具的 ``session_id`` 类型契约。

``start_folder_scan`` 返回的 ``session_id`` 是 UUID 主键文本(``str(session.id)``),
后端两条后续路由的形参也是 ``session_id: UUID``。两个后续工具若把它注成 ``int``,
模型拿到的 UUID 文本在 SDK ``arg_model`` 校验阶段就 int_parsing 失败,「查询状态 /
写入阶段」链路对模型完全不可用;转成整型后端 UUID 路由同样 422。同仓合同侧同名
路径参数(``tools/contracts/folder_scan.py``)用的是 ``str``。

零网络、零数据库、零工具调用:走 SDK 同款 ``func_metadata`` 离线管道。
"""

from __future__ import annotations

import uuid

import pytest
from mcp.server.mcpserver.utilities.func_metadata import func_metadata

from mcp_server.tools.cases.folder_scan import create_scan_stage, get_scan_status

_TOOLS = [get_scan_status, create_scan_stage]
_IDS = ["get_scan_status", "create_scan_stage"]


@pytest.mark.parametrize("fn", _TOOLS, ids=_IDS)
def test_session_id_input_schema_is_string(fn: object) -> None:
    """inputSchema 必须把 session_id 声明成 string(UUID 文本),不能是 integer。"""
    schema = func_metadata(fn).arg_model.model_json_schema()  # type: ignore[arg-type]
    assert schema["properties"]["session_id"]["type"] == "string"


@pytest.mark.parametrize("fn", _TOOLS, ids=_IDS)
def test_session_id_accepts_uuid_text(fn: object) -> None:
    """start_folder_scan 返回的 UUID 文本必须原样通过参数校验。"""
    session_id = str(uuid.uuid4())
    arguments: dict[str, object] = {"case_id": 1, "session_id": session_id}
    if fn is create_scan_stage:
        arguments["items"] = []
    parsed = func_metadata(fn).validate_arguments(arguments)  # type: ignore[arg-type]
    assert parsed["session_id"] == session_id
