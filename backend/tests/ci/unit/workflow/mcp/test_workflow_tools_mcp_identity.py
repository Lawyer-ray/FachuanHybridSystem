"""MCP 直连链路的身份重建(Bearer → 律师)与 run 访问校验。

## 背景

workflow 工具直接 ORM 不走 REST。共享 MCP(streamable-http)模式下 pi 以
「当前律师」的 Bearer 调工具,但工具签名的 ``user`` 参数模型永远传不进来,
此前一律 ``None``:归属校验全跳过(IDOR)、审批/创建不留痕。本轮接入
``_resolve_mcp_access``(从 ContextVar Bearer 重建)+ ``_guard_run_access``
(复用 REST 层同一校验服务)。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from apps.organization.models import Lawyer
from mcp_server.client import FachuanApiError


def _mint_token(user_id: int) -> str:
    """本地铸 access token（不查库/不校验 is_active，便于构造停用/已删账号的旧 token）。"""
    from typing import Any

    from ninja_jwt.tokens import AccessToken

    token: Any = AccessToken()
    token["user_id"] = user_id
    return str(token)


@pytest.fixture()
def lawyer(db: Any) -> Lawyer:
    return Lawyer.objects.create_user(username="mcp-identity-lawyer")  # type: ignore[no-untyped-def]


def _set_bearer(token: str) -> None:
    from mcp_server.identity import request_authorization

    request_authorization.set(f"Bearer {token}")


def _clear_bearer() -> None:
    from mcp_server.identity import request_authorization

    request_authorization.set("")


@pytest.mark.asyncio
async def test_no_bearer_returns_anonymous(lawyer: Lawyer) -> None:
    """stdio / 无透传:返回原值(None),维持既有「手工跑 = 服务账号语义」。"""
    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    _clear_bearer()
    assert await _resolve_mcp_access(None, None, False) == (None, None, False)


@pytest.mark.asyncio
async def test_rest_user_passthrough_untouched(lawyer: Lawyer) -> None:
    """REST 调用已传 user:原样返回,不触发 token 解析/查库。"""
    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    _set_bearer("Bearer garbage-that-would-fail-decode")
    assert await _resolve_mcp_access(lawyer, {"team_ids": [1]}, True) == (lawyer, {"team_ids": [1]}, True)
    _clear_bearer()


@pytest.mark.asyncio
async def test_bearer_rebuilds_lawyer(lawyer: Lawyer) -> None:
    """MCP Bearer → 重建出真实律师 + org_access 补算 + PERM_OPEN_ACCESS。

    Lawyer.objects.get 打桩:thread_sensitive=False 的 ORM 跑在独立线程,
    pytest-django 的事务对它不可见(仅测试环境),此处验证的是身份链逻辑
    而非 ORM 本身。
    """
    from ninja_jwt.tokens import AccessToken

    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    _set_bearer(str(AccessToken.for_user(lawyer)))
    try:
        with (
            patch.object(Lawyer.objects, "get", return_value=lawyer),
            patch(
                "apps.organization.middleware.get_or_compute_org_access",
                return_value={"visible_case_ids": [1, 2]},
            ) as org_mock,
            patch("django.conf.settings.PERM_OPEN_ACCESS", True),
        ):
            user, org_access, perm_open = await _resolve_mcp_access(None, None, False)
        assert user == lawyer
        assert org_access == {"visible_case_ids": [1, 2]}
        assert perm_open is True
        org_mock.assert_called_once_with(lawyer)
    finally:
        _clear_bearer()


@pytest.mark.asyncio
async def test_invalid_bearer_fails_closed() -> None:
    """R2-06：解码失败必须显式失败，不得回退匿名跳过 ACL。"""
    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    _set_bearer("Bearer not-a-jwt")
    try:
        with pytest.raises(FachuanApiError, match="身份凭据无效"):
            await _resolve_mcp_access(None, None, False)
    finally:
        _clear_bearer()


@pytest.mark.asyncio
async def test_http_mode_without_bearer_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-06：共享 HTTP 模式无 Bearer 不得按匿名跳过 ACL。"""
    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
    _clear_bearer()
    with pytest.raises(FachuanApiError, match="未收到调用方身份"):
        await _resolve_mcp_access(None, None, False)


# 本用例必须事务型（transaction=True）并显式清理：pytest-asyncio 下 async ORM /
# sync_to_async 走 asgiref 固定执行器线程的独立 DB 连接，不在 pytest-django 的
# 测试事务里，写入会直接提交并逃逸回滚。此前用普通 @pytest.mark.django_db 时
# mcp-inactive-lawyer 残留进测试库，后续同 worker 的
# organization/test_registration_approval.py::test_approve_activates_and_assigns_law_firm
# 会把这条 is_active=False 的行算进 list_pending（R2-06 main CI 偶发红根因）。
@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_inactive_user_bearer_rejected() -> None:
    """R2-06：验签通过但账号已停用 → 拒绝（不得回退匿名）。"""
    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    inactive = await Lawyer.objects.acreate(username="mcp-inactive-lawyer", is_active=False)
    _set_bearer(str(_mint_token(inactive.pk)))
    try:
        with pytest.raises(FachuanApiError, match="不存在或已停用"):
            await _resolve_mcp_access(None, None, False)
    finally:
        _clear_bearer()
        # 双保险：即使 marker 将来被改回非事务型，清理也与写在同一执行器连接上提交。
        await Lawyer.objects.filter(pk=inactive.pk).adelete()


