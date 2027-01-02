"""A-10 回归：`/dashboard/stats` 聚合口径按 `AccessContext` 收窄（2026-12-27 三轮审计）。

此前 `/dashboard/stats` 只对提醒列表做了读范围过滤，`monthly_fee` / `fee_trend` /
`client_count` / `contract_count` / `case_count` / 趋势分布全是全所口径——任意登录
用户都能拿到全所财务与全所案件统计。现在非管理员按案件/合同/收款/提醒读范围过滤
（管理员、`ctx=None` 内部调用、`perm_open_access` 保持全所口径）。

非 DB 用例（`-m 'not django_db'`）：`_is_full_scope` 口径、客户计数对非管理员隐藏、
案件/合同 QuerySet 收窄调用策略。
DB 用例（由 CI `backend-unit-coverage` 运行）：普通用户只看自己可读合同/案件的金额与计数，
管理员仍见全所。
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from apps.core.security.access_context import AccessContext
from apps.core.services.dashboard_service import (
    DashboardService,
    _case_qs_for_ctx,
    _client_count,
    _contract_qs_for_ctx,
    _is_full_scope,
)


def _normal_user() -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, is_admin=False, is_superuser=False, id=101)


def _admin_user() -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, is_admin=True, is_superuser=False, id=1, law_firm_id=None)


class TestIsFullScope:
    def test_none_ctx_is_full_scope(self) -> None:
        assert _is_full_scope(None) is True

    def test_perm_open_access_is_full_scope(self) -> None:
        ctx = AccessContext(user=None, org_access=None, perm_open_access=True)
        assert _is_full_scope(ctx) is True

    def test_admin_and_superuser_are_full_scope(self) -> None:
        admin_ctx = AccessContext(user=_admin_user(), org_access=None)
        superuser = SimpleNamespace(is_authenticated=True, is_admin=False, is_superuser=True)
        assert _is_full_scope(admin_ctx) is True
        assert _is_full_scope(AccessContext(user=superuser, org_access=None)) is True

    def test_normal_user_is_scoped(self) -> None:
        ctx = AccessContext(user=_normal_user(), org_access=None)
        assert _is_full_scope(ctx) is False

    def test_staff_only_is_not_admin(self) -> None:
        """is_staff 只是 Django admin 准入标志，不算管理员（与 is_admin_user 同口径）。"""
        staff = SimpleNamespace(is_authenticated=True, is_admin=False, is_superuser=False, is_staff=True)
        assert _is_full_scope(AccessContext(user=staff, org_access=None)) is False

    def test_unauthenticated_user_is_scoped(self) -> None:
        anon = SimpleNamespace(is_authenticated=False)
        assert _is_full_scope(AccessContext(user=anon, org_access=None)) is False
        assert _is_full_scope(AccessContext(user=None, org_access=None)) is False


class TestClientCountHiddenForNonAdmin:
    def test_non_admin_gets_zero_without_querying(self) -> None:
        """非管理员不暴露全所客户总数（客户端无行级策略，产品口径待确认）。"""
        ctx = AccessContext(user=_normal_user(), org_access=None)
        mock_model = MagicMock()
        with patch("apps.client.models.Client", mock_model):
            assert _client_count(ctx) == 0
        mock_model.objects.count.assert_not_called()

    def test_admin_or_internal_sees_full_count(self) -> None:
        mock_model = MagicMock()
        mock_model.objects.count.return_value = 42
        with patch("apps.client.models.Client", mock_model):
            assert _client_count(None) == 42
            assert _client_count(AccessContext(user=_admin_user(), org_access=None)) == 42
        assert mock_model.objects.count.call_count == 2


class TestQueryScopeWiring:
    def test_case_qs_scoped_via_policy_for_non_admin(self) -> None:
        ctx = AccessContext(user=_normal_user(), org_access={"extra_cases": {7}})
        mock_qs = MagicMock(name="qs")
        policy = MagicMock()
        visible = MagicMock(name="visible")
        visible.values.return_value = ["visible-id-subquery"]
        policy.filter_queryset.return_value = visible

        with patch("apps.cases.services.case.case_access_policy.CaseAccessPolicy", return_value=policy):
            out = _case_qs_for_ctx(mock_qs, ctx)

        policy.filter_queryset.assert_called_once()
        call_args = policy.filter_queryset.call_args.args
        assert call_args[1] is ctx.user
        assert call_args[2] == {"extra_cases": {7}}
        mock_qs.filter.assert_called_once_with(id__in=["visible-id-subquery"])
        assert out is mock_qs.filter.return_value

    def test_contract_qs_scoped_via_policy_for_non_admin(self) -> None:
        ctx = AccessContext(user=_normal_user(), org_access=None)
        mock_qs = MagicMock(name="qs")
        policy = MagicMock()
        visible = MagicMock(name="visible")
        visible.values.return_value = ["visible-contract-subquery"]
        policy.filter_queryset.return_value = visible

        with patch("apps.contracts.services.contract.domain.access_policy.ContractAccessPolicy", return_value=policy):
            out = _contract_qs_for_ctx(mock_qs, ctx)

        policy.filter_queryset.assert_called_once()
        mock_qs.filter.assert_called_once_with(id__in=["visible-contract-subquery"])
        assert out is mock_qs.filter.return_value

    def test_full_scope_does_not_touch_policy(self) -> None:
        mock_qs = MagicMock(name="qs")
        assert _case_qs_for_ctx(mock_qs, None) is mock_qs
        assert _contract_qs_for_ctx(mock_qs, AccessContext(user=_admin_user(), org_access=None)) is mock_qs


@pytest.mark.django_db
class TestDashboardStatsScopeDb:
    def _seed(self) -> dict[str, object]:
        from apps.cases.models import CaseAssignment
        from apps.contracts.models import ContractAssignment, ContractPayment
        from apps.testing.factories import CaseFactory, ContractFactory, LawyerFactory

        lawyer_a = LawyerFactory()
        lawyer_b = LawyerFactory()
        admin = LawyerFactory(is_admin=True)

        contract_a = ContractFactory(name="合同A")
        contract_b = ContractFactory(name="合同B")
        ContractAssignment.objects.create(contract=contract_a, lawyer=lawyer_a, is_primary=True)
        ContractAssignment.objects.create(contract=contract_b, lawyer=lawyer_b, is_primary=True)

        # 用「今天」而非固定日期：DashboardService 的本月费用按 timezone.localdate() 起算，
        # 写死 2026-12-10 会在跨月/跨年后让 monthly_fee 变成 0（时间炸弹）。
        today = timezone.localdate().isoformat()
        ContractPayment.objects.create(contract=contract_a, amount=Decimal("1000"), received_at=today)
        ContractPayment.objects.create(contract=contract_b, amount=Decimal("5000"), received_at=today)

        case_a = CaseFactory(contract=contract_a)
        case_b = CaseFactory(contract=contract_b)
        CaseAssignment.objects.create(case=case_a, lawyer=lawyer_a)
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)
        return {
            "lawyer_a": lawyer_a,
            "lawyer_b": lawyer_b,
            "admin": admin,
            "contract_a": contract_a,
            "contract_b": contract_b,
        }

    def test_non_admin_sees_only_own_fee_and_counts(self) -> None:
        data = self._seed()
        lawyer_a = data["lawyer_a"]
        ctx = AccessContext(user=lawyer_a, org_access=None, perm_open_access=False)

        stats = DashboardService().get_stats(ctx)

        assert Decimal(str(stats["monthly_fee"])) == Decimal("1000")
        assert stats["case_count"] == 1
        assert stats["contract_count"] == 1
        assert stats["client_count"] == 0
        fee_total = sum(Decimal(item["amount"]) for item in stats["fee_trend"])
        assert fee_total == Decimal("1000")

    def test_admin_sees_firm_wide_totals(self) -> None:
        data = self._seed()
        admin = data["admin"]
        ctx = AccessContext(user=admin, org_access=None, perm_open_access=False)

        stats = DashboardService().get_stats(ctx)

        assert Decimal(str(stats["monthly_fee"])) == Decimal("6000")
        assert stats["case_count"] == 2
        assert stats["contract_count"] == 2
        assert stats["client_count"] >= 0

    def test_internal_none_ctx_keeps_full_scope(self) -> None:
        self._seed()
        stats = DashboardService().get_stats()
        assert Decimal(str(stats["monthly_fee"])) == Decimal("6000")
        assert stats["case_count"] == 2
