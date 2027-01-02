"""MCP 统一对外网关（P0/P1/P2）完整契约测试。

覆盖三层能力：
- P0：外部入口 ``tools/list`` 安全对齐（隐藏破坏性/高危/未授权写/UI SSE 工具）、
  ``X-Fachuan-Tool-Groups`` 分组裁剪与虚拟子路径 ``/mcp/external/<group>``；
- P1：能力发现三件套（``list_mcp_capabilities`` / ``search_mcp_tools`` /
  ``select_mcp_groups``）、会话级动态激活与 ``notifications/tools/list_changed``、
  元典收口到 ``mcp_sources``（种子迁移 + 多行 key 池 + pi 去重）与租户私有 MCP 隔离；
- P2：数据库令牌 ``ExternalMcpToken``（仅存 SHA-256 哈希、在线吊销、分组作用域、
  风险上限、每分钟限流与每日配额）。
"""

from __future__ import annotations

import asyncio
import importlib
import json
from collections.abc import Mapping
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.agent.models import AgentMcpServer, ExternalMcpToken
from apps.agent.services.external_mcp_tokens import (
    ExternalTokenPrincipal,
    authenticate_db_token,
    check_and_consume_quota,
    create_external_token,
    reset_local_quota_counters,
    revoke_external_token,
)
from apps.core.services.yuandian_settings import API_KEYS_CONFIG_KEY
from apps.enterprise_data.models import McpSource
from apps.enterprise_data.services.mcp_sources import McpSourceSpec, source_api_key, source_api_keys
from mcp_server import external_entry as ee
from mcp_server.identity import request_user_id
from mcp_server.tool_groups import (
    DISCOVERY_TOOLS,
    classify_tool_group,
    clear_session_groups,
    current_mcp_server_session,
    current_mcp_session_id,
    get_session_groups,
    group_aliases_for_tool,
    is_external_unsupported,
    parse_group_header,
    tool_matches_groups,
)
from mcp_server.tools.core.mcp_discovery import list_mcp_capabilities, search_mcp_tools, select_mcp_groups

GOOD_TOKEN = "external-test-token-" + "0" * 16


def _parse_mcp_response(response: Any) -> dict[str, Any]:
    """解析 streamable-http 的 JSON 或 SSE 响应体。"""
    text = response.text.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            payload = line[len("data:") :].strip()
            if payload.startswith("{"):
                return json.loads(payload)
    raise AssertionError(f"无法解析 MCP 响应: {text[:300]}")


# ===================================================================
# 工具分组与外部不支持清单（纯单元测试）
# ===================================================================


class TestToolGroups:
    def test_external_unsupported_detects_ui_and_sse_tools(self) -> None:
        assert is_external_unsupported("ui_page_state") is True
        assert is_external_unsupported("ui_action_batch") is True
        assert is_external_unsupported("ask_user") is True
        assert is_external_unsupported("dispatch_research") is True
        assert is_external_unsupported("list_cases") is False

    def test_external_source_prefix_and_family_aliases(self) -> None:
        assert classify_tool_group("jufa_case__search_cases") == "jufa_case"
        assert {"jufa_case", "jufa", "external_sources"} <= group_aliases_for_tool("jufa_case__search_cases")
        assert tool_matches_groups("jufa_case__search_cases", ("jufa",)) is True
        assert tool_matches_groups("jufa_case__search_cases", ("jufa-case",)) is True
        assert tool_matches_groups("yuandian_law__search_laws", ("yuandian",)) is True
        assert tool_matches_groups("yuandian_law__search_laws", ("external_sources",)) is True
        assert tool_matches_groups("list_cases", ("jufa",)) is False

    def test_parse_group_header_normalizes_and_deduplicates(self) -> None:
        assert parse_group_header("core, jufa-case; cases core") == ("core", "jufa_case", "cases")


# ===================================================================
# P0 + P1：端到端 streamable-http（列表过滤、分组、虚拟子路径、会话激活）
# ===================================================================


