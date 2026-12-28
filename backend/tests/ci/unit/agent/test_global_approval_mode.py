"""全局审批模式（默认需审批 ↔ 放开全部权限）API 与策略优先级测试。"""

from __future__ import annotations

import json

import pytest
from django.test import Client

from apps.agent.models import AgentApprovalPolicy
from apps.agent.services.approval.policy import GLOBAL_ALLOW_PATTERN, get_global_approval_mode, lookup_approval_policy
from apps.organization.models import LawFirm, Lawyer

BASE = "/api/v1/agent/approval/mode"
TEST_CRED = "demo-" + "approval-" + "001"


@pytest.mark.django_db
def test_global_approval_mode_toggle_and_precedence():
    firm = LawFirm.objects.create(name="审批测试律所")
    user = Lawyer.objects.create_user(username="approval_mode_user", password=TEST_CRED, law_firm=firm)
    client = Client()
    client.force_login(user)

    # 默认需审批
    resp = client.get(BASE)
    assert resp.status_code == 200
    assert resp.json() == {"mode": "ask", "critical_protected": True}
    assert lookup_approval_policy(user_id=user.pk, tool_name="mcp__fachuan__delete_case") is None

    # 非法值 422
    bad = client.put(BASE, data=json.dumps({"mode": "invalid"}), content_type="application/json")
    assert bad.status_code == 422

    # 切换为 allow_all（放开全部权限）
    on_resp = client.put(BASE, data=json.dumps({"mode": "allow_all"}), content_type="application/json")
    assert on_resp.status_code == 200
    assert on_resp.json() == {"mode": "allow_all", "critical_protected": True}
    assert get_global_approval_mode(user_id=user.pk) == "allow_all"
    assert lookup_approval_policy(user_id=user.pk, tool_name="mcp__fachuan__delete_case") == "allow"

    # 更具体的 deny 规则仍优先于全局 allow_all
    AgentApprovalPolicy.objects.create(
        user=user,
        tool_pattern="delete_case",
        is_prefix=False,
        action=AgentApprovalPolicy.Action.DENY,
    )
    assert lookup_approval_policy(user_id=user.pk, tool_name="mcp__fachuan__delete_case") == "deny"
    assert lookup_approval_policy(user_id=user.pk, tool_name="mcp__fachuan__rewrite_folder_file") == "allow"

    # 恢复默认需审批（只删 * 行，不误删用户具体规则）
    off_resp = client.put(BASE, data=json.dumps({"mode": "ask"}), content_type="application/json")
    assert off_resp.status_code == 200
    assert off_resp.json() == {"mode": "ask", "critical_protected": True}
    assert not AgentApprovalPolicy.objects.filter(user=user, tool_pattern=GLOBAL_ALLOW_PATTERN).exists()
    assert lookup_approval_policy(user_id=user.pk, tool_name="mcp__fachuan__rewrite_folder_file") is None
    assert lookup_approval_policy(user_id=user.pk, tool_name="mcp__fachuan__delete_case") == "deny"
