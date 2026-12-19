"""organization/services/lawyer/mutation.py 单元测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import ConflictError, PermissionDenied, ValidationException
from apps.organization.dtos import LawyerUpdateDTO
from apps.organization.models import LawFirm, Lawyer, Team, TeamType
from apps.organization.services.access.organization_access_policy import OrganizationAccessPolicy
from apps.organization.services.lawyer.mutation import LawyerMutationService


def _mock_access_policy(**overrides: object) -> MagicMock:
    policy = MagicMock()
    policy.can_create.return_value = overrides.get("can_create", True)
    policy.can_update_lawyer.return_value = overrides.get("can_update", True)
    policy.can_delete_lawyer.return_value = overrides.get("can_delete", True)
    return policy


def _make_lawyer(**kwargs: object) -> MagicMock:
    lawyer = MagicMock()
    lawyer.pk = kwargs.get("pk", 1)
    lawyer.id = kwargs.get("id", 1)
    lawyer.law_firm_id = kwargs.get("law_firm_id", 1)
    lawyer.law_firm = MagicMock()
    lawyer.phone = kwargs.get("phone", "13800000000")
    lawyer.real_name = kwargs.get("real_name", "Test")
    lawyer.is_admin = kwargs.get("is_admin", False)
    lawyer.license_no = kwargs.get("license_no", "")
    lawyer.id_card = kwargs.get("id_card", "")
    lawyer.created_cases = MagicMock()
    lawyer.created_cases.exists.return_value = False
    lawyer.lawyer_teams = MagicMock()
    lawyer.lawyer_teams.values_list.return_value = []
    lawyer.biz_teams = MagicMock()
    lawyer.set_password = MagicMock()
    lawyer.save = MagicMock()
    lawyer.delete = MagicMock()
    return lawyer


# ── update_lawyer ──────────────────────────────────────────────────────


class TestUpdateLawyerPermissionDenied:
    def test_raises(self, db: object) -> None:
        access_policy = _mock_access_policy(can_update=False)
        svc = LawyerMutationService(access_policy=access_policy)
        with pytest.raises(PermissionDenied):
            svc.update_lawyer(_make_lawyer(), LawyerUpdateDTO(), _make_lawyer(id=99))


class TestUpdateLawyerFields:
    def test_updates_fields(self, db: object) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        data = LawyerUpdateDTO(real_name="New Name", phone="13900000000")
        result = svc.update_lawyer(lawyer, data, _make_lawyer(id=99))
        assert result.real_name == "New Name"
        assert result.phone == "13900000000"

    def test_no_changes_no_save(self, db: object) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        data = LawyerUpdateDTO()
        svc.update_lawyer(lawyer, data, _make_lawyer(id=99))
        lawyer.save.assert_not_called()

    def test_password_change(self, db: object) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        data = LawyerUpdateDTO(password="newpass123")
        svc.update_lawyer(lawyer, data, _make_lawyer(id=99))
        lawyer.set_password.assert_called_once_with("newpass123")

    def test_license_pdf_attached(self, db: object) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        fake_pdf = MagicMock()
        svc.update_lawyer(lawyer, LawyerUpdateDTO(), _make_lawyer(id=99), license_pdf=fake_pdf)
        upload_service.attach_license_pdf.assert_called_once_with(lawyer, fake_pdf)


# ── delete_lawyer ──────────────────────────────────────────────────────


class TestDeleteLawyerPermissionDenied:
    def test_raises(self, db: object) -> None:
        access_policy = _mock_access_policy(can_delete=False)
        svc = LawyerMutationService(access_policy=access_policy)
        with pytest.raises(PermissionDenied):
            svc.delete_lawyer(_make_lawyer(), _make_lawyer(id=99))


class TestDeleteLawyerConflict:
    def test_has_cases(self, db: object) -> None:
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy)
        lawyer = _make_lawyer()
        lawyer.created_cases.exists.return_value = True
        with pytest.raises(ConflictError):
            svc.delete_lawyer(lawyer, _make_lawyer(id=99))


class TestDeleteLawyerSuccess:
    def test_deletes(self, db: object) -> None:
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy)
        lawyer = _make_lawyer()
        with patch("apps.organization.services.lawyer.mutation.invalidate_users_access_context"):
            svc.delete_lawyer(lawyer, _make_lawyer(id=99))
            lawyer.delete.assert_called_once()


# ── _apply_field_updates ───────────────────────────────────────────────


class TestApplyFieldUpdates:
    def test_law_firm_change(self) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        new_firm = MagicMock()
        with patch("apps.organization.services.lawyer.mutation.LawFirm") as MockFirm:
            MockFirm.objects.filter.return_value.first.return_value = new_firm
            data = LawyerUpdateDTO(law_firm_id=2)
            changed = svc._apply_field_updates(lawyer, data)
            assert "law_firm_id" in changed
            assert lawyer.law_firm == new_firm

    def test_law_firm_not_found(self) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        with patch("apps.organization.services.lawyer.mutation.LawFirm") as MockFirm:
            MockFirm.objects.filter.return_value.first.return_value = None
            data = LawyerUpdateDTO(law_firm_id=999)
            with pytest.raises(ValidationException):
                svc._apply_field_updates(lawyer, data)

    def test_is_admin_change(self) -> None:
        access_policy = _mock_access_policy()
        upload_service = MagicMock()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=upload_service)
        lawyer = _make_lawyer()
        data = LawyerUpdateDTO(is_admin=True)
        changed = svc._apply_field_updates(lawyer, data)
        assert "is_admin" in changed
        assert lawyer.is_admin is True


# ── 密码策略（安全审计：与 AUTH_PASSWORD_VALIDATORS 统一）────────────────


class TestPasswordPolicy:
    def test_update_weak_numeric_password_rejected(self, db: object) -> None:
        """纯数字密码（NumericPasswordValidator）在改号时被拒。"""
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=MagicMock())
        lawyer = _make_lawyer()
        data = LawyerUpdateDTO(password="12345678")
        with pytest.raises(ValidationException) as exc_info:
            svc.update_lawyer(lawyer, data, _make_lawyer(id=99))
        assert exc_info.value.code == "WEAK_PASSWORD"
        lawyer.set_password.assert_not_called()

    def test_update_short_password_rejected(self, db: object) -> None:
        """短于 8 位（MinimumLengthValidator）在改号时被拒。"""
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=MagicMock())
        lawyer = _make_lawyer()
        with pytest.raises(ValidationException):
            svc.update_lawyer(
                lawyer,
                LawyerUpdateDTO(password="abc123"),  # pragma: allowlist secret
                _make_lawyer(id=99),
            )
        lawyer.set_password.assert_not_called()

    def test_update_common_password_rejected(self, db: object) -> None:
        """常见弱口令（CommonPasswordValidator）在改号时被拒。"""
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy, upload_service=MagicMock())
        lawyer = _make_lawyer()
        with pytest.raises(ValidationException):
            svc.update_lawyer(
                lawyer,
                LawyerUpdateDTO(password="password"),  # pragma: allowlist secret
                _make_lawyer(id=99),
            )
        lawyer.set_password.assert_not_called()

    def test_create_weak_password_rejected(self, db: object) -> None:
        """建号路径同样校验（共享 _validate_password_strength）。"""
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy)
        with pytest.raises(ValidationException):
            svc._validate_password_strength("123", _make_lawyer())

    def test_strong_password_accepted(self, db: object) -> None:
        access_policy = _mock_access_policy()
        svc = LawyerMutationService(access_policy=access_policy)
        # 强密码不抛异常，且返回 None（无错误信息）
        assert svc._validate_password_strength("StrongPass123", _make_lawyer()) is None


# ── 团队归属=特权字段（安全审计 b-0248-f1）──────────────────────────────────


class TestTeamMembershipRequiresAdmin:
    def test_non_admin_self_team_change_rejected(self, db: object) -> None:
        """非管理员自助改 lawyer_team_ids/biz_team_ids 被拒（团队决定 org_access 可见面）。"""
        firm = LawFirm.objects.create(name="t_b0248_firm")
        lawyer_team = Team.objects.create(name="t_b0248_lt", team_type=TeamType.LAWYER, law_firm=firm)
        biz_team = Team.objects.create(name="t_b0248_bt", team_type=TeamType.BIZ, law_firm=firm)
        lawyer = Lawyer.objects.create_user(
            username="t_b0248_self", password="StrongPass123", law_firm=firm, is_admin=False
        )
        svc = LawyerMutationService(access_policy=OrganizationAccessPolicy())

        with pytest.raises(PermissionDenied) as exc_info:
            svc.update_lawyer(lawyer, LawyerUpdateDTO(lawyer_team_ids=[lawyer_team.id]), lawyer)
        assert exc_info.value.code == "TEAM_CHANGE_FORBIDDEN"
        with pytest.raises(PermissionDenied):
            svc.update_lawyer(lawyer, LawyerUpdateDTO(biz_team_ids=[biz_team.id]), lawyer)
        assert list(lawyer.lawyer_teams.values_list("id", flat=True)) == []
        assert list(lawyer.biz_teams.values_list("id", flat=True)) == []
        # 个人资料字段仍可本人更新；重复提交相同团队集合不算变更
        svc.update_lawyer(lawyer, LawyerUpdateDTO(real_name="New Name"), lawyer)
        lawyer.lawyer_teams.add(lawyer_team)
        svc.update_lawyer(lawyer, LawyerUpdateDTO(lawyer_team_ids=[lawyer_team.id]), lawyer)
        lawyer.refresh_from_db()
        assert lawyer.real_name == "New Name"

    def test_admin_team_change_allowed(self, db: object) -> None:
        """本所管理员仍可调整律师团队归属（保留既有管理流程）。"""
        firm = LawFirm.objects.create(name="t_b0248_firm2")
        team = Team.objects.create(name="t_b0248_lt2", team_type=TeamType.LAWYER, law_firm=firm)
        admin = Lawyer.objects.create_user(
            username="t_b0248_admin", password="StrongPass123", law_firm=firm, is_admin=True
        )
        staff = Lawyer.objects.create_user(
            username="t_b0248_staff", password="StrongPass123", law_firm=firm, is_admin=False
        )
        svc = LawyerMutationService(access_policy=OrganizationAccessPolicy())
        svc.update_lawyer(staff, LawyerUpdateDTO(lawyer_team_ids=[team.id]), admin)
        assert list(staff.lawyer_teams.values_list("id", flat=True)) == [team.id]
