"""审批注解表加载：重入保护、事件循环内读取、失败不缓存（N-R9-02）。

背景：Django 进程首次调用 ``classify_risk`` 时若恰在事件循环内，``_annotation_table``
懒加载会 ``from mcp_server.server import mcp``；而 ``server.py`` 在模块执行期每个
``_t(fn)`` 都调 ``_tool_annotations`` → ``classify_risk`` → 重新进入
``_annotation_table``。此时 ``ToolManager`` 还是空表，旧路径抛
``RuntimeError("事件循环内且 ToolManager 注册表为空…")`` 并打 WARNING，首次审批
退回纯名字判定（插件自报 ``MCP_TOOL_RISK`` 被无视）。

本文件钉住修法后的语义：
1. ``mcp_server.server`` 导入期间（``__spec__._initializing`` 为真）重入调用
   静默返回空表，不抛、不告警、不缓存；
2. 导入完成后（含事件循环内）能正常加载注解表并缓存，后续不再重读；
3. 加载失败仍返回空表、**绝不缓存**，下次调用会重试；
4. 插件工具注解生效后 ``classify_risk`` 不再退回纯名字判定。
"""

from __future__ import annotations

import asyncio
import logging
import sys
import types
from typing import Any

import pytest

from apps.agent.services.approval import annotations as annotations_module
from apps.agent.services.approval.annotations import _annotation_table, _reset_annotation_cache, load_tool_annotations
from apps.agent.services.approval.risk import RiskLevel, classify_risk


@pytest.fixture(autouse=True)
def _fresh_cache() -> Any:
    """每个用例前后清注解缓存：进程级快照不能让用例互相污染。"""
    _reset_annotation_cache()
    yield
    _reset_annotation_cache()


def _tool(
    name: str, *, read_only: bool | None = None, destructive: bool | None = None, open_world: bool | None = None
) -> Any:
    """构造与 SDK ``Tool`` 同形的假工具（``annotations`` 三键 hint）。"""
    annotations = types.SimpleNamespace(
        read_only_hint=read_only,
        destructive_hint=destructive,
        open_world_hint=open_world,
    )
    return types.SimpleNamespace(name=name, annotations=annotations)


class _FakeMCP:
    """可控的假 ``MCPServer``：同步注册表 + async ``list_tools``。"""

    def __init__(self, tools: list[Any] | None = None, *, fail_list_tools: bool = False) -> None:
        self._tool_manager = types.SimpleNamespace(_tools={tool.name: tool for tool in (tools or [])})
        self._fail_list_tools = fail_list_tools
        self.list_calls = 0

    async def list_tools(self) -> list[Any]:
        self.list_calls += 1
        if self._fail_list_tools:
            raise RuntimeError("假 MCP list_tools 故障")
        return list(self._tool_manager._tools.values())


def _install_fake_server(monkeypatch: pytest.MonkeyPatch, mcp: Any, *, initializing: bool) -> types.ModuleType:
    """把假 ``mcp_server.server`` 塞进 ``sys.modules``，并按需设置 ``_initializing``。"""
    module = types.ModuleType("mcp_server.server")
    module.mcp = mcp  # type: ignore[attr-defined]
    spec = types.SimpleNamespace(name="mcp_server.server", _initializing=initializing)
    module.__spec__ = spec  # type: ignore[assignment]
    monkeypatch.setitem(sys.modules, "mcp_server.server", module)
    return module