class TestExternalUnifiedGatewayE2E:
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
        monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
        monkeypatch.setattr(ee, "_resolve_external_user_id", lambda identity: 7)
        monkeypatch.setattr(identity_mod, "_active_user_exists", _always_active)
        external = ee.build_external_app(mcp)
        internal = identity_mod.RequestAuthMiddleware(mcp.streamable_http_app())
        combined = ee.CombinedASGIApp([(ee.EXTERNAL_PATH, external), (ee.INTERNAL_PATH, internal)])
        with TestClient(combined) as test_client:
            yield test_client
        clear_session_groups()
        monkeypatch.undo()

    @staticmethod
    def _headers(token: str, *, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
        }
        if extra:
            headers.update(extra)
        return headers

    def _init_session(self, client: Any, path: str = ee.EXTERNAL_PATH, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = self._headers(GOOD_TOKEN, extra=extra)
        resp = client.post(
            path,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "external-e2e", "version": "1"},
                },
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text[:300]
        sid = resp.headers.get("mcp-session-id")
        assert sid
        out = dict(headers)
        out["mcp-session-id"] = sid
        return out

    def _list_tool_names(self, client: Any, headers: dict[str, str], *, path: str = ee.EXTERNAL_PATH) -> set[str]:
        resp = client.post(
            path,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text[:300]
        body = _parse_mcp_response(resp)
        tools = body["result"]["tools"]
        return {t["name"] for t in tools}

    def test_external_tools_list_excludes_destructive_writes_and_ui_in_both_full_and_lite(self, client: Any) -> None:
        headers = self._init_session(client)
        full_names = self._list_tool_names(client, headers)
        assert "list_cases" in full_names
        assert full_names >= DISCOVERY_TOOLS
        # 破坏性、写工具、UI 动作、ask_user 绝不能出现在外部 tools/list
        assert not any(name.startswith("delete_") for name in full_names)
        assert not any(name.startswith("ui_") for name in full_names)
        assert "create_case" not in full_names
        assert "ask_user" not in full_names
        assert "dispatch_research" not in full_names

        lite_headers = {**headers, "X-Fachuan-Tool-Tier": "lite"}
        lite_names = self._list_tool_names(client, lite_headers)
        assert lite_names >= DISCOVERY_TOOLS
        assert "list_cases" in lite_names
        assert not any(name.startswith("delete_") for name in lite_names)
        assert not any(name.startswith("ui_") for name in lite_names)
        assert len(lite_names) < len(full_names)

    def test_external_groups_header_and_virtual_subpath_routing(self, client: Any) -> None:
        # 1) X-Fachuan-Tool-Groups 头按域精确过滤
        headers = self._init_session(client)
        reminders_only = self._list_tool_names(client, {**headers, "X-Fachuan-Tool-Groups": "reminders"})
        assert reminders_only >= DISCOVERY_TOOLS
        assert "list_all_reminders" in reminders_only
        assert "list_cases" not in reminders_only

        # 2) 虚拟子路径 /mcp/external/reminders 无需自定义头即可拿到同一干净工具面
        subpath_headers = self._init_session(client, path=f"{ee.EXTERNAL_PATH}/reminders")
        subpath_names = self._list_tool_names(client, subpath_headers, path=f"{ee.EXTERNAL_PATH}/reminders")
        assert subpath_names >= DISCOVERY_TOOLS
        assert "list_all_reminders" in subpath_names
        assert "list_cases" not in subpath_names

    def test_external_session_activation_expands_tools_list_without_leaking_to_other_sessions(self, client: Any) -> None:
        clear_session_groups()
        # 两个并发会话，均带 lite 档
        h1 = self._init_session(client)
        h1_lite = {**h1, "X-Fachuan-Tool-Tier": "lite"}
        h2 = self._init_session(client)
        h2_lite = {**h2, "X-Fachuan-Tool-Tier": "lite"}

        before_1 = self._list_tool_names(client, h1_lite)
        assert "list_lpr_rates" not in before_1

        # 会话 1 调用 select_mcp_groups 激活 reminders 分组
        call_resp = client.post(
            ee.EXTERNAL_PATH,
            json={
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "select_mcp_groups", "arguments": {"groups": ["reminders"], "mode": "add"}},
            },
            headers=h1_lite,
        )
        assert call_resp.status_code == 200
        call_body = _parse_mcp_response(call_resp)
        assert not call_body["result"].get("isError"), call_body

        # 会话 1 的 tools/list 立即出现 reminders 下的只读真名工具（如 list_lpr_rates）
        after_1 = self._list_tool_names(client, h1_lite)
        assert "list_lpr_rates" in after_1
        assert "delete_reminders" not in after_1

        # 会话 2 不受会话 1 影响
        after_2 = self._list_tool_names(client, h2_lite)
        assert "list_lpr_rates" not in after_2

    def test_external_ui_tool_call_is_denied(self, client: Any) -> None:
        headers = self._init_session(client)
        resp = client.post(
            ee.EXTERNAL_PATH,
            json={
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "ask_user", "arguments": {"question": "hi"}},
            },
            headers=headers,
        )
        assert resp.status_code == 200
        body = _parse_mcp_response(resp)
        assert body["result"]["isError"] is True
        assert "内部会话" in body["result"]["content"][0]["text"]


