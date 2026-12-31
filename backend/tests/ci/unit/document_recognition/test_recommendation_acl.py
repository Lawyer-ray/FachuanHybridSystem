"""案件绑定推荐的行级 ACL 回归（122/123/125-be-document_recognition）。

推荐候选必须按调用者的案件 ACL 过滤，与 search_cases_for_binding 同口径：
- 无权案件不进入 DocumentCaseMatchingService.get_recommendations 结果（不泄露案名/案号/当事人）；
- 未传 user / perm_open_access 时 fail-closed 返回空。
"""

from __future__ import annotations

import pytest

from apps.automation.services.sms.court_sms_recommendation_service import CourtSMSRecommendationService
from apps.cases.models import CaseAssignment, CaseNumber
from apps.document_recognition.services.case_matching_service import DocumentCaseMatchingService
from apps.testing.factories import CaseFactory, LawyerFactory

_QUERY_NUMBER = "（20XX）粤01民初000号"


def _case_with_number(assignee, number: str = _QUERY_NUMBER, name: str = "无权案件甲"):
    case = CaseFactory(name=name)
    CaseNumber.objects.create(case=case, number=number)
    CaseAssignment.objects.create(case=case, lawyer=assignee)
    return case


@pytest.mark.django_db
class TestRecommendationAcl:
    def test_inaccessible_case_not_recommended(self):
        owner = LawyerFactory()
        other = LawyerFactory()
        case = _case_with_number(owner)

        rows = DocumentCaseMatchingService().get_recommendations(
            case_number=case.case_numbers.first().number,
            party_names=[],
            raw_text="",
            user=other,
            org_access=None,
        )

        assert rows == []

    def test_accessible_case_recommended(self):
        owner = LawyerFactory()
        case = _case_with_number(owner, name="可见案件乙")

        rows = DocumentCaseMatchingService().get_recommendations(
            case_number=case.case_numbers.first().number,
            party_names=[],
            raw_text="",
            user=owner,
            org_access=None,
        )

        assert [r["case_id"] for r in rows] == [case.id]
        assert rows[0]["case_name"] == "可见案件乙"

    def test_fail_closed_without_user(self):
        owner = LawyerFactory()
        case = _case_with_number(owner)
        rows = DocumentCaseMatchingService().get_recommendations(
            case_number=case.case_numbers.first().number,
            party_names=[],
            raw_text="",
        )
        assert rows == []

    def test_signals_service_requires_accessible_user(self):
        owner = LawyerFactory()
        other = LawyerFactory()
        case = _case_with_number(owner)
        number = case.case_numbers.first().number

        denied = CourtSMSRecommendationService().get_recommendations_for_signals(
            case_numbers=[number], party_names=[], court_name=None, user=other
        )
        allowed = CourtSMSRecommendationService().get_recommendations_for_signals(
            case_numbers=[number], party_names=[], court_name=None, user=owner
        )

        assert denied == []
        assert [r.case_id for r in allowed] == [case.id]
