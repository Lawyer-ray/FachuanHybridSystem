"""全局文件夹模板 / 替换词写端点管理员门禁测试（安全审计 A-06）。

覆盖两层：

1. API 层：普通登录用户调用 create/update/delete 均被 403（``PermissionDenied``），
   管理员调用成功并把当前用户透传给 service；
2. service 层（defense in depth，fail-closed）：`FolderTemplateCommandService` 与
   `PlaceholderService` 的写方法在 ``user`` 缺失或非管理员时直接拒绝。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from apps.core.exceptions import PermissionDenied

pytestmark = pytest.mark.unit


def _user(*, admin: bool) -> Any:
    return SimpleNamespace(pk=1, is_authenticated=True, is_admin=admin, is_superuser=False)


def _request(user: Any, path: str) -> Any:
    request = RequestFactory().post(path)
    request.user = user
    return request


def _boom_service() -> Any:
    raise AssertionError("非管理员请求不应构建/调用全局配置 service")


class _FolderTemplateServiceStub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, Any]] = []

    def create_template_from_dict(self, data: dict[str, Any], *, user: Any = None) -> Any:
        self.calls.append(("create", data, user))
        return SimpleNamespace(name=str(data.get("name") or ""), id=7)

    def update_template_from_dict(self, template_id: int, data: dict[str, Any], *, user: Any = None) -> Any:
        self.calls.append(("update", (template_id, data), user))
        return SimpleNamespace(name="更新后", id=template_id)

    def delete_template(self, template_id: int, *, user: Any = None) -> bool:
        self.calls.append(("delete", template_id, user))
        return True


class _PlaceholderServiceStub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, Any]] = []

    def create_placeholder(self, **kwargs: Any) -> Any:
        self.calls.append(("create", kwargs, kwargs.get("user")))
        return SimpleNamespace(id=11, key=kwargs["key"])

    def update_placeholder(self, **kwargs: Any) -> Any:
        self.calls.append(("update", kwargs, kwargs.get("user")))
        return SimpleNamespace(id=kwargs["placeholder_id"], key=kwargs.get("key") or "k")

    def delete_placeholder(self, placeholder_id: int, *, user: Any = None) -> bool:
        self.calls.append(("delete", placeholder_id, user))
        return True


class TestFolderTemplateApiAdminGate:
    def test_create_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import folder_template_api

        monkeypatch.setattr(folder_template_api, "_get_folder_template_service", _boom_service)
        request = _request(_user(admin=False), "/api/v1/documents/folder-templates")
        payload = folder_template_api.FolderTemplateIn(name="越权模板")

        with pytest.raises(PermissionDenied) as excinfo:
            async_to_sync(folder_template_api.create_folder_template)(request, payload)

        assert excinfo.value.code == "PERMISSION_DENIED"

    def test_update_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import folder_template_api

        monkeypatch.setattr(folder_template_api, "_get_folder_template_service", _boom_service)
        request = _request(_user(admin=False), "/api/v1/documents/folder-templates/1")
        payload = folder_template_api.FolderTemplateUpdate(name="被篡改")

        with pytest.raises(PermissionDenied):
            async_to_sync(folder_template_api.update_folder_template)(request, 1, payload)

    def test_delete_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import folder_template_api

        monkeypatch.setattr(folder_template_api, "_get_folder_template_service", _boom_service)
        request = _request(_user(admin=False), "/api/v1/documents/folder-templates/1")

        with pytest.raises(PermissionDenied):
            async_to_sync(folder_template_api.delete_folder_template)(request, 1)

    def test_admin_create_update_delete_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import folder_template_api

        stub = _FolderTemplateServiceStub()
        admin = _user(admin=True)
        monkeypatch.setattr(folder_template_api, "_get_folder_template_service", lambda: stub)

        created = async_to_sync(folder_template_api.create_folder_template)(
            _request(admin, "/api/v1/documents/folder-templates"),
            folder_template_api.FolderTemplateIn(name="管理员模板"),
        )
        updated = async_to_sync(folder_template_api.update_folder_template)(
            _request(admin, "/api/v1/documents/folder-templates/1"),
            1,
            folder_template_api.FolderTemplateUpdate(name="更新后"),
        )
        deleted = async_to_sync(folder_template_api.delete_folder_template)(
            _request(admin, "/api/v1/documents/folder-templates/1"), 1
        )

        assert created.name == "管理员模板"
        assert updated.name == "更新后"
        assert deleted["success"] is True
        assert [call[0] for call in stub.calls] == ["create", "update", "delete"]
        assert all(call[2] is admin for call in stub.calls)


class TestPlaceholderApiAdminGate:
    def test_create_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import placeholder_api

        monkeypatch.setattr(placeholder_api, "_get_placeholder_service", _boom_service)
        request = _request(_user(admin=False), "/api/v1/documents/placeholders")
        payload = placeholder_api.PlaceholderIn(key="{{越权}}", display_name="越权")

        with pytest.raises(PermissionDenied) as excinfo:
            async_to_sync(placeholder_api.create_placeholder)(request, payload)

        assert excinfo.value.code == "PERMISSION_DENIED"

    def test_update_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import placeholder_api

        monkeypatch.setattr(placeholder_api, "_get_placeholder_service", _boom_service)
        request = _request(_user(admin=False), "/api/v1/documents/placeholders/1")
        payload = placeholder_api.PlaceholderUpdate(display_name="篡改")

        with pytest.raises(PermissionDenied):
            async_to_sync(placeholder_api.update_placeholder)(request, 1, payload)

    def test_delete_non_admin_denied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import placeholder_api

        monkeypatch.setattr(placeholder_api, "_get_placeholder_service", _boom_service)
        request = _request(_user(admin=False), "/api/v1/documents/placeholders/1")

        with pytest.raises(PermissionDenied):
            async_to_sync(placeholder_api.delete_placeholder)(request, 1)

    def test_admin_create_update_delete_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.documents.api import placeholder_api

        stub = _PlaceholderServiceStub()
        admin = _user(admin=True)
        monkeypatch.setattr(placeholder_api, "_get_placeholder_service", lambda: stub)

        created = async_to_sync(placeholder_api.create_placeholder)(
            _request(admin, "/api/v1/documents/placeholders"),
            placeholder_api.PlaceholderIn(key="{{管理员}}", display_name="管理员"),
        )
        updated = async_to_sync(placeholder_api.update_placeholder)(
            _request(admin, "/api/v1/documents/placeholders/11"),
            11,
            placeholder_api.PlaceholderUpdate(display_name="更新"),
        )
        deleted = async_to_sync(placeholder_api.delete_placeholder)(
            _request(admin, "/api/v1/documents/placeholders/11"), 11
        )

        assert created.key == "{{管理员}}"
        assert updated.id == 11
        assert deleted["success"] is True
        assert [call[0] for call in stub.calls] == ["create", "update", "delete"]
        assert all(call[2] is admin for call in stub.calls)


class TestServiceLayerDefenseInDepth:
    @pytest.mark.django_db
    def test_folder_template_command_rejects_missing_or_non_admin_user(self) -> None:
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        svc = FolderTemplateCommandService(
            repo=MagicMock(),
            validation_service=MagicMock(),
            structure_rules=MagicMock(),
        )
        non_admin = _user(admin=False)

        with pytest.raises(PermissionDenied):
            svc.create_template(name="x", case_type="civil", case_stage="trial", structure={}, user=None)
        with pytest.raises(PermissionDenied):
            svc.update_structure(template_id=1, structure={}, user=None)
        with pytest.raises(PermissionDenied):
            svc.delete_template(template_id=1, user=None)
        with pytest.raises(PermissionDenied):
            svc.create_template_from_dict(data={"name": "x"}, user=non_admin)
        with pytest.raises(PermissionDenied):
            svc.update_template_from_dict(template_id=1, data={"name": "x"}, user=non_admin)

    @pytest.mark.django_db
    def test_placeholder_service_rejects_missing_or_non_admin_user(self) -> None:
        from apps.documents.services.placeholders.placeholder_service import PlaceholderService

        svc = PlaceholderService()
        non_admin = _user(admin=False)

        with pytest.raises(PermissionDenied):
            svc.create_placeholder(key="k", display_name="d", user=None)
        with pytest.raises(PermissionDenied):
            svc.register_placeholder("k", "d", user=non_admin)
        with pytest.raises(PermissionDenied):
            svc.update_placeholder(placeholder_id=1, key="k", user=None)
        with pytest.raises(PermissionDenied):
            svc.delete_placeholder(placeholder_id=1, user=non_admin)
        with pytest.raises(PermissionDenied):
            svc.bulk_update_placeholders([{"key": "k"}], user=None)
