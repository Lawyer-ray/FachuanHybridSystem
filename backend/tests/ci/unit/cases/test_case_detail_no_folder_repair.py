"""案件详情页（纯 GET 渲染）不得触发文件夹路径 inode 修复与写库（审计 b-0063-f8）。"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Permission
from django.test import RequestFactory

from apps.cases.admin.case_admin import CaseAdmin
from apps.cases.models import Case
from apps.cases.models.material import CaseFolderBinding
from apps.contracts.models import Contract
from apps.contracts.models.folder_binding import ContractFolderBinding
from apps.organization.models import Lawyer

_REPAIR_TARGET = (
    "apps.cases.services.template.folder_binding_service.CaseFolderBindingService.check_and_repair_contract_path"
)


def _make_case_admin_user(username: str) -> Lawyer:
    """is_admin（行级豁免）+ view_case（Django 模块权限）。"""
    user = Lawyer.objects.create_user(username=username, real_name="管理员", is_staff=True, is_admin=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="cases", codename="view_case"))
    return Lawyer.objects.get(pk=user.pk)  # type: ignore[no-any-return]


@pytest.mark.django_db
class TestCaseDetailViewNoFolderAutoRepair:
    def test_detail_get_does_not_repair_contract_folder_path(self) -> None:
        """GET 详情页：不调用 inode 修复，合同绑定 folder_path 保持不变。"""
        contract = Contract.objects.create(name="详情页路径合同", case_type="civil")
        case = Case.objects.create(name="详情页路径案件", contract=contract)
        CaseFolderBinding.objects.create(case=case, folder_path="/nonexistent/case-folder")
        binding = ContractFolderBinding.objects.create(
            contract=contract,
            folder_path="/nonexistent/contract-folder",
            folder_inode=123456,
            folder_device=654321,
        )
        request = RequestFactory().get(f"/admin/cases/case/{case.pk}/detail/")
        request.user = _make_case_admin_user("detail_repair_admin")

        with patch(_REPAIR_TARGET, side_effect=AssertionError("GET 详情页渲染不应触发合同文件夹路径自动修复")):
            CaseAdmin(Case, AdminSite()).detail_view(request, case.pk)

        binding.refresh_from_db()
        assert binding.folder_path == "/nonexistent/contract-folder"
