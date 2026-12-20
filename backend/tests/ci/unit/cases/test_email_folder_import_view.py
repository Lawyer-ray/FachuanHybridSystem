"""邮件文件夹导入 Admin 视图的错误语义测试。

覆盖 backend/apps/cases/admin/mixins/views_folder_import.py::email_folder_import_view：
- 服务层 ValidationException → 400 + 可读文案（而非 500）
- 服务层 NotFoundError → 404（而非 500）
- 请求体不是合法 JSON → 400（而非 500）
- 未预期异常仍 → 500
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.test import RequestFactory

from apps.cases.admin.mixins.views_folder_import import CaseAdminFolderImportMixin
from apps.cases.models import Case
from apps.cases.models.material import CaseFolderBinding
from apps.contracts.models import Contract


def _admin_self() -> Any:
    admin_self = MagicMock(has_view_permission=MagicMock(return_value=True))
    admin_self.has_change_permission = MagicMock(return_value=True)
    admin_self._ensure_case_access = MagicMock()
    return admin_self


def _post_request(payload: Any) -> Any:
    return RequestFactory().post(
        "/admin/cases/case/1/email-folder-import/", data=payload, content_type="application/json"
    )


def _create_case_with_folder(folder: Path) -> int:
    contract = Contract.objects.create(name="视图错误语义测试合同", case_type="civil")
    case = Case.objects.create(name="视图错误语义测试案件", contract=contract)
    CaseFolderBinding.objects.create(case=case, folder_path=str(folder))
    return case.pk


@pytest.mark.django_db
def test_missing_subfolder_returns_400(tmp_path: Path) -> None:
    """服务层 ValidationException（指定文件夹不存在）应回 400 + 可读文案。"""
    folder = tmp_path / "case-folder"
    folder.mkdir()
    case_id = _create_case_with_folder(folder)

    response = CaseAdminFolderImportMixin.email_folder_import_view(
        _admin_self(), _post_request(json.dumps({"subfolder": "no-such-dir"})), case_id
    )

    assert response.status_code == 400
    assert json.loads(response.content)["error"] == "指定文件夹不存在"


@pytest.mark.django_db
def test_empty_subfolder_returns_400(tmp_path: Path) -> None:
    """服务层 ValidationException（文件夹内没有可导入的文件）应回 400 + 可读文案。"""
    folder = tmp_path / "case-folder"
    (folder / "empty-sub").mkdir(parents=True)
    case_id = _create_case_with_folder(folder)

    response = CaseAdminFolderImportMixin.email_folder_import_view(
        _admin_self(), _post_request(json.dumps({"subfolder": "empty-sub"})), case_id
    )

    assert response.status_code == 400
    assert json.loads(response.content)["error"] == "文件夹内没有可导入的文件"


@pytest.mark.django_db
def test_inaccessible_bound_folder_returns_404(tmp_path: Path) -> None:
    """服务层 NotFoundError（案件未绑定可用文件夹）应回 404。"""
    case_id = _create_case_with_folder(tmp_path / "gone-folder")

    response = CaseAdminFolderImportMixin.email_folder_import_view(
        _admin_self(), _post_request(json.dumps({"subfolder": "any-sub"})), case_id
    )

    assert response.status_code == 404
    assert json.loads(response.content)["error"] == "案件未绑定可用文件夹"


@pytest.mark.django_db
def test_malformed_json_body_returns_400(tmp_path: Path) -> None:
    """畸形 JSON 请求体应回 400，而不是 500。"""
    folder = tmp_path / "case-folder"
    folder.mkdir()
    case_id = _create_case_with_folder(folder)

    response = CaseAdminFolderImportMixin.email_folder_import_view(
        _admin_self(), _post_request("{not-json"), case_id
    )

    assert response.status_code == 400
    assert json.loads(response.content)["success"] is False


@pytest.mark.django_db
def test_unexpected_error_still_returns_500(tmp_path: Path) -> None:
    """未预期异常仍走 500 兜底，不外泄内部信息。"""
    folder = tmp_path / "case-folder"
    folder.mkdir()
    case_id = _create_case_with_folder(folder)

    with patch(
        "apps.cases.services.log.email_folder_scan_service.EmailFolderScanService.import_email_folder",
        side_effect=RuntimeError("boom"),
    ):
        response = CaseAdminFolderImportMixin.email_folder_import_view(
            _admin_self(), _post_request(json.dumps({"subfolder": "any-sub"})), case_id
        )

    assert response.status_code == 500
    assert json.loads(response.content)["error"] == "导入失败，请查看服务器日志"