def test_reentrant_call_during_mcp_import_is_silent_and_uncached(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """重入场景（server.py 导入中）：返回空表、不抛、不告警、不缓存。"""
    fake_mcp = _FakeMCP()  # ToolManager 此刻是空的，模拟注册尚未开始
    _install_fake_server(monkeypatch, fake_mcp, initializing=True)

    with caplog.at_level(logging.WARNING, logger=annotations_module.__name__):
        table = _annotation_table()

    assert table == {}
    assert annotations_module._ANNOTATION_TABLE is None, "导入期间的空表不得写进缓存"
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == [], f"导入重入是预期路径，不该告警: {[r.getMessage() for r in warnings]}"
    assert fake_mcp.list_calls == 0, "导入期间不应调用 async list_tools"


def test_after_import_completes_table_loads_and_caches(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """导入完成后重试：成功加载注解表并缓存，后续调用不再重读。"""
    tools = [
        _tool("fake_read_tool", read_only=True),
        _tool("fake_write_tool", destructive=False),
        _tool("fake_delete_tool", destructive=True),
        types.SimpleNamespace(name="fake_plain_tool", annotations=None),
    ]
    fake_mcp = _FakeMCP(tools)
    module = _install_fake_server(monkeypatch, fake_mcp, initializing=True)

    # 1) 导入中重入 → 空表不缓存
    assert _annotation_table() == {}
    assert annotations_module._ANNOTATION_TABLE is None

    # 2) 导入完成（importlib 在 exec_module 结束后把 _initializing 置回 False）
    module.__spec__._initializing = False  # type: ignore[union-attr]
    with caplog.at_level(logging.WARNING, logger=annotations_module.__name__):
        table = _annotation_table()

    assert table["fake_read_tool"] == {
        "read_only_hint": True,
        "destructive_hint": None,
        "open_world_hint": None,
    }
    assert table["fake_write_tool"]["destructive_hint"] is False
    assert table["fake_delete_tool"]["destructive_hint"] is True
    assert table["fake_plain_tool"] is None, "未声明注解的工具值为 None（与缺失区分）"
    assert annotations_module._ANNOTATION_TABLE is table
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    calls_after_load = fake_mcp.list_calls
    assert _annotation_table() is table, "命中缓存应返回同一对象"
    assert fake_mcp.list_calls == calls_after_load, "缓存命中不应重读"


def test_load_inside_running_event_loop_uses_sync_snapshot(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """事件循环内（导入已完成）：走 ToolManager 同步快照，不触发嵌套 asyncio.run。"""
    tools = [
        _tool("fake_read_tool", read_only=True),
        _tool("fake_plugin_tool", destructive=False),
    ]
    fake_mcp = _FakeMCP(tools)
    _install_fake_server(monkeypatch, fake_mcp, initializing=False)

    async def _run() -> dict[str, dict[str, Any] | None]:
        return _annotation_table()

    with caplog.at_level(logging.WARNING, logger=annotations_module.__name__):
        table = asyncio.run(_run())

    assert set(table) == {"fake_read_tool", "fake_plugin_tool"}
    assert table["fake_plugin_tool"]["destructive_hint"] is False
    assert annotations_module._ANNOTATION_TABLE is table
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert fake_mcp.list_calls == 0, "事件循环内应读同步快照，而不是 await list_tools"


def test_event_loop_with_empty_registry_warns_and_does_not_cache(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """事件循环内且注册表为空（非导入期）：告警、返回空表、不缓存（下次重试）。"""
    fake_mcp = _FakeMCP([])
    _install_fake_server(monkeypatch, fake_mcp, initializing=False)

    async def _run() -> dict[str, dict[str, Any] | None]:
        return _annotation_table()

    with caplog.at_level(logging.WARNING, logger=annotations_module.__name__):
        table = asyncio.run(_run())

    assert table == {}
    assert annotations_module._ANNOTATION_TABLE is None, "失败返回的空表不得缓存"
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("读取 MCP 工具注解失败" in m for m in messages), f"失败路径应保留 warning: {messages}"


def test_list_tools_failure_returns_empty_without_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    """循环外 list_tools 抛错：不抛出、不缓存，注册表恢复后下次能加载成功。"""
    failing = _FakeMCP(fail_list_tools=True)
    _install_fake_server(monkeypatch, failing, initializing=False)

    assert _annotation_table() == {}
    assert annotations_module._ANNOTATION_TABLE is None

    # 故障恢复（下一次调用重试）
    recovered = _FakeMCP([_tool("fake_plugin_tool", destructive=False)])
    _install_fake_server(monkeypatch, recovered, initializing=False)
    table = _annotation_table()
    assert table["fake_plugin_tool"]["destructive_hint"] is False
    assert annotations_module._ANNOTATION_TABLE is table


def test_plugin_annotation_takes_effect_after_reentrant_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    """重入跳过不丢插件声明：导入完成后 classify_risk 按 MCP_TOOL_RISK 注解判级。"""
    plugin_tool = "fake_plugin_search"  # 假值，无写前缀、不在任何黑名单
    fake_mcp = _FakeMCP([_tool(plugin_tool, destructive=False)])
    module = _install_fake_server(monkeypatch, fake_mcp, initializing=True)

    # 导入中重入：注解表空 → 纯名字判定 → LOW（旧行为，仅此刻短暂存在）
    assert classify_risk(f"mcp__fachuan__{plugin_tool}", {}) is RiskLevel.LOW
    assert annotations_module._ANNOTATION_TABLE is None

    # 导入完成：注解表加载成功 → 非只读写插件工具判 MEDIUM（留痕），不再被无视
    module.__spec__._initializing = False  # type: ignore[union-attr]
    assert classify_risk(f"mcp__fachuan__{plugin_tool}", {}) is RiskLevel.MEDIUM
    assert load_tool_annotations(plugin_tool) == {
        "read_only_hint": None,
        "destructive_hint": False,
        "open_world_hint": None,
    }
