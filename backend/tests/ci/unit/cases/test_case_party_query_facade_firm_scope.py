"""052-be-cases-4 回归测试：GET /cases/parties 无 case_id 时管理员按律所收敛。

修复前：list_parties 无 case_id 分支在 ensure_authenticated 后对
``is_superuser(user)``（别名 = is_admin 或 is_superuser，含律所管理员）直接
返回全量 CaseParty，绕过 CaseAccessPolicy 的 law_firm_id 收敛，A 所管理员
可拉到 B 所全部当事人及客户 PII（证件号/电话/地址）。

修复后：去掉该捷径，统一走 CaseAccessPolicy.filter_queryset；律所管理员只
看到本所指派覆盖的案件及无任何指派的无主案件，未挂律所的平台级管理员保持
全量可见。
"""

from __future__ import annotations

import pytest

from apps.cases.models import CaseAssignment, CaseParty
from apps.cases.services.party.case_party_query_facade import CasePartyQueryFacade
from apps.organization.models import LawFirm
from apps.testing.factories import CaseFactory, ClientFactory, LawyerFactory


def _firm(name: str) -> LawFirm:
    return LawFirm.objects.create(name=name)


@pytest.mark.django_db
class TestListPartiesAdminFirmScoping:
    def test_firm_admin_cannot_list_other_firm_parties_without_case_id(self) -> None:
        firm_a = _firm("甲所")
        firm_b = _firm("乙所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_b = LawyerFactory(law_firm=firm_b)

        case_b = CaseFactory()
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)
        client_b = ClientFactory(id_number="110101199001010011")
        party_b = CaseParty.objects.create(case=case_b, client=client_b, legal_status="plaintiff")

        qs = CasePartyQueryFacade().list_parties(user=admin_a, org_access=None)
        assert party_b.id not in set(qs.values_list("id", flat=True))

    def test_firm_admin_still_sees_own_firm_parties(self) -> None:
        firm_a = _firm("甲所")
        admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
        lawyer_a = LawyerFactory(law_firm=firm_a)

        case_a = CaseFactory()
        CaseAssignment.objects.create(case=case_a, lawyer=lawyer_a)
        party_a = CaseParty.objects.create(case=case_a, client=ClientFactory(), legal_status="defendant")

        qs = CasePartyQueryFacade().list_parties(user=admin_a, org_access=None)
        assert party_a.id in set(qs.values_list("id", flat=True))

    def test_unassigned_case_parties_still_visible_to_firm_admin(self) -> None:
        """无任何指派的无主案件：与 CaseAccessPolicy 口径一致，律所管理员兜底可见。"""
        admin_a = LawyerFactory(is_admin=True, law_firm=_firm("甲所"))
        orphan_case = CaseFactory()
        orphan_party = CaseParty.objects.create(case=orphan_case, client=ClientFactory(), legal_status="plaintiff")

        qs = CasePartyQueryFacade().list_parties(user=admin_a, org_access=None)
        assert orphan_party.id in set(qs.values_list("id", flat=True))

    def test_platform_admin_without_law_firm_keeps_full_visibility(self) -> None:
        platform_admin = LawyerFactory(is_admin=True)
        lawyer_b = LawyerFactory(law_firm=_firm("乙所"))
        case_b = CaseFactory()
        CaseAssignment.objects.create(case=case_b, lawyer=lawyer_b)
        party_b = CaseParty.objects.create(case=case_b, client=ClientFactory(), legal_status="plaintiff")

        qs = CasePartyQueryFacade().list_parties(user=platform_admin, org_access=None)
        assert party_b.id in set(qs.values_list("id", flat=True))
