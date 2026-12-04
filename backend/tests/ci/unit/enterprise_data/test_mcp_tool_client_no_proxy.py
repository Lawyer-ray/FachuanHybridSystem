"""企业数据 MCP 出网客户端必须无视进程级代理环境变量。

## 背景（2026-12-04 真实事故：前端 5090 企业搜索整条链挂掉）

``backend/.env`` 里有 ``HTTPS_PROXY=http://127.0.0.1:7897``（本地代理软件，本来只给
GitHub/Google OAuth 用），``apiSystem/settings.py`` 的 ``load_dotenv`` 把它注入 ``os.environ``。
当天代理没开、端口无监听，而 ``McpToolClient._open_session`` 建的是
``httpx2.AsyncClient(...)``（默认 ``trust_env=True``），于是**每一次** MCP 调用都变成
``ConnectError: All connection attempts failed``：天眼查 + 企查查（6 个 server）全挂，
前端只看到 ``502 / 网络连接失败``，日志里完全看不出是代理导致的。

为什么不能只往 ``NO_PROXY`` 里加域名：``load_dotenv`` 是 ``override=False``，shell 里已经
导出的 ``NO_PROXY`` 会盖掉 ``.env`` 那一行（本机实测如此）。``trust_env=False`` 才是确定性的，
也与仓库其余出网客户端一致（``apps/automation/.../court_document/_http.py`` 的 ``court_client()``、
``apps/agent/backends/pydantic_ai_mcp.py:599`` 的同 SDK 先例）。

本测试锁两条契约：

1. **行为**：进程里塞一个死代理，MCP 客户端仍不带任何代理 transport；
2. **闸门**：``apps/enterprise_data`` 里今后新写的 ``httpx2`` 客户端也必须显式 ``trust_env=False``。
"""

from __future__ import annotations

import ast
import os
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest

import apps.enterprise_data
from apps.enterprise_data.services.clients.mcp_tool_client import (
    _MCP_TRUST_ENV,
    McpToolClient,
    _mcp_http_client_factory,
)

_PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_DEAD_PROXY = "http://127.0.0.1:7897"
_HTTPX_MODULE_NAMES = frozenset({"httpx", "httpx2"})
_CONSTRUCTORS = frozenset({"AsyncClient", "Client"})
_FACTORY_NAME = "_mcp_http_client_factory"


@pytest.fixture(autouse=True)
def _dead_proxy_env() -> Iterator[None]:
    """注入一个不可达代理，并在用例结束后原样还原环境变量。"""
    saved = {k: os.environ.get(k) for k in _PROXY_KEYS}
    for key in _PROXY_KEYS:
        os.environ.pop(key, None)
    os.environ["HTTP_PROXY"] = _DEAD_PROXY
    os.environ["HTTPS_PROXY"] = _DEAD_PROXY
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _proxy_mounts(client: httpx2.AsyncClient) -> list[object]:
    return [mount for mount in client._mounts.values() if mount is not None]


# ── 行为契约 ──────────────────────────────────────────────────────────────────


class TestFactoryIgnoresProcessProxy:
    def test_streamable_client_has_no_proxy_mounts(self) -> None:
        client = _mcp_http_client_factory(headers={"Authorization": "bearer x"})
        assert client.trust_env is True or client.trust_env is False  # 属性可读
        assert client.trust_env is False
        assert _proxy_mounts(client) == []
        assert client.headers["Authorization"] == "bearer x"

    def test_sse_factory_keeps_caller_timeout(self) -> None:
        timeout = httpx2.Timeout(12.0, read=60.0)
        client = _mcp_http_client_factory(timeout=timeout)
        assert client.timeout == timeout

    def test_flag_is_off(self) -> None:
        assert _MCP_TRUST_ENV is False


class TestControlBareClientWouldPickUpProxy:
    """对照：裸 client 会读到代理——证明上面的断言确实在防真实差异，而不是空转。"""

    def test_bare_async_client_mounts_proxy(self) -> None:
        client = httpx2.AsyncClient()
        assert client.trust_env is True
        assert _proxy_mounts(client), "裸 httpx2.AsyncClient 应挂上代理 transport"


