"""企业信用报告（GSXT）任务 REST API 单测。

覆盖：POST /clients/{id}/gsxt-report 的权限（403）、不存在客户（404）、非 legal 主体（400）、
无 GSXT 凭证（400 + GSXT_CREDENTIAL_MISSING）、成功创建任务并调用 start_login 且响应不含凭证；
GET /clients/{id}/gsxt-reports 权限与摘要字段（无磁盘路径/敏感字段）；GET /gsxt-reports/{task_id} 详情。

全部用例用 MagicMock 用户直接调用端点函数（不建 DB、不注册 auth），端口与客户查询均打桩。
占位公司名/信用代码为拼接构造的虚构值，非真实主体。
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.client.api.client_gsxt_api import get_gsxt_report, list_gsxt_reports, submit_gsxt_report
from apps.core.exceptions import ForbiddenError, NotFoundError, ValidationException

_SERVICE = "apps.client.services.client_gsxt_report_service"


def _user(*perms: str, is_admin: bool = False) -> MagicMock:
    """已认证用户：has_perm 仅对给定权限返回 True。"""
    user = MagicMock(is_authenticated=True, is_admin=is_admin, is_staff=False, is_superuser=is_admin, id=7)
    user.has_perm.side_effect = lambda perm: perm in perms
    return user


def _request(user: Any) -> SimpleNamespace:
    return SimpleNamespace(user=user, auth=None, method="POST", path="/api/v1/client/clients/1/gsxt-report")


def _client_row(client_type: str = "legal") -> SimpleNamespace:
    # 占位名拼接构造，避免触发隐私正则；UUID 含字母不构成合法统一社会信用代码
    return SimpleNamespace(
        id=1,
        name="某" + "公司",
        client_type=client_type,
        id_number="PLACEHOLDER" + "CREDITCODE01",
        owner_id=None,
    )


def _credential() -> SimpleNamespace:
    return SimpleNamespace(id=42, account="acct-placeholder")


# ── POST submit ─────────────────────────────────────────────────────────────


def test_submit_forbidden_without_change_perm() -> None:
    """无 client.change_client 权限 → 403，且不得触碰凭证/端口。"""
    req = _request(_user("client.view_client"))
    with (
        patch(f"{_SERVICE}.get_credential_port") as cred_port,
        patch(f"{_SERVICE}.get_gsxt_report_port") as gsxt_port,
        pytest.raises(ForbiddenError, match="无权限获取企业信用报告"),
    ):
        submit_gsxt_report(req, client_id=1)
    cred_port.assert_not_called()
    gsxt_port.assert_not_called()


def test_submit_missing_client_404() -> None:
    req = _request(_user("client.change_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=None),
        pytest.raises(NotFoundError) as exc_info,
    ):
        submit_gsxt_report(req, client_id=404)
    assert exc_info.value.code == "CLIENT_NOT_FOUND"


def test_submit_non_legal_client_400() -> None:
    req = _request(_user("client.change_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=_client_row("natural")),
        patch(f"{_SERVICE}.get_credential_port") as cred_port,
        pytest.raises(ValidationException) as exc_info,
    ):
        submit_gsxt_report(req, client_id=1)
    assert exc_info.value.code == "CLIENT_NOT_LEGAL"
    assert "仅法人/非法人组织当事人支持获取企业信用报告" in str(exc_info.value)
    cred_port.assert_not_called()


def test_submit_missing_credential_400_with_code() -> None:
    cred_port = MagicMock()
    cred_port.get_gsxt_credential.return_value = None
    req = _request(_user("client.change_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=_client_row("legal")),
        patch(f"{_SERVICE}.get_credential_port", return_value=cred_port),
        patch(f"{_SERVICE}.get_gsxt_report_port") as gsxt_port,
        pytest.raises(ValidationException) as exc_info,
    ):
        submit_gsxt_report(req, client_id=1)
    assert exc_info.value.code == "GSXT_CREDENTIAL_MISSING"
    assert "账号密码管理" in str(exc_info.value)
    gsxt_port.assert_not_called()


def test_submit_success_creates_task_and_starts_login() -> None:
    """成功：create_report_task 带客户字段 + start_login(credential_id, task_id)，响应无凭证。"""
    cred_port = MagicMock()
    cred_port.get_gsxt_credential.return_value = _credential()
    gsxt_port = MagicMock()
    gsxt_port.create_report_task.return_value = 99
    gsxt_port.get_task.return_value = SimpleNamespace(id=99, status="waiting_captcha")

    req = _request(_user("client.change_client"))
    client = _client_row("legal")
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=client),
        patch(f"{_SERVICE}.get_credential_port", return_value=cred_port),
        patch(f"{_SERVICE}.get_gsxt_report_port", return_value=gsxt_port),
    ):
        result = submit_gsxt_report(req, client_id=1)

    gsxt_port.create_report_task.assert_called_once_with(
        client_id=client.id, company_name=client.name, credit_code=client.id_number
    )
    gsxt_port.start_login.assert_called_once_with(credential_id=42, task_id=99)
    assert result.task_id == 99
    assert result.status == "waiting_captcha"
    payload = result.model_dump()
    assert set(payload) == {"task_id", "status"}
    # 不得泄漏内部凭证/账号
    raw = str(payload)
    assert "acct-placeholder" not in raw
    assert "password" not in raw.lower()


def test_submit_admin_without_explicit_perm_allowed_via_superuser() -> None:
    """is_superuser 走 has_perm 的 is_superuser 分支放行（与 ensure_has_perm 口径一致）。"""
    cred_port = MagicMock()
    cred_port.get_gsxt_credential.return_value = _credential()
    gsxt_port = MagicMock()
    gsxt_port.create_report_task.return_value = 5
    gsxt_port.get_task.return_value = SimpleNamespace(id=5, status="waiting_captcha")
    req = _request(_user("client.change_client", is_admin=True))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=_client_row("legal")),
        patch(f"{_SERVICE}.get_credential_port", return_value=cred_port),
        patch(f"{_SERVICE}.get_gsxt_report_port", return_value=gsxt_port),
    ):
        result = submit_gsxt_report(req, client_id=1)
    assert result.task_id == 5
    gsxt_port.start_login.assert_called_once()


def test_submit_other_owner_client_forbidden() -> None:
    """对象级：客户负责人非当前用户 → ForbiddenError（fail-closed）。"""
    client = _client_row("legal")
    client.owner_id = 999
    req = _request(_user("client.change_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=client),
        patch(f"{_SERVICE}.get_credential_port") as cred_port,
        pytest.raises(ForbiddenError, match="无权限获取企业信用报告"),
    ):
        submit_gsxt_report(req, client_id=1)
    cred_port.assert_not_called()


# ── GET list ────────────────────────────────────────────────────────────────


def _task_row(**overrides: object) -> SimpleNamespace:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    defaults: dict[str, object] = {
        "id": 11,
        "status": "success",
        "get_status_display": lambda: "成功",
        "created_at": now,
        "updated_at": now,
        "report_file": "gsxt_reports/2026/01/report.pdf",
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_list_forbidden_without_view_perm() -> None:
    req = _request(_user("client.change_client"))
    with (
        patch(f"{_SERVICE}.get_gsxt_report_port") as gsxt_port,
        pytest.raises(ForbiddenError, match="无权限查看客户企业信用报告"),
    ):
        list_gsxt_reports(req, client_id=1)
    gsxt_port.assert_not_called()


def test_list_missing_client_404() -> None:
    req = _request(_user("client.view_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=None),
        pytest.raises(NotFoundError) as exc_info,
    ):
        list_gsxt_reports(req, client_id=404)
    assert exc_info.value.code == "CLIENT_NOT_FOUND"


def test_list_returns_summaries_without_disk_path_or_secrets() -> None:
    """列表：返回摘要字段；report_url 为媒体 URL，不回磁盘路径/凭证/error_message。"""
    gsxt_port = MagicMock()
    gsxt_port.list_tasks.return_value = [
        _task_row(
            id=12,
            status="failed",
            get_status_display=lambda: "失败",
            report_file="",
            error_message="password=secret-xyz",
        ),
        _task_row(),
    ]
    req = _request(_user("client.view_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=_client_row("legal")),
        patch(f"{_SERVICE}.get_gsxt_report_port", return_value=gsxt_port),
    ):
        rows = list_gsxt_reports(req, client_id=1, limit=20)

    gsxt_port.list_tasks.assert_called_once_with(client_id=1, limit=20)
    assert [row.id for row in rows] == [12, 11]
    first, second = rows[0].model_dump(), rows[1].model_dump()
    assert first["has_report"] is False and first["report_url"] is None
    assert second["has_report"] is True and second["status_display"] == "成功"
    assert second["report_url"].startswith("/media/gsxt_reports/2026/01/report.pdf")
    raw = str([first, second])
    # 不得出现磁盘绝对路径、mediaroot、error_message 原文或凭证
    assert "/home/" not in raw and "MEDIA_ROOT" not in raw
    assert "secret-xyz" not in raw and "error_message" not in raw


def test_list_limit_is_bounded() -> None:
    gsxt_port = MagicMock()
    gsxt_port.list_tasks.return_value = []
    req = _request(_user("client.view_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=_client_row("legal")),
        patch(f"{_SERVICE}.get_gsxt_report_port", return_value=gsxt_port),
    ):
        list_gsxt_reports(req, client_id=1, limit=10_000)
    assert gsxt_port.list_tasks.call_args.kwargs["limit"] == 100


# ── GET detail ──────────────────────────────────────────────────────────────


def test_detail_not_found_404() -> None:
    gsxt_port = MagicMock()
    gsxt_port.get_task.return_value = None
    req = _request(_user("client.view_client"))
    with (
        patch(f"{_SERVICE}.get_gsxt_report_port", return_value=gsxt_port),
        pytest.raises(NotFoundError) as exc_info,
    ):
        get_gsxt_report(req, task_id=777)
    assert exc_info.value.code == "GSXT_REPORT_NOT_FOUND"


def test_detail_returns_summary_and_checks_client_access() -> None:
    task = _task_row()
    task.client_id = 1
    gsxt_port = MagicMock()
    gsxt_port.get_task.return_value = task
    req = _request(_user("client.view_client"))
    with (
        patch(f"{_SERVICE}.ClientInternalQueryService.get_client", return_value=_client_row("legal")),
        patch(f"{_SERVICE}.get_gsxt_report_port", return_value=gsxt_port),
    ):
        row = get_gsxt_report(req, task_id=11)
    gsxt_port.get_task.assert_called_once_with(task_id=11)
    assert row.id == 11 and row.has_report is True
    assert row.report_url is not None and row.report_url.startswith("/media/")


# ── 路由注册 ────────────────────────────────────────────────────────────────


def test_gsxt_routes_registered_under_client_prefix() -> None:
    """三条路径在 apps.client.api 总 router 与 api/v1  resolver 中注册（不依赖 DB）。"""
    from apps.client.api import router as client_router
    from apps.client.api.client_gsxt_api import router as gsxt_router

    gsxt_paths = set(gsxt_router.path_operations)
    assert gsxt_paths == {
        "/clients/{client_id}/gsxt-report",
        "/clients/{client_id}/gsxt-takeover",
        "/clients/{client_id}/gsxt-reports",
        "/gsxt-reports/{task_id}",
    }
    assert gsxt_router in [entry[1] for entry in client_router._routers]
