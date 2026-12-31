"""047-be-cases-1 / 052-be-cases-1 回归测试：案件指派服务律所收敛。

修复前：list/get/create/update/delete/sync 仅调 ``ensure_admin``（is_admin 含律所
管理员，不区分律所），律所管理员可列出全库指派、并把自己指派到其他律所案件
（写入后 ``CaseAccessPolicy`` 因 assignments.lawyer_id 命中而放行）。

修复后：所有入口接入 ``CaseAccessPolicy``（管理员按 ``law_firm_id`` 收敛：本所
指派覆盖的案件 + 无指派的无主案件），写操作另校验目标律师与操作者同所。
"""

from __future__ import annotations

import pytest

from apps.cases.models import CaseAssignment
from apps.cases.services.party.case_assignment_service import CaseAssignmentService
from apps.core.exceptions import ForbiddenError, NotFoundError
from apps.organization.models import LawFirm
from apps.testing.factories import CaseFactory, LawyerFactory


def _firm(name: str) -> LawFirm:
    return LawFirm.objects.create(name=name)


def _svc() -> CaseAssignmentService:
    return CaseAssignmentService()


@pytest.mark.django_db
class TestListAssignmentsAdminFirmScoping:
    def test_firm_admin_without_case_id_sees_only_accessible_assignments(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        other_row = CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        rows = _svc().list_assignments(user=admin_a)
        assert other_row.id not in {r.id for r in rows}

    def test_firm_admin_with_case_id_of_other_firm_rejected(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        with pytest.raises(ForbiddenError):
            _svc().list_assignments(case_id=case_b.id, user=admin_a)


@pytest.mark.django_db
class TestAssignmentObjectAccess:
    def test_firm_admin_cannot_get_other_firm_assignment(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        row = CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        with pytest.raises(ForbiddenError):
            _svc().get_assignment(row.id, user=admin_a)

    def test_firm_admin_cannot_self_assign_to_other_firm_case(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        with pytest.raises(ForbiddenError):
            _svc().create_assignment(case_id=case_b.id, lawyer_id=admin_a.id, user=admin_a)
        assert not CaseAssignment.objects.filter(case=case_b, lawyer=admin_a).exists()

    def test_firm_admin_cannot_assign_other_firm_lawyer_to_own_case(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_a = LawyerFactory(law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_a = CaseFactory()
        CaseAssignment.objects.create(case=case_a, lawyer=lawyer_a)

        with pytest.raises(ForbiddenError, match="其他律所"):
            _svc().create_assignment(case_id=case_a.id, lawyer_id=lawyer_b.id, user=admin_a)
        assert not CaseAssignment.objects.filter(case=case_a, lawyer=lawyer_b).exists()

    def test_firm_admin_can_assign_own_firm_lawyer_to_own_case(self) -> None:
        firm_a = _firm("甲所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_a = LawyerFactory(law_firm=firm_a)
        case_a = CaseFactory()
        CaseAssignment.objects.create(case=case_a, lawyer=admin_a)

        row = _svc().create_assignment(case_id=case_a.id, lawyer_id=lawyer_a.id, user=admin_a)
        assert row.case_id == case_a.id
        assert row.lawyer_id == lawyer_a.id

    def test_firm_admin_cannot_update_other_firm_assignment(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        lawyer_b2 = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        row = CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        with pytest.raises(ForbiddenError):
            _svc().update_assignment(row.id, {"lawyer_id": lawyer_b2.id}, user=admin_a)
        row.refresh_from_db()
        assert row.lawyer_id == lawyer_b.id

    def test_firm_admin_cannot_move_assignment_to_other_firm_case(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_a = LawyerFactory(law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_a = CaseFactory()
        case_b = CaseFactory()
        CaseAssignment.objects.create(case=case_a, lawyer=lawyer_a)
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)
        row = CaseAssignment.objects.get(case=case_a, lawyer=lawyer_a)

        with pytest.raises(ForbiddenError):
            _svc().update_assignment(row.id, {"case_id": case_b.id}, user=admin_a)
        row.refresh_from_db()
        assert row.case_id == case_a.id

    def test_firm_admin_cannot_delete_other_firm_assignment(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        row = CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        with pytest.raises(ForbiddenError):
            _svc().delete_assignment(row.id, user=admin_a)
        assert CaseAssignment.objects.filter(id=row.id).exists()

    def test_firm_admin_cannot_sync_other_firm_case(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)
        case_b = CaseFactory()
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        with pytest.raises(ForbiddenError):
            _svc().sync_assignments_from_contract(case_id=case_b.id, user=admin_a)

    def test_platform_admin_without_law_firm_keeps_full_access(self) -> None:
        platform_admin = LawyerFactory(is_admin=True)
        lawyer_b = LawyerFactory(law_firm=_firm("乙所"))
        case_b = CaseFactory()
        row = CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)

        fetched = _svc().get_assignment(row.id, user=platform_admin)
        assert fetched.id == row.id

    def test_create_assignment_unknown_lawyer_raises_not_found(self) -> None:
        firm_a = _firm("甲所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        case_a = CaseFactory()
        CaseAssignment.objects.create(case=case_a, lawyer=admin_a)

        with pytest.raises(NotFoundError, match="律师不存在"):
            _svc().create_assignment(case_id=case_a.id, lawyer_id=99999999, user=admin_a)