# ===================================================================
# P1：能力发现元工具 + 通知推送 + 租户隔离 + 元典收口
# ===================================================================


class TestDiscoveryMetaTools:
    def test_search_and_capabilities_respect_external_scope(self) -> None:
        principal = ExternalTokenPrincipal(
            user_id=7,
            token_id="db:scope-test",
            source="db",
            allowed_groups=frozenset({"reminders"}),
            max_risk_level="low",
        )
        t_ext = ee.external_request.set(True)
        t_pri = ee.external_principal.set(principal)
        try:
            caps = list_mcp_capabilities(include_sources=False)
            groups = {row["group"] for row in caps["domain_groups"]}
            assert groups <= {"core", "reminders"}
            assert caps["session_context"]["token_allowed_groups"] == ["reminders"]

            # 搜索案件工具在仅授权 reminders 的令牌下返回 0 条业务案件工具
            res_cases = search_mcp_tools(query="list_cases")
            assert all(item["name"] != "list_cases" for item in res_cases["items"])

            # 搜索 reminders 下的只读工具可精准命中
            res_lpr = search_mcp_tools(query="lpr", group="reminders")
            assert any(item["name"] == "list_lpr_rates" for item in res_lpr["items"])
        finally:
            ee.external_principal.reset(t_pri)
            ee.external_request.reset(t_ext)

    def test_select_mcp_groups_triggers_list_changed_and_rejects_out_of_scope(self) -> None:
        clear_session_groups()
        notified: list[bool] = []

        class _FakeSession:
            async def send_tool_list_changed(self) -> None:
                notified.append(True)

        principal = ExternalTokenPrincipal(
            user_id=7,
            token_id="db:scope-notify",
            source="db",
            allowed_groups=frozenset({"reminders"}),
            max_risk_level="low",
        )
        t_ext = ee.external_request.set(True)
        t_pri = ee.external_principal.set(principal)
        t_sid = current_mcp_session_id.set("sess-notify-1")
        t_sess = current_mcp_server_session.set(_FakeSession())
        try:
            out = asyncio.run(select_mcp_groups(groups=["reminders", "cases", "ui"], mode="add"))
            assert out["activated_groups"] == ["reminders"]
            assert out["active_groups"] == ["reminders"]
            assert out["list_changed_sent"] is True
            assert len(notified) == 1
            rejected_names = {item["group"] for item in out["rejected_groups"]}
            assert rejected_names == {"cases", "ui"}
            assert get_session_groups("sess-notify-1") == ("reminders",)

            reset_out = asyncio.run(select_mcp_groups(groups=[], mode="reset"))
            assert reset_out["active_groups"] == []
            assert get_session_groups("sess-notify-1") == ()
        finally:
            current_mcp_server_session.reset(t_sess)
            current_mcp_session_id.reset(t_sid)
            ee.external_principal.reset(t_pri)
            ee.external_request.reset(t_ext)
            clear_session_groups()

    @pytest.mark.django_db
    def test_tenant_mcp_servers_are_isolated_per_lawyer(self) -> None:
        user_model = get_user_model()
        lawyer_a = user_model.objects.create_user(username="mcp_tenant_a", password="x")
        lawyer_b = user_model.objects.create_user(username="mcp_tenant_b", password="x")
        AgentMcpServer.objects.create(
            scope=AgentMcpServer.Scope.LAWYER,
            lawyer=lawyer_a,
            name="private_a",
            title="A律师私有MCP",
            url="https://example.com/mcp-a",
            enabled=True,
            cached_tools=[{"name": "secret_tool_a", "description": "only A"}],
        )
        AgentMcpServer.objects.create(
            scope=AgentMcpServer.Scope.LAWYER,
            lawyer=lawyer_b,
            name="private_b",
            title="B律师私有MCP",
            url="https://example.com/mcp-b",
            enabled=True,
            cached_tools=[{"name": "secret_tool_b", "description": "only B"}],
        )

        tok_a = request_user_id.set(lawyer_a.pk)
        try:
            caps_a = list_mcp_capabilities(include_sources=True)
            names_a = {item["name"] for item in caps_a["tenant_mcp_servers"]}
            assert names_a == {"private_a"}
        finally:
            request_user_id.reset(tok_a)

        tok_b = request_user_id.set(lawyer_b.pk)
        try:
            caps_b = list_mcp_capabilities(include_sources=True)
            names_b = {item["name"] for item in caps_b["tenant_mcp_servers"]}
            assert names_b == {"private_b"}
        finally:
            request_user_id.reset(tok_b)


