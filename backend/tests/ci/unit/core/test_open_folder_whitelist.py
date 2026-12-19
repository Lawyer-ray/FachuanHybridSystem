"""「打开文件夹」路径白名单与浏览根同源（覆盖 FOLDER_BROWSE_ROOTS 中的 /mnt 等）。

覆盖:
- apps/core/filesystem/browse_policy.py::is_open_folder_allowed
- 合同/案件 admin 的 open_folder_view：OS 层打开失败如实回传 success=False（HTTP 200）
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from django.http import HttpRequest

from apps.core.filesystem.browse_policy import is_open_folder_allowed


def test_allows_path_under_configured_browse_root(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "mnt"
    target = root / "case-folder"
    target.mkdir(parents=True)
    settings.FOLDER_BROWSE_ROOTS = [str(root)]
    settings.MEDIA_ROOT = str(tmp_path / "media")

    assert is_open_folder_allowed(str(target)) is True


def test_rejects_path_outside_browse_roots(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "mnt"
    root.mkdir()
    outside = tmp_path / "secret"
    outside.mkdir()
    settings.FOLDER_BROWSE_ROOTS = [str(root)]
    settings.MEDIA_ROOT = str(tmp_path / "media")

    assert is_open_folder_allowed(str(outside)) is False


def _post_request() -> HttpRequest:
    request = HttpRequest()
    request.method = "POST"
    return request


def _allowed_settings(tmp_path: Path, settings: Any) -> Path:  # type: ignore[no-untyped-def]
    root = tmp_path / "mnt"
    folder = root / "case-folder"
    folder.mkdir(parents=True)
    settings.FOLDER_BROWSE_ROOTS = [str(root)]
    settings.MEDIA_ROOT = str(tmp_path / "media")
    return folder


def test_contract_open_folder_view_reports_os_failure(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    """合同 admin：OS 层打不开时返回 HTTP 200 + success=False + 原因（不再报假成功）。"""
    from apps.contracts.admin.mixins.display_mixin import ContractDisplayMixin

    folder = _allowed_settings(tmp_path, settings)
    binding = MagicMock(folder_path=str(folder))
    reason = "服务器无图形桌面，请在客户端打开或复制路径"
    admin_self = MagicMock(has_view_permission=MagicMock(return_value=True))

    with (
        patch("apps.contracts.admin.mixins.display_mixin.ensure_admin_contract_access"),
        patch("apps.contracts.models.folder_binding.ContractFolderBinding") as binding_model,
        patch("apps.core.filesystem.browse_policy.open_folder_in_os", return_value=(False, reason)) as open_mock,
    ):
        binding_model.objects.get.return_value = binding
        response = ContractDisplayMixin.open_folder_view(admin_self, _post_request(), 1)

    assert response.status_code == 200
    body = json.loads(response.content)
    assert body["success"] is False
    assert body["error"] == reason
    open_mock.assert_called_once_with(str(folder))


def test_contract_open_folder_view_success(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    from apps.contracts.admin.mixins.display_mixin import ContractDisplayMixin

    folder = _allowed_settings(tmp_path, settings)
    binding = MagicMock(folder_path=str(folder))
    admin_self = MagicMock(has_view_permission=MagicMock(return_value=True))

    with (
        patch("apps.contracts.admin.mixins.display_mixin.ensure_admin_contract_access"),
        patch("apps.contracts.models.folder_binding.ContractFolderBinding") as binding_model,
        patch("apps.core.filesystem.browse_policy.open_folder_in_os", return_value=(True, "")),
    ):
        binding_model.objects.get.return_value = binding
        response = ContractDisplayMixin.open_folder_view(admin_self, _post_request(), 1)

    assert response.status_code == 200
    body = json.loads(response.content)
    assert body["success"] is True
    assert body["folder_path"] == str(folder)


def test_case_open_folder_view_reports_os_failure(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    """案件 admin：同样把 OS 层打开失败回传为 success=False。"""
    from apps.cases.admin.mixins.views_folder_import import CaseAdminFolderImportMixin

    folder = _allowed_settings(tmp_path, settings)
    binding = MagicMock(resolved_folder_path=str(folder))
    reason = "服务器无图形桌面，请在客户端打开或复制路径"
    admin_self = MagicMock(has_view_permission=MagicMock(return_value=True))
    admin_self._ensure_case_access = MagicMock()

    with (
        patch("apps.cases.models.material.CaseFolderBinding") as binding_model,
        patch("apps.core.filesystem.browse_policy.open_folder_in_os", return_value=(False, reason)) as open_mock,
    ):
        binding_model.objects.get.return_value = binding
        response = CaseAdminFolderImportMixin.open_folder_view(admin_self, _post_request(), 1)

    assert response.status_code == 200
    body = json.loads(response.content)
    assert body["success"] is False
    assert body["error"] == reason
    open_mock.assert_called_once_with(str(folder))