class TestTransportQuarantineIgnoresNetworkFailures:
    """网络类失败不得把主传输「隔离」10 分钟——否则一次抖动变成硬故障。"""

    @staticmethod
    def _client() -> McpToolClient:
        return McpToolClient(
            provider_name="tianyancha",
            transport="streamable_http",
            base_url="https://mcp.tianyancha.com/mcp",
            sse_url="https://mcp.tianyancha.com/sse",
            api_key="key",  # pragma: allowlist secret —— 单测桩值，不是真 key
        )

    @pytest.mark.parametrize(
        "exc",
        [
            httpx2.ConnectError("All connection attempts failed"),
            httpx2.ConnectTimeout("connect timeout"),
            httpx2.ReadTimeout("read timeout"),
        ],
    )
    def test_network_errors_do_not_quarantine(self, exc: Exception) -> None:
        assert self._client()._should_quarantine_transport(transport="streamable_http", exc=exc) is False

    def test_network_error_inside_taskgroup_does_not_quarantine(self) -> None:
        group = ExceptionGroup("unhandled errors in a TaskGroup", [httpx2.ConnectError("boom")])
        assert self._client()._should_quarantine_transport(transport="streamable_http", exc=group) is False

    def test_server_error_response_does_not_quarantine(self) -> None:
        request = httpx2.Request("POST", "https://mcp.tianyancha.com/mcp")
        response = httpx2.Response(503, request=request)
        exc = httpx2.HTTPStatusError("503", request=request, response=response)
        assert self._client()._should_quarantine_transport(transport="streamable_http", exc=exc) is False

    def test_transport_specific_error_still_quarantines(self) -> None:
        request = httpx2.Request("POST", "https://mcp.tianyancha.com/mcp")
        response = httpx2.Response(405, request=request)
        exc = httpx2.HTTPStatusError("405", request=request, response=response)
        assert self._client()._should_quarantine_transport(transport="streamable_http", exc=exc) is True

    def test_sse_is_never_quarantined(self) -> None:
        exc = httpx2.HTTPStatusError(
            "405",
            request=httpx2.Request("GET", "https://mcp.tianyancha.com/sse"),
            response=httpx2.Response(405),
        )
        assert self._client()._should_quarantine_transport(transport="sse", exc=exc) is False


# ── 闸门：新写的 httpx 客户端也必须关掉 trust_env ─────────────────────────────


def _imported_client_names(tree: ast.Module) -> set[str]:
    """抳 `from httpx2 import AsyncClient` —— 只认 `httpx2.AsyncClient` 会被这行绕过。"""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in _HTTPX_MODULE_NAMES:
            for alias in node.names:
                if alias.name in _CONSTRUCTORS:
                    names.add(alias.asname or alias.name)
    return names


def _package_hits() -> list[tuple[str, int, str]]:
    """扫 apps/enterprise_data 下所有 httpx 客户端构造点（属性式 + 直接 import 式）。"""
    root = Path(apps.enterprise_data.__file__).parent
    hits: list[tuple[str, int, str]] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bare_names = _imported_client_names(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id in bare_names:
                hits.append((str(path.relative_to(root)), node.lineno, func.id))
                continue
            if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
                continue
            if func.value.id not in _HTTPX_MODULE_NAMES:
                continue
            hits.append((str(path.relative_to(root)), node.lineno, func.attr))
    return hits


def _passes_trust_env_false(call_source: str) -> bool:
    return "trust_env=False" in call_source or "trust_env=_MCP_TRUST_ENV" in call_source


class TestNoTrustingHttpxClients:
    def test_every_httpx_client_disables_trust_env(self) -> None:
        root = Path(apps.enterprise_data.__file__).parent
        violations: list[str] = []
        scanned = 0
        for rel, lineno, attr in _package_hits():
            if attr not in _CONSTRUCTORS:
                continue  # 只审构造函数；模块级 httpx.get/post 在这一层不出现
            scanned += 1
            lines = (root / rel).read_text(encoding="utf-8").splitlines()
            window = "\n".join(lines[lineno - 1 : lineno + 3])
            if not _passes_trust_env_false(window):
                violations.append(f"{rel}:{lineno}: httpx2.{attr}(...) 缺 trust_env=False —— 会被本机代理偷走")

        assert scanned > 0, "没扫到任何 httpx 构造点，闸门等于空转"
        assert violations == [], "enterprise_data 出网客户端不合规：\n" + "\n".join(violations)

    def test_factory_is_the_single_approved_builder(self) -> None:
        root = Path(apps.enterprise_data.__file__).parent
        builders = sorted({rel for rel, _lineno, attr in _package_hits() if attr in _CONSTRUCTORS})
        assert builders, "没扫到构造点"
        assert all(Path(rel).name == "mcp_tool_client.py" for rel in builders), (
            "httpx 客户端只允许在 mcp_tool_client.py 里建（其余走它的封装）：" + repr(builders)
        )
        sources = [(root / rel).read_text(encoding="utf-8") for rel in builders]
        assert any(f"def {_FACTORY_NAME}(" in source for source in sources), (
            "mcp_tool_client.py 里应保留唯一的直连工厂 " + _FACTORY_NAME
        )