class TestYuandianSourceUnification:
    @pytest.mark.django_db
    def test_yuandian_seed_migration_is_present_and_disabled_by_default(self) -> None:
        """0004 种子迁移把 4 条元典源灌入并默认全关。

        不能直接断言「迁移已在库里灌好」：同 worker 里若有 transactional_db
        用例收尾 flush，数据迁移写入的行会被清空（--reuse-db 时还会跨运行残留），
        因此像 0003 的 jufa 用例一样，本用例先清表再现场跑一次迁移 forward。
        """
        from django.apps import apps as django_apps

        McpSource.objects.all().delete()
        migration = importlib.import_module("apps.enterprise_data.migrations.0004_seed_yuandian_mcp_sources")
        migration.seed_yuandian_sources(django_apps, None)
        rows = list(McpSource.objects.filter(family="yuandian").order_by("name"))
        names = [r.name for r in rows]
        assert names == ["yuandian-case", "yuandian-company", "yuandian-law", "yuandian-securities"]
        assert all(r.enabled is False for r in rows)
        assert all(r.api_key_config_key == API_KEYS_CONFIG_KEY for r in rows)

    def test_source_api_keys_splits_multiline_and_falls_back_to_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spec = McpSourceSpec(
            name="yuandian-law",
            display_name="元典·法律法规",
            family="yuandian",
            endpoint_url="https://open.chineselaw.com/mcp/law/stream",
            transport="streamable_http",
            api_key_config_key=API_KEYS_CONFIG_KEY,
            tool_prefix="yuandian_law",
            enabled=True,
            risk_level="low",
            timeout_seconds=60,
            page_size_cap=5,
        )
        from apps.core.services import system_config_service as scs

        monkeypatch.setattr(scs.SystemConfigService, "get_value", lambda self, k, default="": "key-1\nkey-2\nkey-1\n")
        assert source_api_keys(spec) == ("key-1", "key-2")
        assert source_api_key(spec) == "key-1"

        # 库里为空时回落环境变量
        monkeypatch.setattr(scs.SystemConfigService, "get_value", lambda self, k, default="": "")
        monkeypatch.setenv("YUANDIAN_API_KEYS", "env-key-a\nenv-key-b")
        assert source_api_keys(spec) == ("env-key-a", "env-key-b")

        # 密文未解开时必须丢弃，不把 enc:v1: 原样发给上游
        monkeypatch.delenv("YUANDIAN_API_KEYS", raising=False)
        monkeypatch.setattr(scs.SystemConfigService, "get_value", lambda self, k, default="": "enc:v1:broken")
        assert source_api_keys(spec) == ()

    def test_shared_mcp_deduplicates_yuandian_when_served_by_shared_mcp(self, monkeypatch: pytest.MonkeyPatch) -> None:
        shared_mcp = importlib.import_module("apps.agent.pi.shared_mcp")
        from apps.core.services import yuandian_settings as ys

        monkeypatch.setattr(ys, "yuandian_mcp_enabled", lambda: True)
        monkeypatch.setattr(ys, "load_yuandian_settings", lambda: ys.YuandianSettings(api_keys=("k1",)))
        monkeypatch.setattr(shared_mcp, "_yuandian_served_by_shared_mcp", lambda: {"law", "case"})

        entries = shared_mcp._build_yuandian_server_entries()
        assert "yuandian-law" not in entries
        assert "yuandian-case" not in entries
        assert "yuandian-company" in entries
        assert "yuandian-securities" in entries


# ===================================================================
# P2：数据库外部令牌（哈希存储、在线吊销、作用域、风险上限、限流与配额）
# ===================================================================


