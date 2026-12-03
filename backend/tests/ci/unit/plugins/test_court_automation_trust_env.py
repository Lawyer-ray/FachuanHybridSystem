"""court_automation 插件的出网客户端必须直连 + 代理入口必须显式（无网络、无数据库）。

## 为什么

本插件所有出网都是国内政务直连：登录/案件/材料走 `zxfw.court.gov.cn`，保全保险询价
走 `baoquan.court.gov.cn`（`services.insurance.*` 的默认 URL）。而 `httpx` 默认
`trust_env=True` 会读 `HTTP_PROXY` / `HTTPS_PROXY`，`backend/.env` 里的那两个变量指向
本机代理，全靠 `NO_PROXY` 里几条法院域名兜着——**这是「今天刚好没坏」**：换机器、
改 `NO_PROXY`、或在没有该代理的环境部署，立刻变成
`ConnectError: [Errno 61] Connection refused`，且症状是「一部分接口好、一部分挂」。

这条链上已经踩到第五处（收件箱附件、立案 OSS、本案登录与询价），所以这里钉四件事：

1. 工厂 `court_client()` / `court_aclient()` 恒 `trust_env=False`，调用方误传也盖不过去；
2. 登录服务的同步/异步客户端都是直连的；
3. 保险询价默认直连，**但 `services.insurance.proxy` 一配就必须真的走代理**——
   那是唯一允许的代理入口（显式、可审计），不能是个死开关；
4. 源码级闸门：插件里除 `_http.py` 外不许构造 httpx 客户端；模块级
   `httpx.get/post/stream/...` 必须显式 `trust_env=False`（`case_sync/*` 就是这么写的）。

CI 不拉 `backend/plugins` 子模块（见 `.github/workflows/backend-ci.yml`），
所以子模块缺失时整份文件 `skip`，而不是 `error`。
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.unit

_HAS_PLUGIN = importlib.util.find_spec("plugins.court_automation") is not None
if not _HAS_PLUGIN:  # pragma: no cover - CI 无子模块时走这里
    pytest.skip("backend/plugins 子模块未检出，跳过 court_automation 测试", allow_module_level=True)

import plugins.court_automation as court_automation_pkg
from plugins.court_automation._http import court_aclient, court_client
from plugins.court_automation.login.http_login.login_service import CourtZxfwHttpLoginService
from plugins.court_automation.preservation_quote import court_insurance_client as insurance_module
from plugins.court_automation.preservation_quote.court_insurance_client import CourtInsuranceClient

#: 询价目标（法院域名）。用来判断客户端最终走的是直连池还是显式代理池。
_PROBE_URL = httpx.URL("https://baoquan.court.gov.cn/wsbq/commonapi/api/policy/premium")
#: httpx 内部实现：直连 = AsyncConnectionPool，显式 proxy = AsyncHTTPProxy。
#: 断言类名而不是 isinstance，是为了不和 httpx 的私有类路径耦合。
_DIRECT_POOL = "AsyncConnectionPool"
_PROXY_POOL = "AsyncHTTPProxy"


def _pool_name(client: httpx.AsyncClient, url: httpx.URL = _PROBE_URL) -> str:
    return type(client._transport_for_url(url)._pool).__name__


class TestFactories:
    def test_sync_and_async_are_always_direct(self) -> None:
        sync_client = court_client()
        async_client = court_aclient()
        try:
            assert sync_client.trust_env is False
            assert async_client.trust_env is False
        finally:
            sync_client.close()
            asyncio.run(async_client.aclose())

    def test_caller_cannot_override_trust_env(self) -> None:
        client = court_aclient(trust_env=True)
        try:
            assert client.trust_env is False
        finally:
            asyncio.run(client.aclose())

    def test_explicit_proxy_is_honoured(self) -> None:
        """唯一允许的代理入口：显式 `proxy=`（环境变量不算）。"""
        client = court_aclient(proxy="http://127.0.0.1:1080")
        try:
            assert client.trust_env is False
            assert _pool_name(client) == _PROXY_POOL
        finally:
            asyncio.run(client.aclose())


class TestLoginServiceClients:
    def test_both_login_clients_are_direct(self) -> None:
        service = CourtZxfwHttpLoginService()
        sync_client = service._build_client()
        async_client = service._build_async_client()
        try:
            assert sync_client.trust_env is False
            assert async_client.trust_env is False
            # 直连不该丢掉法院要求的头（Referer/Origin 缺了会被网关判非法来源）
            assert sync_client.headers.get("Origin") == "https://zxfw.court.gov.cn"
            assert async_client.headers.get("Referer") == "https://zxfw.court.gov.cn/zxfw/"
        finally:
            sync_client.close()
            asyncio.run(async_client.aclose())


class TestInsuranceClient:
    def test_default_is_direct(self) -> None:
        client = CourtInsuranceClient()
        try:
            assert client._proxy is None
            assert client._client.trust_env is False
            assert _pool_name(client._client) == _DIRECT_POOL
        finally:
            asyncio.run(client._client.aclose())

    def test_configured_proxy_actually_routes_through_proxy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`services.insurance.proxy` 一配就真的走代理——否则这个开关等于死开关。"""
        real_get_config = insurance_module.get_config

        def fake_get_config(key: str, default: Any = None) -> Any:
            if key == "services.insurance.proxy":
                return "http://127.0.0.1:1080"
            return real_get_config(key, default)

        monkeypatch.setattr(insurance_module, "get_config", fake_get_config)

        client = CourtInsuranceClient()
        try:
            assert client._proxy == "http://127.0.0.1:1080"
            # 显式代理生效时 trust_env 仍必须是 False：
            # 代理只从配置来，绝不从 HTTP(S)_PROXY 环境变量来。
            assert client._client.trust_env is False
            assert _pool_name(client._client) == _PROXY_POOL
        finally:
            asyncio.run(client._client.aclose())


