"""`GET /agent/approvals/pending` 契约（审计 R1 P2-9）：`needs_second_confirmation` 透传。

离线审批入口原来只有 `risk_level`，没有 SSE `approval_request` 里的
`needs_second_confirmation`；原生端只能硬编码 false、靠 critical 补偿。
现在后端由已落库的 `risk_level` 经 `needs_second_confirmation(level)` 同一规则算出，
并在 Ninja Schema（`PendingApprovalOut`）里显式声明——本文件钉住：
1. critical → true；high / medium / low / 空串 / 脏值 → false（不把脏数据误标二次确认）；
2. 响应字段齐全且仍按归属过滤（不泄露他人审批）；
3. OpenAPI 组件 schema 里声明了该布尔字段（消费方从生成物读类型）。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from apps.agent.models import AgentApproval, AgentSession


def _make_user(username: str) -> tuple[Any, Any]:
    """普通（非超管）用户 + 已登录客户端。"""
    from django.test import Client

    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"律所-{username}")
    user = Lawyer.objects.create_user(username=username, password="x-test-12345678", law_firm=firm)
    client = Client()
    client.force_login(user)
    return user, client


@pytest.mark.django_db
def test_pending_approvals_expose_needs_second_confirmation_from_risk_level() -> None:
    """critical → true；high / medium / low（及历史空串/脏值）→ false。"""
    user, client = _make_user("pending-contract")
    session = AgentSession.objects.create(title="离线审批契约", user=user)
    cases = {
        "critical": "mcp__fachuan__clear_all_data",
        "high": "mcp__fachuan__delete_case",
        "medium": "mcp__fachuan__update_case",
        "low": "mcp__fachuan__list_cases",
    }
    for level, tool in cases.items():
        AgentApproval.objects.create(
            approval_id=uuid.uuid4(),
            session=session,
            tool_name=tool,
            risk_level=level,
            status=AgentApproval.Status.PENDING,
        )
    # 历史/脏值：旧记录 risk_level 可能为空串或非枚举文本——不能被误标成需二次确认。
    for level in ("", "bogus", "CRITICAL"):
        AgentApproval.objects.create(
            approval_id=uuid.uuid4(),
            session=session,
            tool_name="mcp__fachuan__legacy",
            risk_level=level,
            status=AgentApproval.Status.PENDING,
        )

    resp = client.get("/api/v1/agent/approvals/pending")
    assert resp.status_code == 200
    rows = resp.json()
    by_tool = {row["tool_name"]: row for row in rows if row["tool_name"] != "mcp__fachuan__legacy"}
    assert by_tool["mcp__fachuan__clear_all_data"]["needs_second_confirmation"] is True
    for tool in ("mcp__fachuan__delete_case", "mcp__fachuan__update_case", "mcp__fachuan__list_cases"):
        assert by_tool[tool]["needs_second_confirmation"] is False, tool

    legacy = [row for row in rows if row["tool_name"] == "mcp__fachuan__legacy"]
    assert len(legacy) == 3
    assert all(row["needs_second_confirmation"] is False for row in legacy)

    # 既有字段不能因加字段丢：离线审批卡片要用它们。
    one = by_tool["mcp__fachuan__clear_all_data"]
    for key in (
        "approval_id",
        "session_id",
        "tool_name",
        "tool_args",
        "risk_level",
        "needs_second_confirmation",
        "created_at",
        "waiter_dead",
    ):
        assert key in one, f"缺少字段 {key}"
    assert one["session_id"] == str(session.session_id)
    assert one["risk_level"] == "critical"


@pytest.mark.django_db
def test_pending_approvals_keep_owner_scoping_and_exclude_decided() -> None:
    """加字段不改归属：只见自己会话的 pending；已决/他人记录不出现。"""
    owner, owner_client = _make_user("pending-owner")
    _, other_client = _make_user("pending-other")
    own_session = AgentSession.objects.create(title="自己的", user=owner)
    other_session = AgentSession.objects.create(title="别人的")
    mine = AgentApproval.objects.create(
        approval_id=uuid.uuid4(), session=own_session, tool_name="mine", risk_level="critical"
    )
    AgentApproval.objects.create(
        approval_id=uuid.uuid4(), session=own_session, tool_name="decided", status=AgentApproval.Status.APPROVED
    )
    AgentApproval.objects.create(approval_id=uuid.uuid4(), session=other_session, tool_name="leak")

    rows = owner_client.get("/api/v1/agent/approvals/pending").json()
    assert [row["approval_id"] for row in rows] == [str(mine.approval_id)]
    assert rows[0]["needs_second_confirmation"] is True

    # 他人一条也看不到
    assert other_client.get("/api/v1/agent/approvals/pending").json() == []


def test_pending_approval_schema_declares_second_confirmation_field() -> None:
    """OpenAPI 组件 schema 里 `PendingApprovalOut.needs_second_confirmation` 是 boolean。"""
    from apps.agent.api.approval_api import PendingApprovalOut

    fields = PendingApprovalOut.model_fields
    assert "needs_second_confirmation" in fields
    # Ninja Schema 是 pydantic 模型；标注应是 bool（可选性有意为必填——端点永远输出该键）
    assert fields["needs_second_confirmation"].annotation is bool
