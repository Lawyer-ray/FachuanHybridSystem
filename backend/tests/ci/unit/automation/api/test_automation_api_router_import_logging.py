"""询价插件导入失败必须留 WARNING 痕迹（b-0039-f6）。

裸 `except ImportError` 会让 /api/v1/automation/preservation-quotes* 整组端点在
「插件已 checkout 但自身依赖/符号坏掉」时静默从路由表与 OpenAPI 消失且无任何日志。
口径与 MCP 侧同型分支（mcp_server 的 S01-10 / S17-05）一致：不阻断装配，但保留真实
异常原因。
"""

from __future__ import annotations

import importlib
import logging
import sys
import types

import pytest

_AUTOMATION_API_MODULE = "apps.automation.api"
_PLUGIN_API_MODULE = "plugins.court_automation.preservation_quote.api_endpoint"


def _reload_automation_api() -> types.ModuleType:
    module = importlib.import_module(_AUTOMATION_API_MODULE)
    importlib.reload(module)
    return module


def test_preservation_quote_import_error_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    saved = sys.modules.get(_PLUGIN_API_MODULE)
    # sys.modules 里放 None 会让 `from ... import router` 必然抛 ImportError
    sys.modules[_PLUGIN_API_MODULE] = None  # type: ignore[assignment]
    try:
        with caplog.at_level(logging.WARNING):
            router_while_broken = _reload_automation_api().preservation_quote_router
            records = list(caplog.records)
    finally:
        if saved is not None:
            sys.modules[_PLUGIN_API_MODULE] = saved
        else:
            sys.modules.pop(_PLUGIN_API_MODULE, None)
        _reload_automation_api()  # 还原装配状态，避免污染同进程后续用例

    assert router_while_broken is None  # 断链不阻断启动
    warnings = [r.getMessage() for r in records if r.levelno >= logging.WARNING]
    assert any(_PLUGIN_API_MODULE in msg for msg in warnings), f"导入失败被静默吞掉：{warnings}"
