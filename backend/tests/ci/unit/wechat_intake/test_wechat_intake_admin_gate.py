"""微信来件端点管理员门禁与配置脱敏测试（安全审计 A-05）。

三个部署级端点（config / scan / records）此前仅挂 ``JWTOrSessionAuth``，任意登录
用户都能读取全所客户来件台账并触发全局扫描；本文件钉住：

1. 普通登录用户调用三个端点均被 403（``PermissionDenied``），且不会构建 service；
2. 管理员可正常访问；``config`` 不回传本机绝对路径与内部审查用户名。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from apps.core.exceptions import PermissionDenied
from apps.wechat_intake.api import intake_api

pytestmark = pytest.mark.unit


def _user(*, admin: bool) -> Any:
    return SimpleNamespace(pk=1, is_authenticated=True, is_admin=admin, is_superuser=False)


def _request(user: Any, path: str = "/api/v1/wechat-intake/config") -> Any:
    request = RequestFactory().get(path)
    request.user = user
    return request


class _ConfigStub:
    def config(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "messages_path": "/Users/secret-user/Library/Application Support/WeChatMonitor/messages.jsonl",
            "messages_path_exists": True,
            "auto_review": True,
            "review_user": "internal_reviewer_account",
        }


class _ScanStub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def scan(self, *, user: Any = None, limit: int = 500, dry_run: bool = False) -> dict[str, Any]:
        self.calls.append({"user": user, "limit": limit, "dry_run": dry_run})
        return {
            "total_file_messages": 1,
            "processed": 1,
            "filed": 1,
            "items": [
                {
                    "id": 1,
                    "message_key": "wxid|1|a.docx",
                    "username": "wxid",
                    "local_id": 1,
                    "file_title": "a.docx",
                    "file_path": "/tmp/a.docx",
                    "file_ext": "docx",
                    "message_timestamp": 1,
                    "status": "filed",
                    "created_at": "2026-01-01T00:00:00",
                }
            ],
        }


class _RecordsStub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def list_records(self, limit: int = 50, status: str | None = None) -> dict[str, Any]:
        self.calls.append({"limit": limit, "status": status})
        return {"total": 0, "items": []}


def _boom_service() -> Any:
    raise AssertionError("非管理员请求不应构建/调用微信来件 service")


class TestWeChatIntakeAdminGate:
    def test_config_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(intake_api, "_get_intake_service", _boom_service)
        request = _request(_user(admin=False))

        with pytest.raises(PermissionDenied) as excinfo:
            async_to_sync(intake_api.get_wechat_intake_config)(request)

        assert excinfo.value.code == "PERMISSION_DENIED"
        assert "管理员" in str(excinfo.value.message)

    def test_scan_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(intake_api, "_get_intake_service", _boom_service)
        request = _request(_user(admin=False), path="/api/v1/wechat-intake/scan")

        with pytest.raises(PermissionDenied) as excinfo:
            async_to_sync(intake_api.scan_wechat_intake)(request, None)

        assert excinfo.value.code == "PERMISSION_DENIED"

    def test_records_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(intake_api, "_get_intake_service", _boom_service)
        request = _request(_user(admin=False), path="/api/v1/wechat-intake/records")

        with pytest.raises(PermissionDenied) as excinfo:
            async_to_sync(intake_api.list_wechat_intake_records)(request)

        assert excinfo.value.code == "PERMISSION_DENIED"

    def test_admin_config_redacts_local_path_and_review_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(intake_api, "_get_intake_service", lambda: _ConfigStub())
        request = _request(_user(admin=True))

        result = async_to_sync(intake_api.get_wechat_intake_config)(request)
        payload = result.dict()

        assert payload["enabled"] is True
        assert payload["messages_path_exists"] is True
        assert payload["auto_review"] is True
        # A-05：本机绝对路径与内部审查用户名不得下发
        assert payload["messages_path"] == ""
        assert payload["review_user"] == ""
        assert "secret-user" not in str(payload)
        assert "internal_reviewer_account" not in str(payload)

    def test_admin_records_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stub = _RecordsStub()
        monkeypatch.setattr(intake_api, "_get_intake_service", lambda: stub)
        request = _request(_user(admin=True), path="/api/v1/wechat-intake/records")

        result = async_to_sync(intake_api.list_wechat_intake_records)(request, limit=10, status="filed")

        assert result["total"] == 0
        assert result["items"] == []
        assert stub.calls == [{"limit": 10, "status": "filed"}]

    def test_admin_scan_success_passes_admin_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stub = _ScanStub()
        admin = _user(admin=True)
        monkeypatch.setattr(intake_api, "_get_intake_service", lambda: stub)
        request = _request(admin, path="/api/v1/wechat-intake/scan")
        payload = intake_api.WeChatIntakeScanIn(limit=20, dry_run=True)

        result = async_to_sync(intake_api.scan_wechat_intake)(request, payload)

        assert result["processed"] == 1
        assert result["items"][0]["message_key"] == "wxid|1|a.docx"
        assert stub.calls == [{"user": admin, "limit": 20, "dry_run": True}]
