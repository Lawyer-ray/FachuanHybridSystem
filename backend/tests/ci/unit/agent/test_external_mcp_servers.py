"""外部 MCP 服务管理与运行时挂载回归单测（验证 / SSRF / Fernet 加密 / 两级权限 / 三档审批 / pi & pydantic-ai 接线）。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from django.test import Client

from apps.agent.backends.pydantic_ai_external_mcp import (
    _build_external_toolset,
    external_tool_needs_approval,
    is_external_tool_name,
)
from apps.agent.models import AgentMcpPreference, AgentMcpServer
from apps.agent.pi.shared_mcp import EXTERNAL_MCP_PI_ALLOWED_HOSTS_ENV, build_external_mcp_entries
from apps.agent.services.mcp_servers import McpServerInvalid, RuntimeExternalMcpSpec, resolve_runtime_servers
from apps.agent.services.mcp_servers.pinned_transport import (
    PinnedIPAsyncHTTPTransport,
    build_pinned_fastmcp_transport,
    make_pinned_client_factory,
)
from apps.agent.services.mcp_servers.validation import (
    mask_secret,
    normalize_slug,
    validate_auth_config,
    validate_extra_headers,
    validate_mcp_url,
)
from apps.core.utils.outbound_guard import ValidatedOutboundURL, parse_ip
from apps.organization.models import LawFirm, Lawyer

TEST_CRED = "demo-" + "cred-" + "001"
BASE = "/api/v1/agent/mcp-servers"


def _make_user(username: str, *, firm: LawFirm | None = None, is_admin: bool = False) -> tuple[Lawyer, Client]:
    target_firm = firm or LawFirm.objects.create(name=f"MCP 测试所-{username}")
    user = Lawyer.objects.create_user(
        username=username,
        password=TEST_CRED,
        law_firm=target_firm,
        is_admin=is_admin,
    )
    client = Client()
    client.force_login(user)
    return user, client


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"content_type": "application/json"}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
    return getattr(client, method)(url, **kwargs)


def _make_pinned_spec(
    *,
    url: str = "https://mcp.example.com/mcp",
    transport: str = "streamable_http",
    headers: dict[str, str] | None = None,
) -> RuntimeExternalMcpSpec:
    return RuntimeExternalMcpSpec(
        id="1",
        name="demo",
        runtime_key="ext_demo",
        title="外部 MCP",
        description="",
        transport=transport,
        url=url,
        headers=headers or {},
        lazy_load=True,
        approval_mode="confirm_writes",
        pinned_ip="93.184.216.34",
        host_header="mcp.example.com",
        sni_hostname="mcp.example.com",
    )


# ── 1. 纯校验与 SSRF 守卫 ──────────────────────────────────────────────────


def test_slug_validation_blocks_reserved_and_normalizes():
    assert normalize_slug("Notion-Docs_1") == "notion-docs_1"
    assert normalize_slug("", fallback_title="Feishu Docs") == "feishu-docs"
    for bad in ("fachuan", "builtin", "yuandian-law", "ext_foo", "a", "bad space", ""):
        with pytest.raises(McpServerInvalid):
            normalize_slug(bad)


def test_url_ssrf_guard_blocks_private_loopback_and_userinfo():
    for bad_url in (
        "http://127.0.0.1:8011/mcp",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.8/mcp",
        "https://" + "alice" + ":" + "pwd" + "@example.com/mcp",
        "ftp://example.com/mcp",
    ):
        with pytest.raises(McpServerInvalid):
            validate_mcp_url(bad_url)

    ok = validate_mcp_url("https://mcp.example.com/v1/stream", resolver=lambda _h: ["93.184.216.34"])
    assert isinstance(ok, ValidatedOutboundURL)
    assert ok.url == "https://mcp.example.com/v1/stream"
    assert ok.pinned_ip == "93.184.216.34"
    assert ok.host_header == "mcp.example.com"
    assert ok.sni_hostname == "mcp.example.com"


def test_mcp_url_rejects_non_http_ports():
    """外部 MCP URL 仅放行协议默认的 80/443 端口，非标端口拒绝（防认证用户盲端口探测 oracle）。"""

    def public(_host: str) -> list[str]:
        return ["93.184.216.34"]

    for bad_url in (
        "http://mcp.example.com:6379/mcp",
        "http://mcp.example.com:22/mcp",
        "https://mcp.example.com:8443/v1/stream",
        "http://mcp.example.com:8080/mcp",
        "https://mcp.example.com:9000/mcp",
    ):
        with pytest.raises(McpServerInvalid):
            validate_mcp_url(bad_url, resolver=public)

    for ok in (
        "https://mcp.example.com/v1/stream",
        "https://mcp.example.com:443/v1/stream",
        "http://mcp.example.com:80/mcp",
    ):
        assert validate_mcp_url(ok, resolver=public).url == ok


def test_header_and_secret_validation():
    with pytest.raises(McpServerInvalid):
        validate_extra_headers({"Host": "evil.example.com"})
    with pytest.raises(McpServerInvalid):
        validate_extra_headers({"X-Fachuan-Session": "spoof"})
    with pytest.raises(McpServerInvalid):
        validate_extra_headers({"X-Custom": "bad\r\nX-Injected: 1"})
    assert validate_auth_config(auth_type="none", auth_header_name="", secret=None) == ("none", "", "")
    sample_val = "demo-value-123456"
    assert mask_secret(sample_val) == "••••3456"
    assert mask_secret("short") == "••••"


# ── 2. 审批三档与 pi 配置脱敏 ──────────────────────────────────────────────


def test_external_tool_approval_modes():
    ro_tool = SimpleNamespace(name="ext_demo__get_doc", metadata={"annotations": {"readOnlyHint": True}})
    write_tool = SimpleNamespace(name="ext_demo__update_doc", metadata={"annotations": {"readOnlyHint": False}})
    unknown_tool = SimpleNamespace(name="ext_demo__custom_op", metadata={})

    base: dict[str, Any] = {
        "id": "1",
        "name": "demo",
        "runtime_key": "ext_demo",
        "title": "Demo",
        "description": "",
        "transport": "streamable_http",
        "url": "https://mcp.example.com/mcp",
        "headers": {},
        "lazy_load": True,
    }
    confirm_writes = RuntimeExternalMcpSpec(**base, approval_mode="confirm_writes")
    confirm_all = RuntimeExternalMcpSpec(**base, approval_mode="confirm_all")
    allow_all = RuntimeExternalMcpSpec(**base, approval_mode="allow_all")

    assert external_tool_needs_approval(confirm_writes, ro_tool, {}) is False
    assert external_tool_needs_approval(confirm_writes, write_tool, {}) is True
    assert external_tool_needs_approval(confirm_writes, unknown_tool, {}) is True

    assert external_tool_needs_approval(confirm_all, ro_tool, {}) is True
    assert external_tool_needs_approval(confirm_all, write_tool, {}) is True

    assert external_tool_needs_approval(allow_all, ro_tool, {}) is False
    assert external_tool_needs_approval(allow_all, write_tool, {}) is False
    assert external_tool_needs_approval(allow_all, unknown_tool, {}) is False
    assert external_tool_needs_approval(allow_all, write_tool, {}, ctx_ask_all=True) is True

    assert is_external_tool_name("ext_demo__update_doc") is True
    assert is_external_tool_name("mcp__fachuan__delete_case") is False


def test_pi_external_mcp_entries_keep_secrets_out_of_json(monkeypatch: pytest.MonkeyPatch):
    sample_auth_val = "Bearer " + "demo-val-xyz"
    spec = RuntimeExternalMcpSpec(
        id="1",
        name="docs",
        runtime_key="ext_docs",
        title="外部文档",
        description="外部知识库",
        transport="streamable_http",
        url="https://mcp.example.com/mcp",
        headers={"Authorization": sample_auth_val},
        lazy_load=True,
        approval_mode="confirm_writes",
        pinned_ip="93.184.216.34",
        host_header="mcp.example.com",
        sni_hostname="mcp.example.com",
    )
    monkeypatch.setenv(EXTERNAL_MCP_PI_ALLOWED_HOSTS_ENV, "mcp.example.com")
    entries, env_vars = build_external_mcp_entries([spec])
    dumped = json.dumps(entries)
    assert "demo-val-xyz" not in dumped
    assert entries["ext_docs"]["exposure"] == "deferred"
    assert entries["ext_docs"]["headers"]["Authorization"] == "${FACHUAN_EXT_MCP_H_0_0}"
    assert env_vars["FACHUAN_EXT_MCP_H_0_0"] == sample_auth_val


def test_pi_external_mcp_entries_default_skips_unpinned_external_mcp(monkeypatch: pytest.MonkeyPatch):
    """pi 客户端无法钉 IP/覆盖 SNI：默认不注入外部 MCP，避免 pi 自行二次解析 DNS 绕过 SSRF。"""
    monkeypatch.delenv(EXTERNAL_MCP_PI_ALLOWED_HOSTS_ENV, raising=False)
    spec = RuntimeExternalMcpSpec(
        id="1",
        name="docs",
        runtime_key="ext_docs",
        title="外部文档",
        description="外部知识库",
        transport="streamable_http",
        url="https://mcp.example.com/mcp",
        headers={},
        lazy_load=True,
        approval_mode="confirm_writes",
        pinned_ip="93.184.216.34",
        host_header="mcp.example.com",
        sni_hostname="mcp.example.com",
    )
    entries, env_vars = build_external_mcp_entries([spec])
    assert entries == {}
    assert env_vars == {}


def test_pi_external_mcp_entries_allowlist_only_injects_listed_hosts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(EXTERNAL_MCP_PI_ALLOWED_HOSTS_ENV, "allowed.example.com")
    allowed = RuntimeExternalMcpSpec(
        id="1",
        name="allowed",
        runtime_key="ext_allowed",
        title="允许",
        description="",
        transport="streamable_http",
        url="https://allowed.example.com/mcp",
        headers={},
        lazy_load=True,
        approval_mode="confirm_writes",
        pinned_ip="93.184.216.34",
        host_header="allowed.example.com",
        sni_hostname="allowed.example.com",
    )
    denied = RuntimeExternalMcpSpec(
        id="2",
        name="denied",
        runtime_key="ext_denied",
        title="拒绝",
        description="",
        transport="sse",
        url="https://denied.example.com/sse",
        headers={},
        lazy_load=True,
        approval_mode="confirm_writes",
        pinned_ip="93.184.216.34",
        host_header="denied.example.com",
        sni_hostname="denied.example.com",
    )
    entries, env_vars = build_external_mcp_entries([allowed, denied])
    assert set(entries) == {"ext_allowed"}
    assert entries["ext_allowed"]["url"] == "https://allowed.example.com/mcp"
    assert env_vars == {}


# ── 3. 全链路 API、Fernet 加密与两级隔离 ──────────────────────────────────


@pytest.mark.django_db
def test_mcp_api_crud_encryption_and_two_tier_permissions(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "apps.agent.services.mcp_servers.validation.validate_outbound_url",
        lambda url, **_kw: SimpleNamespace(
            url=url,
            pinned_ip="93.184.216.34",
            host_header="kb.example.com",
            sni_hostname="kb.example.com",
        ),
    )

    firm_a = LawFirm.objects.create(name="示例律所 A")
    firm_b = LawFirm.objects.create(name="示例律所 B")
    admin_a, client_admin_a = _make_user("mcp_admin_a", firm=firm_a, is_admin=True)
    member_a, client_member_a = _make_user("mcp_member_a", firm=firm_a, is_admin=False)
    _member_b, client_member_b = _make_user("mcp_member_b", firm=firm_b, is_admin=False)

    # 1) 清单包含内置法穿 MCP（默认自动懒加载）
    overview = client_member_a.get(BASE)
    assert overview.status_code == 200
    body = overview.json()
    assert any(item["id"] == "builtin:fachuan" and item["lazy_load"] is True for item in body["builtin_servers"])
    assert body["can_manage_firm"] is False

    # 2) 普通律师不能创建所内共享 MCP（403）
    resp_forbidden = _send(
        client_member_a,
        "post",
        BASE,
        {
            "scope": "law_firm",
            "name": "firm-kb",
            "title": "律所知识库",
            "url": "https://kb.example.com/mcp",
        },
    )
    assert resp_forbidden.status_code == 403

    # 3) 管理员创建所内共享 MCP（带 Bearer 凭证），响应只回脱敏提示、库内为 enc:v1: 密文
    firm_cred = "demo-firm-val-" + "9988"
    resp_firm = _send(
        client_admin_a,
        "post",
        BASE,
        {
            "scope": "law_firm",
            "name": "firm-kb",
            "title": "律所知识库",
            "description": "检索所内外部知识库",
            "transport": "streamable_http",
            "url": "https://kb.example.com/mcp",
            "auth_type": "bearer",
            "secret": firm_cred,
            "lazy_load": True,
            "approval_mode": "confirm_writes",
        },
    )
    assert resp_firm.status_code == 200, resp_firm.content.decode()
    firm_data = resp_firm.json()
    assert firm_data["has_secret"] is True
    assert firm_data["secret_hint"] == "••••9988"
    assert firm_cred not in resp_firm.content.decode()
    firm_server_id = firm_data["id"]

    # 确认物理列确实加密落库
    raw_db_secret = AgentMcpServer.objects.filter(id=firm_server_id).values_list("encrypted_secret", flat=True).first()
    assert raw_db_secret == firm_cred  # EncryptedTextField.from_db_value 自动解密
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT encrypted_secret FROM agent_mcp_server WHERE id = %s", [firm_server_id])
        stored_ciphertext = cursor.fetchone()[0]
    assert str(stored_ciphertext).startswith("enc:v1:")
    assert firm_cred not in str(stored_ciphertext)

    # 4) 同所普通成员可见但不可编辑；关闭只写个人偏好，不影响管理员运行时
    member_list = client_member_a.get(BASE).json()
    assert len(member_list["external_servers"]) == 1
    assert member_list["external_servers"][0]["can_edit"] is False

    resp_toggle = _send(client_member_a, "post", f"{BASE}/{firm_server_id}/toggle", {"enabled": False})
    assert resp_toggle.status_code == 200
    assert resp_toggle.json()["enabled"] is False
    assert AgentMcpPreference.objects.filter(user=member_a, server_id=firm_server_id, enabled=False).exists()
    assert resolve_runtime_servers(member_a.pk) == []
    assert len(resolve_runtime_servers(admin_a.pk)) == 1

    # 5) 跨所律师隔离：看不见也查不到（404 防探测）
    assert client_member_b.get(BASE).json()["external_servers"] == []
    assert _send(client_member_b, "post", f"{BASE}/{firm_server_id}/toggle", {"enabled": False}).status_code == 404

    # 6) 管理员切换为「放开全部权限（免审批）」且不传 secret 保留原密钥
    resp_patch = _send(
        client_admin_a,
        "patch",
        f"{BASE}/{firm_server_id}",
        {"approval_mode": "allow_all", "lazy_load": False},
    )
    assert resp_patch.status_code == 200
    patched = resp_patch.json()
    assert patched["approval_mode"] == "allow_all"
    assert patched["lazy_load"] is False
    assert patched["has_secret"] is True
    assert patched["secret_hint"] == "••••9988"

    specs = resolve_runtime_servers(admin_a.pk)
    assert len(specs) == 1
    assert specs[0].approval_mode == "allow_all"
    assert specs[0].headers["Authorization"] == f"Bearer {firm_cred}"

    # 7) 个人创建 + 删除闭环
    resp_personal = _send(
        client_member_a,
        "post",
        BASE,
        {
            "scope": "lawyer",
            "name": "my-tool",
            "title": "我的工具",
            "url": "https://tool.example.com/sse",
            "transport": "sse",
        },
    )
    assert resp_personal.status_code == 200
    personal_id = resp_personal.json()["id"]
    assert client_member_a.delete(f"{BASE}/{personal_id}").status_code == 200
    assert not AgentMcpServer.objects.filter(id=personal_id).exists()


# ── 4. DNS 重绑定防护：校验结果钉 IP，连接层不再二次解析 ────────────────────


def test_validate_mcp_url_returns_pinned_parts_for_https_and_ipv6():
    https = validate_mcp_url("https://mcp.example.com:443/v1/stream", resolver=lambda _h: ["93.184.216.34"])
    assert https.pinned_ip == "93.184.216.34"
    assert https.host_header == "mcp.example.com"
    assert https.sni_hostname == "mcp.example.com"

    ipv6 = validate_mcp_url("https://[2606:4700::1111]/x", resolver=lambda _h: [])
    assert ipv6.pinned_ip == "2606:4700::1111"
    assert ipv6.host_header == "[2606:4700::1111]"
    assert ipv6.sni_hostname == "2606:4700::1111"


def test_validate_mcp_url_dns_rebinding_mixed_answers_rejected():
    """DNS 轮询里夹带内网地址（首个公网、后续 127.0.0.1）→ 整批答案过检，直接拒绝。"""
    answers = ["93.184.216.34", "127.0.0.1"]
    calls: list[str] = []

    def rebinding(host: str) -> list[str]:
        calls.append(host)
        return answers

    with pytest.raises(McpServerInvalid):
        validate_mcp_url("https://rebind.example.com/mcp", resolver=rebinding)
    assert calls == ["rebind.example.com"]


def test_pinned_transport_rewrites_url_host_and_keeps_host_sni(monkeypatch: pytest.MonkeyPatch):
    seen: list[httpx2.Request] = []

    async def fake_send(self: httpx2.AsyncHTTPTransport, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        seen.append(request)
        return httpx2.Response(200, content=b"ok", request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_send)
    spec = _make_pinned_spec(headers={"Authorization": "Bearer demo-token"})
    factory = make_pinned_client_factory(spec, default_timeout=15.0)

    async def run() -> int:
        async with factory(headers={"X-Extra": "1"}) as client:
            response = await client.post("https://mcp.example.com/mcp?x=1", json={"method": "initialize"})
            return response.status_code

    status = asyncio.run(run())
    assert status == 200
    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == "https://93.184.216.34/mcp?x=1"
    assert request.headers["host"] == "mcp.example.com"
    assert request.headers["authorization"] == "Bearer demo-token"
    assert request.headers["x-extra"] == "1"
    assert request.extensions["sni_hostname"] == "mcp.example.com"


def test_pinned_client_factory_accepts_fastmcp_follow_redirects_kwarg():
    """fastmcp StreamableHttpTransport 会传 follow_redirects=True；工厂必须吞掉且保持不跟随重定向。"""
    spec = _make_pinned_spec()
    factory = make_pinned_client_factory(spec, default_timeout=15.0)
    client = factory(headers={}, timeout=httpx2.Timeout(10.0), follow_redirects=True)
    assert isinstance(client, httpx2.AsyncClient)
    assert client.follow_redirects is False
    assert isinstance(client._transport, PinnedIPAsyncHTTPTransport)
    assert client._transport.pinned_ip == "93.184.216.34"


def test_pinned_transport_rejects_host_mismatch():
    spec = _make_pinned_spec()
    factory = make_pinned_client_factory(spec, default_timeout=15.0)

    async def run() -> None:
        async with factory() as client:
            with pytest.raises(httpx2.ConnectError):
                await client.get("https://evil.example.com/mcp")

    asyncio.run(run())


def test_build_external_toolset_uses_pinned_transport():
    toolset = _build_external_toolset(_make_pinned_spec(transport="streamable_http"))
    transport = toolset.client.transport
    assert transport.httpx_client_factory is not None
    client = transport.httpx_client_factory(headers={}, follow_redirects=True)
    assert isinstance(client._transport, PinnedIPAsyncHTTPTransport)


def test_build_pinned_fastmcp_transport_covers_sse_branch():
    sse = build_pinned_fastmcp_transport(_make_pinned_spec(transport="sse"), default_timeout=15.0)
    streamable = build_pinned_fastmcp_transport(_make_pinned_spec(), default_timeout=15.0)
    assert sse.__class__.__name__ == "SSETransport"
    assert streamable.__class__.__name__ == "StreamableHttpTransport"
    assert sse.httpx_client_factory is not None
    assert streamable.httpx_client_factory is not None


@pytest.mark.django_db
def test_runtime_resolution_carries_pinned_parts_and_rejects_rebinding(monkeypatch: pytest.MonkeyPatch):
    """运行时解析必须把 pinned_ip/host_header/sni_hostname 带进 spec；重绑到内网的域名被跳过。"""
    firm = LawFirm.objects.create(name="钉 IP 测试所")
    user, _client = _make_user("mcp_pin_user", firm=firm, is_admin=True)

    answers = {"good.example.com": ["93.184.216.34"], "rebind.example.com": ["93.184.216.34", "127.0.0.1"]}
    monkeypatch.setattr(
        "apps.core.utils.outbound_guard.resolve_host_ips",
        lambda host, **_kw: [parse_ip(ip) for ip in answers.get(host, [])],
    )
    AgentMcpServer.objects.create(
        scope=AgentMcpServer.Scope.LAWYER,
        name="good",
        title="Good",
        transport=AgentMcpServer.Transport.STREAMABLE_HTTP,
        url="https://good.example.com/mcp",
        lawyer=user,
        law_firm=None,
    )
    AgentMcpServer.objects.create(
        scope=AgentMcpServer.Scope.LAWYER,
        name="rebind",
        title="Rebind",
        transport=AgentMcpServer.Transport.SSE,
        url="https://rebind.example.com/sse",
        lawyer=user,
        law_firm=None,
    )

    specs = resolve_runtime_servers(user.pk)
    assert [spec.name for spec in specs] == ["good"]
    spec = specs[0]
    assert spec.url == "https://good.example.com/mcp"
    assert spec.pinned_ip == "93.184.216.34"
    assert spec.host_header == "good.example.com"
    assert spec.sni_hostname == "good.example.com"


def test_dns_rebinding_second_answer_internal_is_never_used_at_connection(monkeypatch: pytest.MonkeyPatch):
    """首查公网、连接阶段若再查会拿到 127.0.0.1：校验只解析一次，连接钉在已校验公网 IP 上。"""
    answers = ["93.184.216.34", "127.0.0.1", "127.0.0.1"]
    calls: list[str] = []

    def rebinding(host: str, *_args: Any, **_kwargs: Any) -> list[tuple[Any, ...]]:
        calls.append(host)
        ip = answers[min(len(calls) - 1, len(answers) - 1)]
        return [(None, None, None, "", (ip, 0))]

    monkeypatch.setattr("apps.core.utils.outbound_guard.socket.getaddrinfo", rebinding)
    target = validate_mcp_url("https://rebind.example.com/mcp")
    spec = RuntimeExternalMcpSpec(
        id="1",
        name="rebind",
        runtime_key="ext_rebind",
        title="Rebind",
        description="",
        transport="streamable_http",
        url=target.url,
        headers={"Authorization": "Bearer demo-token"},
        lazy_load=True,
        approval_mode="confirm_writes",
        pinned_ip=target.pinned_ip,
        host_header=target.host_header,
        sni_hostname=target.sni_hostname,
    )
    seen: list[httpx2.Request] = []

    async def fake_send(self: httpx2.AsyncHTTPTransport, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        seen.append(request)
        return httpx2.Response(200, content=b"ok", request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_send)
    factory = make_pinned_client_factory(spec, default_timeout=15.0)

    async def run() -> None:
        async with factory() as client:
            await client.get("https://rebind.example.com/mcp")

    asyncio.run(run())
    assert calls == ["rebind.example.com"], "DNS 只能在校验阶段解析一次"
    assert len(seen) == 1
    assert seen[0].url.host == "93.184.216.34"
    assert seen[0].headers["host"] == "rebind.example.com"
    assert seen[0].extensions["sni_hostname"] == "rebind.example.com"


@pytest.mark.django_db
def test_probe_target_carries_pinned_parts(monkeypatch: pytest.MonkeyPatch):
    """测活链路必须把校验结果的 pinned_ip/host_header/sni_hostname 带进 spec。"""
    from apps.agent.services.mcp_servers.service import _load_probe_target

    firm = LawFirm.objects.create(name="测活钉 IP 测试所")
    user, _client = _make_user("mcp_probe_pin_user", firm=firm, is_admin=True)
    server = AgentMcpServer.objects.create(
        scope=AgentMcpServer.Scope.LAWYER,
        name="probe-good",
        title="测活服务",
        transport=AgentMcpServer.Transport.SSE,
        url="https://probe.example.com/sse",
        lawyer=user,
        law_firm=None,
    )
    monkeypatch.setattr(
        "apps.core.utils.outbound_guard.resolve_host_ips",
        lambda host, **_kw: [parse_ip("93.184.216.34")] if host == "probe.example.com" else [],
    )
    _server, spec = _load_probe_target(user, str(server.id))
    assert spec.url == "https://probe.example.com/sse"
    assert spec.pinned_ip == "93.184.216.34"
    assert spec.host_header == "probe.example.com"
    assert spec.sni_hostname == "probe.example.com"


def test_validate_mcp_url_private_dev_switch_still_returns_pinned_parts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FACHUAN_EXTERNAL_MCP_ALLOW_PRIVATE", "1")
    target = validate_mcp_url("http://127.0.0.1:8002/mcp")
    assert target.url == "http://127.0.0.1:8002/mcp"
    assert target.pinned_ip == "127.0.0.1"
    assert target.host_header == "127.0.0.1:8002"
    assert target.sni_hostname == "127.0.0.1"
