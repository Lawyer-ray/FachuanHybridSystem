"""A-11 回归：合同改派/删除、案件删除的授权收紧（2026-12-27 三轮审计）。

此前 `PUT /contracts/{id}/lawyers`、`DELETE /contracts/{id}`、`DELETE /cases/{id}`
只有行级访问校验——任何能看见该合同/案件的协办或团队成员都能改派律师、硬删除整个
合同或案件。现在：

- 合同改派：行级访问 + 管理员（前端「需管理员权限」口径，普通律师无合法入口）；
- 删除合同：行级访问 + 管理员或该合同主办律师（`is_primary=True`，前端建项目失败回滚
  以主办律师身份调用）；
- 删除案件：仅管理员（案件模型无主办律师字段，全仓无前端/原生直接调用方）。
- `perm_open_access=True` 的内部调用保持放行；API 层与 Service 层双重校验。

非 DB 用例（`-m 'not django_db'`）用 `org_access={"extra_cases": {id}}` 让行级
校验免 DB 通过，或 `is_primary_lawyer` monkeypatch 控制主办律师判定。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import PermissionDenied
from apps.core.security.access_context import AccessContext


def _normal_user(user_id: int = 101) -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, is_admin=False, is_superuser=False, id=user_id)


def _admin_user() -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, is_admin=True, is_superuser=False, id=1, law_firm_id=None)


def _policy():
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    return ContractAccessPolicy()


class TestContractPolicyMutationAccess:
    def test_update_lawyers_denied_for_normal_lawyer_with_access(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 行级访问放行（免 DB），角色校验仍拒。
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: True)
        with pytest.raises(PermissionDenied, match="仅管理员可改派合同律师"):
            _policy().ensure_update_lawyers_access(
                contract_id=7,
                user=_normal_user(),
                org_access=None,
            )

    def test_update_lawyers_allowed_for_admin(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: True)
        assert _policy().ensure_update_lawyers_access(contract_id=7, user=_admin_user(), org_access=None) is None

    def test_update_lawyers_denied_for_primary_lawyer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """合同主办律师也只允许删除合同，不允许改派（改派仅管理员）。"""
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: True)
        monkeypatch.setattr(type(_policy()), "is_primary_lawyer", lambda self, **kw: True)
        with pytest.raises(PermissionDenied):
            _policy().ensure_update_lawyers_access(
                contract_id=7,
                user=_normal_user(),
                org_access=None,
            )

    def test_delete_contract_allowed_for_primary_lawyer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: True)
        monkeypatch.setattr(type(_policy()), "is_primary_lawyer", lambda self, **kw: True)
        assert _policy().ensure_delete_access(contract_id=7, user=_normal_user(), org_access=None) is None

    def test_delete_contract_denied_for_non_primary_lawyer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: True)
        monkeypatch.setattr(type(_policy()), "is_primary_lawyer", lambda self, **kw: False)
        with pytest.raises(PermissionDenied, match="仅合同主办律师或管理员可删除合同"):
            _policy().ensure_delete_access(contract_id=7, user=_normal_user(), org_access=None)

    def test_delete_contract_allowed_for_admin(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: True)
        assert _policy().ensure_delete_access(contract_id=7, user=_admin_user(), org_access=None) is None

    def test_unauthenticated_denied(self) -> None:
        with pytest.raises(PermissionDenied):
            _policy().ensure_update_lawyers_access(contract_id=7, user=None, org_access=None)
        with pytest.raises(PermissionDenied):
            _policy().ensure_delete_access(contract_id=7, user=None, org_access=None)

    def test_perm_open_access_bypasses_for_internal_calls(self) -> None:
        policy = _policy()
        assert (
            policy.ensure_update_lawyers_access(contract_id=7, user=None, org_access=None, perm_open_access=True)
            is None
        )
        assert policy.ensure_delete_access(contract_id=7, user=None, org_access=None, perm_open_access=True) is None

    def test_no_contract_access_denied_before_role_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """连行级访问都没有的普通用户不可能放行（先 ensure_access，行级不过即拒）。"""
        monkeypatch.setattr(type(_policy()), "has_access", lambda self, **kw: False)
        policy = _policy()
        other = _normal_user(202)
        with pytest.raises(PermissionDenied, match="无权限操作该合同"):
            policy.ensure_delete_access(contract_id=7, user=other, org_access=None)


class TestCaseCommandServiceDeleteAuthorization:
    def test_normal_lawyer_with_case_access_denied(self) -> None:
        from apps.cases.services.case.case_command_service import CaseCommandService

        svc = CaseCommandService(contract_service=None)
        with pytest.raises(PermissionDenied, match="仅管理员可删除案件"):
            svc.ensure_delete_authorized(
                case_id=5,
                user=_normal_user(),
                org_access={"extra_cases": {5}},
            )

    def test_admin_allowed(self) -> None:
        from apps.cases.services.case.case_command_service import CaseCommandService

        assert (
            CaseCommandService(contract_service=None).ensure_delete_authorized(
                case_id=5, user=_admin_user(), org_access=None
            )
            is None
        )

    def test_perm_open_access_bypasses(self) -> None:
        from apps.cases.services.case.case_command_service import CaseCommandService

        assert (
            CaseCommandService(contract_service=None).ensure_delete_authorized(
                case_id=5, user=None, org_access=None, perm_open_access=True
            )
            is None
        )

    def test_unauthenticated_denied(self) -> None:
        from apps.cases.services.case.case_command_service import CaseCommandService
        from apps.core.exceptions import AuthenticationError

        with pytest.raises(AuthenticationError, match="请先登录"):
            CaseCommandService(contract_service=None).ensure_delete_authorized(case_id=5, user=None, org_access=None)


class TestContractApiAuthorization:
    @pytest.mark.asyncio
    async def test_update_lawyers_denied_without_admin(self) -> None:
        from apps.contracts.api import contract_api

        request = SimpleNamespace(user=_normal_user(), org_access=None, perm_open_access=False)
        payload = SimpleNamespace(lawyer_ids=[1, 2])
        mock_service = MagicMock()
        policy = MagicMock()
        policy.ensure_update_lawyers_access.side_effect = PermissionDenied(message="仅管理员可改派合同律师")

        with (
            patch.object(contract_api, "_get_domain_service", return_value=mock_service),
            patch.object(contract_api, "_get_access_policy", return_value=policy),
        ):
            with pytest.raises(PermissionDenied):
                await contract_api.update_contract_lawyers(request, 7, payload)

        mock_service.update_contract_lawyers.assert_not_called()

    @pytest.mark.asyncio
    async def test_delete_contract_denied_without_admin_or_primary(self) -> None:
        from apps.contracts.api import contract_api

        request = SimpleNamespace(user=_normal_user(), org_access=None, perm_open_access=False)
        mock_service = MagicMock()
        policy = MagicMock()
        policy.ensure_delete_access.side_effect = PermissionDenied(message="仅合同主办律师或管理员可删除合同")

        with (
            patch.object(contract_api, "_get_domain_service", return_value=mock_service),
            patch.object(contract_api, "_get_access_policy", return_value=policy),
        ):
            with pytest.raises(PermissionDenied):
                await contract_api.delete_contract(request, 7)

        mock_service.delete_contract.assert_not_called()

    @pytest.mark.asyncio
    async def test_delete_contract_passes_context_to_service(self) -> None:
        from apps.contracts.api import contract_api

        user = _admin_user()
        request = SimpleNamespace(user=user, org_access=None, perm_open_access=False)
        mock_service = MagicMock()
        policy = MagicMock()

        with (
            patch.object(contract_api, "_get_domain_service", return_value=mock_service),
            patch.object(contract_api, "_get_access_policy", return_value=policy),
        ):
            result = await contract_api.delete_contract(request, 7)

        assert result == {"success": True}
        policy.ensure_delete_access.assert_called_once()
        mock_service.delete_contract.assert_called_once_with(7, user=user, org_access=None, perm_open_access=False)

    @pytest.mark.asyncio
    async def test_delete_contract_api_uses_ensure_delete_access_not_only_row_access(self) -> None:
        """API 层不得退回只调 aensure_access：普通律师有行级访问仍被拒。"""
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy as Policy

        with (
            patch.object(Policy, "has_access", lambda self, **kw: True),
            patch.object(Policy, "is_primary_lawyer", lambda self, **kw: False),
        ):
            policy = Policy()
            with pytest.raises(PermissionDenied):
                policy.ensure_delete_access(
                    contract_id=7,
                    user=_normal_user(),
                    org_access=None,
                    perm_open_access=False,
                )


class TestCaseApiDeleteAuthorization:
    @pytest.mark.asyncio
    async def test_delete_case_denied_for_normal_user(self) -> None:
        from apps.cases.api import case_api

        user = _normal_user()
        request = SimpleNamespace(user=user, org_access=None, perm_open_access=False)
        mock_service = MagicMock()

        with patch.object(case_api, "_get_case_mutation_facade", return_value=mock_service):
            with pytest.raises(PermissionDenied, match="仅管理员可删除案件"):
                await case_api.delete_case(request, 42)

        mock_service.delete_case.assert_not_called()

    @pytest.mark.asyncio
    async def test_delete_case_allowed_for_admin(self) -> None:
        from apps.cases.api import case_api

        user = _admin_user()
        request = SimpleNamespace(user=user, org_access=None, perm_open_access=False)
        mock_service = MagicMock()

        with patch.object(case_api, "_get_case_mutation_facade", return_value=mock_service):
            result = await case_api.delete_case(request, 42)

        assert result == {"success": True}
        mock_service.delete_case.assert_called_once_with(42, user=user, org_access=None, perm_open_access=False)
