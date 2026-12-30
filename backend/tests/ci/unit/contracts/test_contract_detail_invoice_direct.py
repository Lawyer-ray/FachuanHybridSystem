"""合同详情页「申请开票」链路口径测试。

申请开票统一走服务端 Playwright 半自动链路（`POST /api/v1/oa-archive/open-invoice`）：
服务端浏览器登录 OA 并进入开票申请页，自动预填 发票类型=普票 / 金额 / 备注，留给律师核对提交。
模板不再按合同是否有律所ID 做本机直开（`window.open` + FapiaoRequestReg 直拼），
也不得在页面里暴露律所ID。本文件验证 detail 页模板恒走 fetch 且无 GUID 注入。
"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Permission
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory

from apps.contracts.admin.contract_admin import ContractAdmin
from apps.contracts.models import Contract
from apps.organization.models import Lawyer

User = Lawyer

_GUID = "e2871487-5c3f-463f-98c8-876f3e11c995"


def _make_admin(username: str) -> Lawyer:
    """is_admin（行级豁免）+ view_contract（Django 模块权限）双重满足。"""
    user = Lawyer.objects.create_user(username=username, real_name="管理员", is_staff=True, is_admin=True)
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="contracts", codename="view_contract"),
    )
    return User.objects.get(pk=user.pk)  # type: ignore[no-any-return]


def _render_detail(contract: Contract, user: Lawyer) -> str:
    request = RequestFactory().get(f"/admin/contracts/contract/{contract.pk}/detail/")

    def _get_response(req: Any) -> HttpResponse:
        return HttpResponse()

    SessionMiddleware(_get_response).process_request(request)  # detail_view 读 session（返回列表筛选）
    request.user = user
    response = ContractAdmin(Contract, AdminSite()).detail_view(request, contract.pk)
    content = getattr(response, "content", None)
    if not content:
        # TemplateResponse 未显式渲染时取渲染结果（detail_view 返回类型标注为 HttpResponse）
        render = getattr(response, "render", None)
        content = render().content if callable(render) else b""
    return (content or b"").decode("utf-8")


@pytest.mark.django_db
class TestInvoiceDirectInjection:
    def test_detail_with_guid_always_uses_server_fetch(self):
        """有律所ID：模板仍走服务端 fetch，不注入 GUID 直开 URL、不暴露律所ID。"""
        contract = Contract.objects.create(
            name="开票直开合同", case_type="civil", law_firm_oa_case_number="2026TEST0001", law_firm_oa_guid=_GUID
        )
        staff = _make_admin("inv_direct_admin")
        html = _render_detail(contract, staff)

        assert "oa-archive/open-invoice" in html
        assert "openInvoicePage" in html
        assert "LAW_FIRM_GUID" not in html
        assert "OA_INVOICE_DIRECT_URL" not in html
        assert "FapiaoRequestReg.aspx?ProjectID=" not in html
        assert _GUID not in html
        # 开票函数体内不得出现 window.open
        assert "window.open(OA_INVOICE" not in html

    def test_detail_without_guid_keeps_fallback(self):
        """无律所ID：同样走服务端 fetch，无 GUID 直开残留。"""
        contract = Contract.objects.create(name="无律所ID合同", case_type="civil")
        staff = _make_admin("inv_fallback_admin")
        html = _render_detail(contract, staff)

        assert "oa-archive/open-invoice" in html
        assert _GUID not in html
        assert "FapiaoRequestReg.aspx?ProjectID=" not in html