# ── 源码级闸门 ────────────────────────────────────────────────────────
#
# 只盯 httpx 的两种用法：
# 1. 客户端构造（`httpx.Client(` / `httpx.AsyncClient(`）：插件里只允许 `_http.py`
#    里出现，其余一律改走工厂；
# 2. 模块级便捷函数（`httpx.get(` 等）：必须显式 `trust_env=False`
#    （`case_sync/*` 的现有写法就是正确姿势，这条闸门保护它不被下一次「顺手写」破坏）。
_CONSTRUCTORS = frozenset({"Client", "AsyncClient"})
_MODULE_HELPERS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "stream", "request"})
_FACTORY_FILE = "_http.py"


def _httpx_calls(tree: ast.AST) -> list[tuple[ast.Call, str]]:
    calls: list[tuple[ast.Call, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "httpx":
            calls.append((node, func.attr))
    return calls


def _passes_trust_env_false(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg == "trust_env" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
            return True
    return False


class TestNoRawHttpxClients:
    def test_plugin_sources_follow_the_rule(self) -> None:
        plugin_dir = Path(court_automation_pkg.__file__).parent
        violations: list[str] = []
        scanned = 0
        for path in sorted(plugin_dir.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            scanned += 1
            rel = path.relative_to(plugin_dir)
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for call, attr in _httpx_calls(tree):
                where = f"{rel}:{call.lineno}"
                if attr in _CONSTRUCTORS and path.name != _FACTORY_FILE:
                    violations.append(f"{where}: 裸 httpx.{attr}(...) —— 改用 _http.court_client()/court_aclient()")
                elif attr in _MODULE_HELPERS and not _passes_trust_env_false(call):
                    violations.append(f"{where}: httpx.{attr}(...) 缺 trust_env=False —— 会被本机代理偷走")

        assert scanned > 0, "没扫到任何插件源码，闸门等于空转"
        assert violations == [], "court_automation 出网客户端不合规：\n" + "\n".join(violations)
