"""Qoder 部署级登录 / 状态端点管理员门禁测试（安全审计 A-12）。

Qoder 账号是全所共用的一份凭据（部署级），但此前 ``GET /qoder/auth``、
``POST /qoder/login``、``GET /qoder/login/{login_id}`` 只校验登录。本文件钉住：

1. 普通登录用户调用三个端点均被 403（``PermissionDenied``）；
2. 管理员可正常查询状态、发起登录与轮询结果。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from apps.agent.api import qoder_auth_api
from apps.core.exceptions import PermissionDenied

pytestmark = pytest.mark.unit


def _user(*, admin: bool) -> Any:
    return SimpleNamespace(pk=1, is_authenticated=True, is_admin=admin, is_superuser=False)


def _request(user: Any, method: str = "get", path: str = "/api/v1/agent/qoder/auth") -> Any:
    request = getattr(RequestFactory(), method)(path)
    request.user = user
    return request


class TestQoderAdminGate:
    def test_auth_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(qoder_auth_api.qoder_login, "is_authenticated", lambda: True)
        request = _request(_user(admin=False))

        with pytest.raises(PermissionDenied) as excinfo:
            qoder_auth_api.qoder_auth(request)

        assert excinfo.value.code == "PERMISSION_DENIED"

    def test_login_start_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        start = AsyncMock()
        monkeypatch.setattr(qoder_auth_api.qoder_login, "start_login", start)
        request = _request(_user(admin=False), method="post", path="/api/v1/agent/qoder/login")

        with pytest.raises(PermissionDenied):
            async_to_sync(qoder_auth_api.qoder_login_start)(request, None)

        start.assert_not_awaited()

    def test_login_status_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            qoder_auth_api.qoder_login,
            "login_status",
            lambda login_id: {"login_id": login_id, "state": "waiting", "url": "https://example.test"},
        )
        request = _request(_user(admin=False), path="/api/v1/agent/qoder/login/L1")

        with pytest.raises(PermissionDenied):
            qoder_auth_api.qoder_login_status(request, "L1")

    def test_admin_auth_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(qoder_auth_api.qoder_login, "is_authenticated", lambda: False)
        monkeypatch.setattr(qoder_auth_api.qoder_accounts, "list_accounts", lambda: [])
        monkeypatch.setattr(qoder_auth_api, "_mode", lambda: "none")
        request = _request(_user(admin=True))

        result = qoder_auth_api.qoder_auth(request)

        assert result.authenticated is False
        assert result.mode == "none"
        assert result.accounts == []
        assert "登录 Qoder" in result.message

    def test_admin_login_start_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        start = AsyncMock(
            return_value={
                "login_id": "L1",
                "state": "waiting",
                "url": "https://qoder.com/device/abc",
                "message": "请在浏览器确认",
                "account": "",
                "account_id": "default",
            }
        )
        monkeypatch.setattr(qoder_auth_api.qoder_login, "start_login", start)
        request = _request(_user(admin=True), method="post", path="/api/v1/agent/qoder/login")
        payload = qoder_auth_api.QoderLoginIn(account_id="")

        result = async_to_sync(qoder_auth_api.qoder_login_start)(request, payload)

        assert result.login_id == "L1"
        assert result.state == "waiting"
        assert result.url == "https://qoder.com/device/abc"
        start.assert_awaited_once_with(None)

    def test_admin_login_status_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            qoder_auth_api.qoder_login,
            "login_status",
            lambda login_id: {
                "login_id": login_id,
                "state": "success",
                "url": "",
                "message": "已登录",
                "account": "qoder-account",
                "account_id": "default",
            },
        )
        request = _request(_user(admin=True), path="/api/v1/agent/qoder/login/L1")

        result = qoder_auth_api.qoder_login_status(request, "L1")

        assert result.state == "success"
        assert result.account == "qoder-account"


class TestQoderByokAdminGate:
    """``GET /agent/qoder/byok`` 是部署级状态（含平台网关地址），仅管理员可见（020-be-agent-1）。"""

    def test_byok_state_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        request = _request(_user(admin=False), path="/api/v1/agent/qoder/byok")

        with pytest.raises(PermissionDenied) as excinfo:
            qoder_auth_api.qoder_byok_state(request)

        assert excinfo.value.code == "PERMISSION_DENIED"

    def test_byok_state_admin_allowed(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        from apps.agent.backends import qoder_accounts

        cfg = tmp_path / "config"
        cfg.mkdir()
        (cfg / "settings.json").write_text('{"providers": {}}', encoding="utf-8")
        monkeypatch.setattr(qoder_accounts, "account_config_dir", lambda account_id: cfg)
        request = _request(_user(admin=True), path="/api/v1/agent/qoder/byok")

        result = qoder_auth_api.qoder_byok_state(request)

        assert result.registered is False