@pytest.mark.django_db
class TestExternalMcpTokenModelAndService:
    def test_create_authenticate_and_revoke_db_token(self) -> None:
        user_model = get_user_model()
        lawyer = user_model.objects.create_user(username="ext_db_lawyer", password="x")

        row, plaintext = create_external_token(
            lawyer=lawyer,
            name="Trae-只读案件",
            allowed_groups=["cases", "jufa-case"],
            max_risk_level="low",
            rate_limit_per_minute=30,
            daily_quota=500,
        )
        # 数据库不存明文
        assert row.token_hash != plaintext
        assert plaintext not in row.token_prefix
        assert len(row.token_hash) == 64

        principal = authenticate_db_token(plaintext)
        assert principal is not None
        assert principal.user_id == lawyer.pk
        assert principal.source == "db"
        assert principal.allowed_groups == frozenset({"cases", "jufa_case"})
        assert principal.max_risk_level == "low"
        assert principal.rate_limit_per_minute == 30
        assert principal.daily_quota == 500

        # 也支持经 external_entry.authenticate_external_token 透明命中
        via_entry = ee.authenticate_external_token(f"Bearer {plaintext}")
        assert via_entry is not None and via_entry.token_id == f"db:{row.id}"

        # 在线立即吊销（免重启）
        revoke_external_token(row)
        assert authenticate_db_token(plaintext) is None
        assert ee.authenticate_external_token(f"Bearer {plaintext}") is None

    def test_expired_or_inactive_lawyer_token_rejected(self) -> None:
        user_model = get_user_model()
        lawyer = user_model.objects.create_user(username="ext_db_exp", password="x")
        _, expired_plain = create_external_token(
            lawyer=lawyer,
            name="已过期",
            expires_at=timezone.now() - timedelta(minutes=5),
        )
        assert authenticate_db_token(expired_plain) is None

        _, active_plain = create_external_token(lawyer=lawyer, name="律师停用测试")
        assert authenticate_db_token(active_plain) is not None
        lawyer.is_active = False
        lawyer.save(update_fields=["is_active"])
        assert authenticate_db_token(active_plain) is None

    def test_scope_and_max_risk_policy_enforcement(self) -> None:
        low_scoped = ExternalTokenPrincipal(
            user_id=1,
            token_id="db:t1",
            source="db",
            allowed_groups=frozenset({"cases"}),
            max_risk_level="low",
        )
        assert ee.is_tool_allowed_for_external("list_cases", principal=low_scoped)[0] is True
        assert ee.is_tool_allowed_for_external("list_mcp_capabilities", principal=low_scoped)[0] is True
        assert ee.is_tool_allowed_for_external("list_all_reminders", principal=low_scoped)[0] is False
        assert ee.is_tool_allowed_for_external("create_case", principal=low_scoped)[0] is False

        medium_token = ExternalTokenPrincipal(
            user_id=1,
            token_id="db:t2",
            source="db",
            allowed_groups=frozenset({"cases"}),
            max_risk_level="medium",
        )
        # 普通写放行，但破坏性/高危/带敏感参数/UI 工具仍坚决拒绝
        assert ee.is_tool_allowed_for_external("create_case", {"title": "测试案件"}, principal=medium_token)[0] is True
        assert ee.is_tool_allowed_for_external("delete_case", {"case_id": 1}, principal=medium_token)[0] is False
        assert ee.is_tool_allowed_for_external("update_case", {"amount": 100}, principal=medium_token)[0] is False
        assert ee.is_tool_allowed_for_external("ui_page_state", principal=medium_token)[0] is False

    def test_rate_limit_and_daily_quota(self) -> None:
        reset_local_quota_counters()
        now = timezone.now()
        rpm_principal = ExternalTokenPrincipal(
            user_id=1,
            token_id=f"db:rpm-{now.timestamp()}",
            source="db",
            rate_limit_per_minute=2,
            daily_quota=0,
        )
        assert check_and_consume_quota(rpm_principal, now=now)[0] is True
        assert check_and_consume_quota(rpm_principal, now=now)[0] is True
        ok, reason = check_and_consume_quota(rpm_principal, now=now)
        assert ok is False
        assert "每分钟限流" in reason

        day_principal = ExternalTokenPrincipal(
            user_id=1,
            token_id=f"db:day-{now.timestamp()}",
            source="db",
            rate_limit_per_minute=0,
            daily_quota=1,
        )
        assert check_and_consume_quota(day_principal, now=now)[0] is True
        ok_day, reason_day = check_and_consume_quota(day_principal, now=now)
        assert ok_day is False
        assert "今日配额" in reason_day


async def _always_active(_user_id: int) -> bool:
    return True
