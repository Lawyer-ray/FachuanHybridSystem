"""外部 MCP 服务管理与运行时挂载回归单测（验证 / SSRF / Fernet 加密 / 两级权限 / 三档审批 / pi & pydantic-ai 接线）。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import Client

from apps.agent.backends.pydantic_ai_external_mcp import external_tool_needs_approval, is_external_tool_name
from apps.agent.models import AgentMcpPreference, AgentMcpServer
from apps.agent.pi.shared_mcp import build_external_mcp_entries
from apps.agent.services.mcp_servers import McpServerInvalid, RuntimeExternalMcpSpec, resolve_runtime_servers
from apps.agent.services.mcp_servers.validation import (
    mask_secret,
    normalize_slug,
    validate_auth_config,
    validate_extra_headers,
    validate_mcp_url,
)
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

    ok_url = validate_mcp_url("https://mcp.example.com/v1/stream", resolver=lambda _h: ["93.184.216.34"])
    assert ok_url == "https://mcp.example.com/v1/stream"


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
        assert validate_mcp_url(ok, resolver=public) == ok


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


def test_pi_external_mcp_entries_keep_secrets_out_of_json():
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
    )
    entries, env_vars = build_external_mcp_entries([spec])
    dumped = json.dumps(entries)
    assert "demo-val-xyz" not in dumped
    assert entries["ext_docs"]["exposure"] == "deferred"
    assert entries["ext_docs"]["headers"]["Authorization"] == "${FACHUAN_EXT_MCP_H_0_0}"
    assert env_vars["FACHUAN_EXT_MCP_H_0_0"] == sample_auth_val


# ── 3. 全链路 API、Fernet 加密与两级隔离 ──────────────────────────────────


@pytest.mark.django_db
def test_mcp_api_crud_encryption_and_two_tier_permissions(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "apps.agent.services.mcp_servers.validation.validate_outbound_url",
        lambda url, **_kw: SimpleNamespace(url=url),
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
    raw_db_secret = (
        AgentMcpServer.objects.filter(id=firm_server_id).values_list("encrypted_secret", flat=True).first()
    )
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
