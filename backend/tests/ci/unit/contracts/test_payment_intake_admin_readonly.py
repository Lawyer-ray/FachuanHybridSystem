"""PaymentIntakeAdmin 只读口径测试。

模块 docstring 承诺「不提供『直接改状态』的自由编辑（财务数据要留痕）」：人工裁定的
唯一写入链是 confirm_intake（建 ContractPayment + 写 ContractFinanceLog）。后台若把这些
字段渲染成可提交输入，有 change 权限就能绕开整条服务链改财务字段。
"""

from __future__ import annotations

from django.contrib.admin.helpers import flatten_fieldsets
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django.test import RequestFactory

from apps.contracts.admin.payment_intake_admin import PaymentIntakeAdmin
from apps.contracts.models import PaymentIntake

User = get_user_model()

#: 人工裁定字段：后台一律只读，裁定只能走确认服务
DECISION_FIELDS = ("status", "confirmed_contract", "confirmed_by", "confirmed_at", "payment", "decision_note")


def _request() -> HttpRequest:
    request = RequestFactory().get("/admin/contracts/paymentintake/1/change/")
    request.user = User(is_superuser=True, is_staff=True)
    return request


def _admin() -> PaymentIntakeAdmin:
    return PaymentIntakeAdmin(PaymentIntake, AdminSite())


class TestPaymentIntakeAdminReadOnly:
    def test_decision_fields_are_readonly(self) -> None:
        """仍要在排查视图里展示，但走只读展示而不是输入框。"""
        readonly = _admin().get_readonly_fields(_request(), PaymentIntake())
        flattened = flatten_fieldsets(_admin().get_fieldsets(_request(), PaymentIntake()))
        for field in DECISION_FIELDS:
            assert field in readonly
            assert field in flattened

    def test_decision_fields_not_submittable_in_change_form(self) -> None:
        """change 页表单里不得出现人工裁定字段，否则 POST 能直接改财务字段。"""
        form_class = _admin().get_form(_request(), obj=PaymentIntake())
        for field in DECISION_FIELDS:
            assert field not in form_class.base_fields