@pytest.mark.django_db
@pytest.mark.asyncio
async def test_deleted_user_bearer_rejected() -> None:
    """R2-06：token 对应账号已被删除 → 拒绝（不得回退匿名）。"""
    from apps.workflow.mcp.workflow_tools import _resolve_mcp_access

    _set_bearer(str(_mint_token(987654321)))
    try:
        with pytest.raises(FachuanApiError, match="不存在或已停用"):
            await _resolve_mcp_access(None, None, False)
    finally:
        _clear_bearer()


@pytest.mark.asyncio
async def test_list_workflows_http_without_bearer_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-06：HTTP 模式无身份调用 list_workflows 必须拒绝，连 ORM 都不能碰。"""
    from apps.workflow.mcp.workflow_tools import list_workflows
    from apps.workflow.models import WorkflowRun

    monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
    _clear_bearer()
    with patch.object(WorkflowRun, "objects") as mock_objects:
        with pytest.raises(FachuanApiError, match="未收到调用方身份"):
            await list_workflows()
    mock_objects.select_related.assert_not_called()


@pytest.mark.asyncio
async def test_start_workflow_http_without_bearer_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-06：HTTP 模式无身份调用 start_workflow 必须拒绝，不得跳过案件 ACL。"""
    from apps.workflow.mcp.workflow_tools import start_workflow
    from apps.workflow.models import WorkflowTemplate

    monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
    _clear_bearer()
    with patch.object(WorkflowTemplate, "objects") as mock_objects:
        with pytest.raises(FachuanApiError, match="未收到调用方身份"):
            await start_workflow("any-slug", case_id=1)
    mock_objects.aget.assert_not_called()


@pytest.mark.asyncio
async def test_guard_run_access_http_without_bearer_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-06：HTTP 模式无身份访问 run 详情/审批/取消/删除必须拒绝。"""
    from apps.workflow.mcp.workflow_tools import _mcp_guard_run_access

    monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
    _clear_bearer()
    with patch(
        "apps.workflow.services.run_access_service.WorkflowRunAccessService.ensure_run_case_access",
        new_callable=AsyncMock,
    ) as guard:
        with pytest.raises(FachuanApiError, match="未收到调用方身份"):
            await _mcp_guard_run_access(1)
    guard.assert_not_called()


@pytest.mark.asyncio
async def test_mcp_guard_skipped_without_bearer() -> None:
    """REST 调用链 / stdio 手工:无 ContextVar Bearer,guard 直接跳过。

    REST 的访问校验在 API 层(``_require_run_case_access``)已做,函数内
    不重复校验——直调本函数的既有测试(audit_round4 等)也不受影响。
    """
    from apps.workflow.mcp.workflow_tools import _mcp_guard_run_access

    _clear_bearer()
    with patch(
        "apps.workflow.services.run_access_service.WorkflowRunAccessService.ensure_run_case_access",
        new_callable=AsyncMock,
    ) as guard:
        await _mcp_guard_run_access(1)
    guard.assert_not_called()


@pytest.mark.asyncio
async def test_mcp_guard_invoked_with_bearer(lawyer: Lawyer) -> None:
    """共享 MCP(有 Bearer):重建身份后走 run 访问校验。"""
    from ninja_jwt.tokens import AccessToken

    from apps.core.security.access_context import AccessContext
    from apps.workflow.mcp.workflow_tools import _mcp_guard_run_access

    _set_bearer(str(AccessToken.for_user(lawyer)))
    try:
        with (
            patch.object(Lawyer.objects, "get", return_value=lawyer),
            patch(
                "apps.workflow.services.run_access_service.WorkflowRunAccessService.ensure_run_case_access",
                new_callable=AsyncMock,
            ) as guard,
        ):
            await _mcp_guard_run_access(42)
        guard.assert_awaited_once()
        _, kwargs = guard.call_args
        assert kwargs["run_id"] == 42
        assert isinstance(kwargs["ctx"], AccessContext)
        assert kwargs["ctx"].user == lawyer
    finally:
        _clear_bearer()


@pytest.mark.asyncio
async def test_get_workflow_detail_guards_with_identity(lawyer: Lawyer) -> None:
    """有 Bearer 时 get_workflow_detail 走 run 访问校验(此前完全无校验,IDOR)。

    不预置 run 数据:guard mock 掉后 aget 抛 DoesNotExist 即可证明
    「guard 先于查询执行」——这正是要断言的顺序。
    """
    from ninja_jwt.tokens import AccessToken

    from apps.workflow.mcp.workflow_tools import get_workflow_detail
    from apps.workflow.models import WorkflowRun

    _set_bearer(str(AccessToken.for_user(lawyer)))
    try:
        with (
            patch.object(Lawyer.objects, "get", return_value=lawyer),
            patch(
                "apps.workflow.services.run_access_service.WorkflowRunAccessService.ensure_run_case_access",
                new_callable=AsyncMock,
            ) as guard,
        ):
            with pytest.raises(WorkflowRun.DoesNotExist):
                await get_workflow_detail(99999)
        guard.assert_awaited_once()
        assert guard.call_args.kwargs["ctx"].user == lawyer
    finally:
        _clear_bearer()
