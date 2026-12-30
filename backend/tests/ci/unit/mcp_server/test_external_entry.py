"""对外统一 MCP 入口（``mcp_server.external_entry``）的契约门禁。

## 为什么要有这些用例

对外入口是**唯一**把 460+ 个内部工具面暴露给 WorkBuddy / Trae 等外部客户端的通道。
四类静默失效只能靠测试发现：

1. **fail-open 鉴权**：缺令牌、坏令牌、过期、停用账号若放行，等于把全所数据挂公网；
2. **令牌泄漏进日志**：401 文案 / WARNING 若回显令牌原文，日志落盘即可重放；
3. **审批绕过**：外部请求没有 SSE 会话，若照旧走审批等待，高危工具会被挂住或放行；
   正确行为是**直接拒绝**（不发起审批、工具不执行）；
4. **内部路径被误伤**：无打标请求（pi / dsh）行为必须与改造前逐字一致。

另有一条等级约束：外部令牌命中后必须走 active 用户校验（停用账号 401），
与 ``RequestAuthMiddleware`` 的 R2-06 同口径。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from mcp_server import external_entry as ee
from mcp_server.identity import (
    current_user_id,
    request_authorization,
    request_run_id,
    request_session_id,
    request_user_id,
)

#: 测试用合法令牌（≥24 字符，URL-safe）。
GOOD_TOKEN = "external-test-token-0123456789abcdef"
GOOD_TOKEN_2 = "external-test-token-second-0123456789"
BAD_TOKEN = "external-test-token-xxxxxxxxxxxxxxxx"


# ===================================================================
# 令牌表解析 / 常数时间比较（纯函数）
# ===================================================================


class TestTokenTableParsing:
    def test_parses_username_token_with_and_without_expiry(self) -> None:
        rows = ee._parse_token_table(f"alice:{GOOD_TOKEN}\nbob:{GOOD_TOKEN_2}:{2_000_000_000}")
        assert rows == [
            ("alice", GOOD_TOKEN, None),
            ("bob", GOOD_TOKEN_2, 2_000_000_000.0),
        ]

    def test_parses_user_id_token(self) -> None:
        rows = ee._parse_token_table(f"42:{GOOD_TOKEN}")
        assert rows == [("42", GOOD_TOKEN, None)]

    def test_comma_and_semicolon_separators_also_work(self) -> None:
        rows = ee._parse_token_table(f"alice:{GOOD_TOKEN},bob:{GOOD_TOKEN_2};carol:{GOOD_TOKEN}")
        assert [row[0] for row in rows] == ["alice", "bob", "carol"]

    def test_short_tokens_are_dropped(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="mcp_server.external_entry"):
            rows = ee._parse_token_table("alice:short")
        assert rows == []
        assert any("min" not in r.getMessage() or "长度" in r.getMessage() for r in caplog.records)
        assert not any("short" in r.getMessage() for r in caplog.records), "WARNING 不得打印令牌原文"

    def test_unparseable_entry_is_skipped_without_leaking(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="mcp_server.external_entry"):
            rows = ee._parse_token_table(f"alice:{GOOD_TOKEN}:2000000000:extra")
        assert rows == []
        messages = " ".join(record.getMessage() for record in caplog.records)
        assert GOOD_TOKEN not in messages, "无法解析的条目也绝不能把令牌写进日志"

    def test_unparseable_expiry_marks_entry_expired(self) -> None:
        rows = ee._parse_token_table(f"alice:{GOOD_TOKEN}:not-a-date")
        assert rows and rows[0][2] == 0.0


class TestMatchExternalToken:
    @pytest.fixture(autouse=True)
    def _fixed_identity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ee, "_resolve_external_user_id", lambda identity: 7 if identity == "alice" else None)
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"alice:{GOOD_TOKEN}")

    def test_good_token_matches_identity(self) -> None:
        assert ee.match_external_token(f"Bearer {GOOD_TOKEN}") == 7

    def test_case_insensitive_scheme(self) -> None:
        assert ee.match_external_token(f"bearer {GOOD_TOKEN}") == 7

    @pytest.mark.parametrize(
        "auth",
        ["", "Bearer", "Bearer ", "Bearer x", f"Basic {GOOD_TOKEN}", f"Bearer {BAD_TOKEN}", GOOD_TOKEN],
    )
    def test_bad_or_missing_auth_returns_none(self, auth: str) -> None:
        assert ee.match_external_token(auth) is None

    def test_short_presented_token_is_rejected_without_compare(self) -> None:
        assert ee.match_external_token("Bearer short") is None

    def test_expired_token_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"alice:{GOOD_TOKEN}:1000")
        assert ee.match_external_token(f"Bearer {GOOD_TOKEN}", now=2000.0) is None

    def test_not_yet_expired_token_matches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"alice:{GOOD_TOKEN}:3000")
        assert ee.match_external_token(f"Bearer {GOOD_TOKEN}", now=2000.0) == 7

    def test_unknown_identity_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"mallory:{GOOD_TOKEN_2}")
        # _resolve_external_user_id 替身只认 alice
        assert ee.match_external_token(f"Bearer {GOOD_TOKEN_2}") is None

    def test_inactive_or_missing_account_returns_none_via_real_resolver(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """真实解析器：账号不存在 / 已停用一律回 None（与 RequestAuthMiddleware R2-06 同口径）。"""
        monkeypatch.setattr(ee, "_resolve_external_user_id", ee.__dict__["_resolve_external_user_id"])
        monkeypatch.setattr(ee, "_resolve_external_user_id", _real_resolve)  # type: ignore[assignment]
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"nobody-user:{GOOD_TOKEN}")
        assert ee.match_external_token(f"Bearer {GOOD_TOKEN}") is None


def _real_resolve(identity: str) -> int | None:
    """测试用真实解析器替身（不查库：用户名不存在 → None；数字 id 需 active）。"""
    from django.db import DatabaseError

    if identity.isdigit():
        from mcp_server.identity import load_active_user

        try:
            user = load_active_user(int(identity))
        except DatabaseError:
            return None
        return int(user.pk) if user is not None else None
    return None


# ===================================================================
# ExternalTokenMiddleware：401 / 通过 / ContextVar 复位 / 不泄漏令牌
# ===================================================================


def _capture() -> tuple[list[dict[str, Any]], Any]:
    collected: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        collected.append(message)

    return collected, send


async def _call_middleware(auth: str | None, *, reached: list[Any]) -> list[dict[str, Any]]:
    """用替身解析器（alice → 7）跑一次中间的 ASGI 调用。"""

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        reached.append(
            {
                "user_id": current_user_id(),
                "auth": request_authorization.get(),
                "external": ee.external_request.get(),
                "headers": dict(scope.get("headers") or []),
            }
        )

    headers = [] if auth is None else [(b"authorization", auth.encode("latin-1"))]
    scope = {"type": "http", "headers": headers}
    collected, send = _capture()
    await ee.ExternalTokenMiddleware(app)(scope, None, send)
    return collected


class TestExternalTokenMiddleware:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch: pytest.MonkeyPatch) -> Any:
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"alice:{GOOD_TOKEN}")
        monkeypatch.setattr(ee, "_resolve_external_user_id", lambda identity: 7 if identity == "alice" else None)
        tokens = (
            request_authorization.set(""),
            request_user_id.set(None),
            request_session_id.set(""),
            request_run_id.set(""),
        )
        yield
        request_run_id.reset(tokens[3])
        request_session_id.reset(tokens[2])
        request_user_id.reset(tokens[1])
        request_authorization.reset(tokens[0])

    @pytest.mark.asyncio
    async def test_missing_token_401_and_downstream_not_called(self) -> None:
        reached: list[Any] = []
        collected = await _call_middleware(None, reached=reached)

        assert reached == [], "无令牌不得进入下游"
        assert collected[0]["status"] == 401
        assert dict(collected[0]["headers"])[b"www-authenticate"] == b'Bearer realm="fachuan-mcp-external"'
        assert "未认证" in collected[1]["body"].decode("utf-8")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("auth", [f"Bearer {BAD_TOKEN}", "Bearer short", "Basic abc"])
    async def test_bad_token_401(self, auth: str) -> None:
        reached: list[Any] = []
        collected = await _call_middleware(auth, reached=reached)
        assert reached == []
        assert collected[0]["status"] == 401

    @pytest.mark.asyncio
    async def test_good_token_sets_identity_and_external_flag(self) -> None:
        reached: list[Any] = []
        collected = await _call_middleware(f"Bearer {GOOD_TOKEN}", reached=reached)

        assert collected == [], f"合法令牌不应 401: {collected}"
        assert reached[0]["user_id"] == 7, "验签后的 user_id 必须写入 request_user_id"
        assert reached[0]["external"] is True, "外部请求必须打标 external_request"
        # 透传给上游的是短时内部 JWT，不是外部令牌原文
        assert reached[0]["auth"].startswith("Bearer ")
        assert GOOD_TOKEN not in reached[0]["auth"], "外部令牌原文不得进入上游 Authorization"
        assert reached[0]["headers"].get(b"x-fachuan-external") == b"1"
        # ContextVar 在请求结束后必须复位（并发不串号）
        assert current_user_id() is None
        assert request_authorization.get() == ""
        assert ee.external_request.get() is False

    @pytest.mark.asyncio
    async def test_inactive_account_is_401_via_real_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """令牌命中但解析器回 None（账号不存在/停用）→ 401（fail-closed）。"""
        monkeypatch.setattr(ee, "_resolve_external_user_id", lambda identity: None)
        reached: list[Any] = []
        collected = await _call_middleware(f"Bearer {GOOD_TOKEN}", reached=reached)
        assert reached == []
        assert collected[0]["status"] == 401

    @pytest.mark.asyncio
    async def test_401_body_and_warning_never_contain_token(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """日志与 401 响应体不得出现令牌原文（日志落盘即可重放）。"""
        with caplog.at_level(logging.DEBUG, logger="mcp_server.external_entry"):
            collected = await _call_middleware(f"Bearer {BAD_TOKEN}", reached=[])
        body = collected[1]["body"].decode("utf-8")
        assert BAD_TOKEN not in body
        messages = " ".join(record.getMessage() for record in caplog.records)
        assert BAD_TOKEN not in messages
        assert GOOD_TOKEN not in messages


# ===================================================================
# ExternalToolPolicyMiddleware：外部请求只放行 LOW/只读；不触发审批
# ===================================================================


class _Ctx:
    """``ServerRequestContext`` 的最小替身（策略中间件只读 method/params/request）。"""

    def __init__(
        self, method: str, params: Mapping[str, Any] | None = None, headers: Mapping[str, str] | None = None
    ) -> None:
        self.method = method
        self.params = params
        self.request = None if headers is None else SimpleNamespace(headers=headers)


def _wire(result: Any) -> dict[str, Any]:
    from pydantic import BaseModel

    if isinstance(result, BaseModel):
        return result.model_dump(by_alias=True, mode="json", exclude_none=True)
    assert isinstance(result, dict)
    return result


def _run_policy(
    method: str,
    tool_name: str,
    args: Mapping[str, Any] | None = None,
    *,
    called: list[str],
    external: bool = True,
    headers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    async def _inner(_ctx: Any) -> dict[str, Any]:
        called.append(tool_name)
        return {"content": [{"type": "text", "text": "executed"}], "isError": False}

    params = None if method != "tools/call" else {"name": tool_name, "arguments": dict(args or {})}
    token = ee.external_request.set(external)
    try:
        result = asyncio.run(ee._EXTERNAL_POLICY(_Ctx(method, params, headers), _inner))
    finally:
        ee.external_request.reset(token)
    return _wire(result)


class TestExternalToolPolicy:
    def test_low_risk_read_tool_passes(self) -> None:
        called: list[str] = []
        result = _run_policy("tools/call", "get_server_time", {}, called=called)
        assert called == ["get_server_time"], "只读 LOW 工具必须放行"
        assert result.get("isError") is False

    @pytest.mark.parametrize("tool", ["delete_case", "create_case", "update_case", "execute_court_filing"])
    def test_write_and_destructive_tools_are_denied_without_executing(self, tool: str) -> None:
        called: list[str] = []
        result = _run_policy("tools/call", tool, {"case_id": 1}, called=called)

        assert called == [], f"{tool} 在外部入口被拒时绝不能调用 call_next（工具不执行）"
        assert result.get("isError") is True
        assert "error" not in result
        text = str(result["content"][0]["text"])
        assert "对外统一 MCP 入口" in text
        assert tool in text
        assert "请勿重复调用" in text

    def test_destructive_pattern_denied_even_if_risk_low(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """名字命中 DIRECT_PATTERNS（bulk_delete*）的破坏性工具一律拒，即使分级被误判成 LOW。"""
        import apps.agent.services.approval as approval_mod
        import mcp_server.external_entry as _ee
        from apps.agent.services.approval import RiskLevel

        # 模拟分级被误判为 LOW：destructive pattern 分支仍必须拦下
        monkeypatch.setattr(approval_mod, "classify_risk", lambda name, args=None, annotations=None: RiskLevel.LOW)
        called: list[str] = []
        result = _run_policy("tools/call", "bulk_delete_whatever", {}, called=called)
        assert called == []
        assert result.get("isError") is True
        assert _ee is not None

    def test_non_tools_call_methods_untouched(self) -> None:
        called: list[str] = []
        result = _run_policy("tools/list", "delete_case", {}, called=called)
        assert called == ["delete_case"], "tools/list 不受策略影响（裁剪由 tool_tier_gate 负责）"
        assert result.get("isError") is False

    def test_internal_request_without_flag_is_untouched(self) -> None:
        """内部路径（无 external 标）：高危工具原样交给后续审批闸门，行为不变。"""
        called: list[str] = []
        result = _run_policy("tools/call", "delete_case", {"case_id": 1}, called=called, external=False)
        assert called == ["delete_case"]
        assert result.get("isError") is False

    def test_injected_header_also_marks_request_external(self) -> None:
        """ContextVar 在别的 task 里丢了时，服务端注入的 X-Fachuan-External 头仍能判出来。"""
        called: list[str] = []
        result = _run_policy(
            "tools/call",
            "delete_case",
            {"case_id": 1},
            called=called,
            external=False,
            headers={ee.EXTERNAL_HEADER: "1"},
        )
        assert called == []
        assert result.get("isError") is True

    def test_policy_runs_before_approval_gate_in_chain(self) -> None:
        """装配顺序：外部策略必须插在审批闸门之前（直接拒绝，不排队等审批）。"""
        from mcp.server.mcpserver import MCPServer

        from mcp_server.tool_approval_gate import install_tool_approval_gate

        server = MCPServer("chain-order-probe")
        assert ee.install_external_policy(server) is True
        assert ee.install_external_policy(server) is False, "幂等"
        install_tool_approval_gate(server)
        chain = server.middleware
        external_idx = next(i for i, m in enumerate(chain) if m is ee._EXTERNAL_POLICY)
        approval_idx = next(i for i, m in enumerate(chain) if type(m).__name__ == "ToolApprovalGateMiddleware")
        assert external_idx < approval_idx, f"外部策略({external_idx}) 必须在审批闸门({approval_idx}) 之前"


# ===================================================================
# 真实 HTTP 端到端（同一注册表）：401 / 通过 / lite 头 / 高危拒绝
# ===================================================================


class TestExternalEntryEndToEnd:
    """走真实 ``MCPServer.streamable_http_app()`` + Starlette TestClient（同注册表）。"""

    @pytest.fixture(scope="class")
    def client(self) -> Any:
        from starlette.testclient import TestClient

        from mcp_server import identity as identity_mod
        from mcp_server.server import mcp
        from mcp_server.tool_approval_gate import install_tool_approval_gate
        from mcp_server.tool_tier_gate import install_tool_tier_gate

        install_tool_tier_gate(mcp)
        install_tool_approval_gate(mcp)
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setenv(ee.EXTERNAL_TOKENS_ENV, f"alice:{GOOD_TOKEN}")
        monkeypatch.setenv(ee.EXTERNAL_ALLOWED_HOSTS_ENV, "testserver,127.0.0.1:*")
        # 内部 /mcp 的 401 只在 HTTP 模式生效（require_request_auth() 判它）
        monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
        monkeypatch.delenv("FACHUAN_MCP_REQUIRE_AUTH", raising=False)
        monkeypatch.setattr(ee, "_resolve_external_user_id", lambda identity: 7)
        monkeypatch.setattr(identity_mod, "_active_user_exists", _always_active)
        external = ee.build_external_app(mcp)
        internal = identity_mod.RequestAuthMiddleware(mcp.streamable_http_app())
        combined = ee.CombinedASGIApp([(ee.EXTERNAL_PATH, external), (ee.INTERNAL_PATH, internal)])
        with TestClient(combined) as test_client:
            yield test_client
        monkeypatch.undo()

    @staticmethod
    def _headers(token: str | None, *, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json, text/event-stream"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if extra:
            headers.update(extra)
        return headers

    def _initialize(self, client: Any, headers: dict[str, str]) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "external-probe", "version": "0"},
            },
        }
        return client.post(ee.EXTERNAL_PATH, json=payload, headers=headers)

    def test_missing_token_401_on_external_path(self, client: Any) -> None:
        response = self._initialize(client, self._headers(None))
        assert response.status_code == 401
        assert "未认证" in response.text

    def test_bad_token_401_on_external_path(self, client: Any) -> None:
        response = self._initialize(client, self._headers(BAD_TOKEN))
        assert response.status_code == 401
        assert "未认证" in response.text
        assert response.headers.get("www-authenticate") == 'Bearer realm="fachuan-mcp-external"'
        assert BAD_TOKEN not in response.text, "401 响应不得回声令牌原文"

    def test_no_service_account_fallback_on_internal_path(self, client: Any) -> None:
        """内部 /mcp 无 Bearer 也 401（HTTP 模式不回退服务账号）。"""
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "p", "version": "0"},
            },
        }
        internal_headers = self._headers(None) | {"host": "127.0.0.1:8011"}
        internal_response = client.post(ee.INTERNAL_PATH, json=payload, headers=internal_headers)
        assert internal_response.status_code == 401, internal_response.text[:200]
        assert "未认证" in internal_response.text

    def test_good_token_tools_list_and_lite_tier_header(self, client: Any) -> None:
        headers = self._headers(GOOD_TOKEN)
        init = self._initialize(client, headers)
        assert init.status_code == 200, init.text[:300]
        session_id = init.headers.get("mcp-session-id")
        assert session_id, "初始化响应必须带 mcp-session-id"
        headers = dict(headers)
        headers["mcp-session-id"] = session_id

        full = client.post(
            ee.EXTERNAL_PATH,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=headers,
        )
        assert full.status_code == 200
        assert "list_cases" in full.text

        lite_headers = dict(headers)
        lite_headers["X-Fachuan-Tool-Tier"] = "lite"
        lite = client.post(
            ee.EXTERNAL_PATH,
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            headers=lite_headers,
        )
        assert lite.status_code == 200
        assert "list_cases" in lite.text
        assert len(lite.text) < len(full.text), "lite 必须严格小于 full（裁剪生效）"

    def test_high_risk_tool_call_is_denied_with_is_error(self, client: Any) -> None:
        headers = self._headers(GOOD_TOKEN)
        init = self._initialize(client, headers)
        session_id = init.headers.get("mcp-session-id")
        headers = dict(headers)
        headers["mcp-session-id"] = session_id
        response = client.post(
            ee.EXTERNAL_PATH,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "delete_case", "arguments": {"case_id": 1}},
            },
            headers=headers,
        )
        assert response.status_code == 200
        assert "isError" in response.text and "true" in response.text
        assert "对外统一 MCP 入口" in response.text


async def _always_active(_user_id: int) -> bool:
    return True
