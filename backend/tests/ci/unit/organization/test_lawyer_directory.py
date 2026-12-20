"""目录分页、按 ID 补全和律所授权必须在同一条查询上完成。"""

from __future__ import annotations

import pytest

from apps.organization.dtos import LawyerListFiltersDTO
from apps.organization.models import LawFirm, Lawyer
from apps.organization.schemas import LawyerSlimOut
from apps.organization.services.lawyer.facade import LawyerService


@pytest.mark.django_db
def test_directory_scopes_before_limiting_and_uses_one_query(django_assert_num_queries) -> None:
    firm = LawFirm.objects.create(name="directory-a")
    other = LawFirm.objects.create(name="directory-b")
    first = Lawyer.objects.create(username="directory-first", real_name="合成候选", law_firm=firm)
    second = Lawyer.objects.create(username="directory-second", law_firm=firm)
    external = Lawyer.objects.create(username="directory-outside", real_name="合成候选", law_firm=other)
    service = LawyerService()
    filters = LawyerListFiltersDTO(slim=True, ids=(first.pk, external.pk, first.pk))
    with django_assert_num_queries(1):
        result = [
            LawyerSlimOut.from_orm(row) for row in service.list_lawyers(user=second, filters=filters, page_size=1)
        ]
    assert [row.id for row in result] == [first.pk]
    assert result[0].law_firm_name == firm.name
    assert list(service.list_lawyers(user=Lawyer(), filters=filters)) == []
    assert list(service.list_lawyers(user=second, filters=LawyerListFiltersDTO(ids=()))) == []
    assert list(service.list_lawyers(user=second, filters=LawyerListFiltersDTO(law_firm_id=other.pk))) == []
    assert list(service.list_lawyers(user=second, page_size=1)) == [second]
    cursor = LawyerListFiltersDTO(before_id=second.pk, search="合成候选", slim=True)
    assert list(service.list_lawyers(user=second, filters=cursor)) == [first]
    assert list(service.list_lawyers(user=Lawyer(is_superuser=True), filters=filters)) == [external, first]
