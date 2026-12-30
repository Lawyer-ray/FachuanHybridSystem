"""安全审计第4轮：全局搜索 ACL 回归测试。

覆盖：
1. search_cases / search_contracts 按 CaseAccessPolicy / ContractAccessPolicy 过滤
2. search_clients 按 client.view_client 功能级权限过滤；电话原样出参（2026-10 撤除打码）+ 我方/对方 side
3. search_court_sms 按案件 ACL 过滤，未绑案短信按创建人/管理员收敛
4. search_contacts 非管理员返回空
5. search_inbox 复核 inbox_access 口径：手动上传归上传人、外部拉取归凭证属主、
   无凭证无上传人仅管理员可见（A-07）
6. resolve_request_org_access：JWT 场景 org_access 缺失时补算
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.test import RequestFactory
from django.utils import timezone

from apps.automation.models import CourtSMS, CourtSMSStatus
from apps.cases.models import CaseAssignment
from apps.client.models import Client
from apps.contacts.models import CaseContact
from apps.contracts.models import ContractAssignment
from apps.core.models.enums import CaseType
from apps.core.services.search_service import (
    search_cases,
    search_clients,
    search_contacts,
    search_contracts,
    search_court_sms,
    search_inbox,
)
from apps.testing.factories import CaseFactory, ContractFactory, LawyerFactory

_factory = RequestFactory()


def _make_case_with_assignment(lawyer: Any, name: str):
    case = CaseFactory(name=name)
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    return case


def _make_contract_with_assignment(lawyer: Any, name: str):
    contract = ContractFactory(name=name)
    ContractAssignment.objects.create(contract=contract, lawyer=lawyer)
    return contract


def _make_inbox_message(
    *,
    subject: str,
    sender: str = "",
    uploaded_by: Any = None,
    credential_lawyer: Any = None,
) -> Any:
    """建一条收件箱消息（手动上传无凭证；外部拉取可带凭证属主）。"""
    from apps.message_hub.models import InboxMessage, MessageSource, SourceType
    from apps.organization.models import AccountCredential

    credential = None
    if credential_lawyer is not None:
        credential = AccountCredential.objects.create(
            lawyer=credential_lawyer,
            site_name="测试邮箱",
            account=f"acct-{credential_lawyer.pk}",
            password="x",
        )
    source = MessageSource.objects.create(
        source_type=SourceType.IMAP if credential is not None else SourceType.MANUAL_UPLOAD,
        display_name=f"测试来源-{uuid4().hex[:6]}",
        credential=credential,
        sync_since=timezone.now(),
    )
    return InboxMessage.objects.create(
        source=source,
        message_id=f"msg-{uuid4().hex[:8]}",
        subject=subject,
        sender=sender,
        received_at=timezone.now(),
        uploaded_by=uploaded_by,
    )


def _make_sms(case: Any = None, content: str = "【法院】短信内容", created_by: Any = None) -> CourtSMS:
    return CourtSMS.objects.create(
        content=content,
        received_at=timezone.now(),
        status=CourtSMSStatus.PENDING,
        document_file_paths=[],
        case=case,
        created_by=created_by,
    )


class TestCaseSearchAcl:
    @pytest.mark.django_db
    def test_lawyer_cannot_search_unassigned_case(self) -> None:
        lawyer_b = LawyerFactory()
        _make_case_with_assignment(lawyer_b, "机密并购案件")
        lawyer_a = LawyerFactory()

        results = search_cases("机密并购", 10, user=lawyer_a, org_access=None)
        assert results == []

    @pytest.mark.django_db
    def test_assigned_lawyer_and_admin_can_search(self) -> None:
        lawyer_b = LawyerFactory()
        case = _make_case_with_assignment(lawyer_b, "机密并购案件")
        admin = LawyerFactory(is_admin=True)

        results_b = search_cases("机密并购", 10, user=lawyer_b, org_access=None)
        results_admin = search_cases("机密并购", 10, user=admin, org_access=None)
        assert [r.id for r in results_b] == [case.id]
        assert case.id in [r.id for r in results_admin]

    @pytest.mark.django_db
    def test_team_member_via_org_access_can_search(self) -> None:
        """org_access 的团队口径：同团队成员（allowed_lawyers）可见。"""
        from apps.organization.models import LawFirm, Team, TeamType

        firm = LawFirm.objects.create(name="firm-acl")
        team = Team.objects.create(name="team-acl", team_type=TeamType.LAWYER, law_firm=firm)
        lawyer_a, lawyer_b = LawyerFactory(), LawyerFactory()
        lawyer_a.lawyer_teams.add(team)
        lawyer_b.lawyer_teams.add(team)
        case = _make_case_with_assignment(lawyer_b, "团队共享案件")

        org_access = {"lawyers": {lawyer_a.id, lawyer_b.id}, "team_ids": {team.id}, "extra_cases": set()}
        results = search_cases("团队共享", 10, user=lawyer_a, org_access=org_access)
        assert [r.id for r in results] == [case.id]


class TestContractSearchAcl:
    @pytest.mark.django_db
    def test_lawyer_cannot_search_unassigned_contract(self) -> None:
        lawyer_b = LawyerFactory()
        _make_contract_with_assignment(lawyer_b, "独家顾问合同")
        lawyer_a = LawyerFactory()

        assert search_contracts("独家顾问", 10, user=lawyer_a, org_access=None) == []

    @pytest.mark.django_db
    def test_assigned_lawyer_and_admin_can_search(self) -> None:
        lawyer_b = LawyerFactory()
        contract = _make_contract_with_assignment(lawyer_b, "独家顾问合同")
        admin = LawyerFactory(is_admin=True)

        results_b = search_contracts("独家顾问", 10, user=lawyer_b, org_access=None)
        results_admin = search_contracts("独家顾问", 10, user=admin, org_access=None)
        assert [r.id for r in results_b] == [contract.id]
        assert contract.id in [r.id for r in results_admin]


class TestClientSearchAcl:
    @pytest.mark.django_db
    def test_no_perm_user_gets_empty(self) -> None:
        Client.objects.create(name="张三丰", phone="13812341234")
        assert search_clients("张三丰", 10, user=LawyerFactory()) == []

    @pytest.mark.django_db
    def test_admin_gets_full_phone_and_opposing_side(self) -> None:
        """电话原样出参；is_our_client 默认 False → 对方。"""
        Client.objects.create(name="张三丰", phone="13812341234")
        admin = LawyerFactory(is_admin=True)

        results = search_clients("张三丰", 10, user=admin)
        assert len(results) == 1
        assert results[0].subtitle == "13812341234"  # privacy-allow 虚构号码
        assert results[0].side == "opposing"

    @pytest.mark.django_db
    def test_our_client_gets_ours_side(self) -> None:
        Client.objects.create(name="我方公司", phone="13900001111", is_our_client=True)  # privacy-allow 虚构号码
        admin = LawyerFactory(is_admin=True)

        results = search_clients("我方公司", 10, user=admin)
        assert [r.side for r in results] == ["ours"]

    @pytest.mark.django_db
    def test_landline_phone_kept_verbatim(self) -> None:
        """回归：此前座机（含分隔符）被整串打成星号（****-********），用户完全看不到。"""
        Client.objects.create(name="座机公司", phone="0757-22334455")  # privacy-allow 虚构号码
        admin = LawyerFactory(is_admin=True)

        results = search_clients("座机公司", 10, user=admin)
        assert results[0].subtitle == "0757-22334455"  # privacy-allow 虚构号码

    @pytest.mark.django_db
    def test_search_by_full_phone_returns_full_phone(self) -> None:
        Client.objects.create(name="李四", phone="13900001111")
        admin = LawyerFactory(is_admin=True)

        results = search_clients("13900001111", 10, user=admin)
        assert len(results) == 1
        assert results[0].subtitle == "13900001111"  # privacy-allow 虚构号码

    @pytest.mark.django_db
    def test_empty_phone_gives_empty_subtitle(self) -> None:
        Client.objects.create(name="无电话", phone="")
        admin = LawyerFactory(is_admin=True)

        results = search_clients("无电话", 10, user=admin)
        assert results[0].subtitle == ""


class TestCourtSmsSearchAcl:
    @pytest.mark.django_db
    def test_lawyer_cannot_search_others_case_sms(self) -> None:
        lawyer_b = LawyerFactory()
        case = _make_case_with_assignment(lawyer_b, "他人案件")
        _make_sms(case=case, content="开庭通知内容")
        lawyer_a = LawyerFactory()

        assert search_court_sms("开庭通知", 10, user=lawyer_a, org_access=None) == []

    @pytest.mark.django_db
    def test_unbound_sms_visible_to_owner_and_admin_only(self) -> None:
        lawyer_b = LawyerFactory()
        lawyer_a = LawyerFactory()
        case = _make_case_with_assignment(lawyer_b, "自己案件")
        bound = _make_sms(case=case, content="缴费通知内容")
        owned_by_b = _make_sms(case=None, content="缴费通知B上传", created_by=lawyer_b)
        unowned = _make_sms(case=None, content="缴费通知无主")
        admin = LawyerFactory(is_admin=True)

        results_b = search_court_sms("缴费通知", 10, user=lawyer_b, org_access=None)
        results_a = search_court_sms("缴费通知", 10, user=lawyer_a, org_access=None)
        results_admin = search_court_sms("缴费通知", 10, user=admin, org_access=None)
        assert {r.id for r in results_b} == {bound.id, owned_by_b.id}
        assert results_a == []
        assert {bound.id, owned_by_b.id, unowned.id} <= {r.id for r in results_admin}

    @pytest.mark.django_db
    def test_anonymous_sees_nothing(self) -> None:
        lawyer_b = LawyerFactory()
        case = _make_case_with_assignment(lawyer_b, "匿名不可见案件")
        _make_sms(case=case, content="鉴定通知内容")
        _make_sms(case=None, content="鉴定通知无主", created_by=None)

        assert search_court_sms("鉴定通知", 10, user=None, org_access=None) == []


class TestInboxSearchDelegatesToAccessPolicy:
    """非 DB 定向：搜索层必须复用 inbox_access.visible_messages_qs，不再自己拼归属条件。"""

    def test_uses_visible_messages_qs_and_keeps_keyword_filter(self) -> None:
        class _FakeQs:
            def __init__(self) -> None:
                self.filtered = None

            def filter(self, q: Any) -> _FakeQs:
                self.filtered = q
                return self

            def __getitem__(self, item: Any) -> list[Any]:
                return [
                    SimpleNamespace(id=1, subject="测试主题", sender="发件人甲"),
                    SimpleNamespace(id=2, subject="测试主题二", sender=""),
                ]

        fake_qs = _FakeQs()
        user = SimpleNamespace(id=7, is_authenticated=True)
        with patch("apps.message_hub.services.inbox_access.visible_messages_qs", return_value=fake_qs) as visible_mock:
            results = search_inbox("测试主题", 10, user=user)

        visible_mock.assert_called_once_with(user)
        assert fake_qs.filtered is not None
        assert [r.id for r in results] == [1, 2]
        assert results[0].title == "测试主题"
        assert results[0].subtitle == "发件人甲"
        assert results[1].subtitle == ""

    def test_none_user_returns_empty_without_touching_policy(self) -> None:
        with patch("apps.message_hub.services.inbox_access.visible_messages_qs") as visible_mock:
            assert search_inbox("任何", 10, user=None) == []
        visible_mock.assert_not_called()


class TestInboxSearchAcl:
    """A-07：全局搜索收件箱必须按 inbox_access 口径做行级归属过滤。"""

    @pytest.mark.django_db
    def test_cross_user_manual_upload_not_visible(self) -> None:
        uploader = LawyerFactory()
        other = LawyerFactory()
        _make_inbox_message(subject="机密材料包主题", uploaded_by=uploader)

        assert search_inbox("机密材料包", 10, user=other) == []

    @pytest.mark.django_db
    def test_uploader_and_admin_can_see_manual_upload(self) -> None:
        uploader = LawyerFactory()
        msg = _make_inbox_message(subject="上传人可见材料包", uploaded_by=uploader)
        admin = LawyerFactory(is_admin=True)
        superuser = LawyerFactory(is_admin=True, is_superuser=True)

        assert [r.id for r in search_inbox("上传人可见", 10, user=uploader)] == [msg.id]
        assert [r.id for r in search_inbox("上传人可见", 10, user=admin)] == [msg.id]
        assert [r.id for r in search_inbox("上传人可见", 10, user=superuser)] == [msg.id]

    @pytest.mark.django_db
    def test_is_staff_alone_is_not_admin(self) -> None:
        """管理员判定用 is_admin_user（is_admin/is_superuser），不能把 is_staff 当管理员。"""
        uploader = LawyerFactory()
        _make_inbox_message(subject="仅上传人可见", uploaded_by=uploader)
        staff_only = LawyerFactory(is_staff=True, is_admin=False)

        assert search_inbox("仅上传人可见", 10, user=staff_only) == []

    @pytest.mark.django_db
    def test_external_message_scoped_to_credential_owner(self) -> None:
        owner = LawyerFactory()
        other = LawyerFactory()
        msg = _make_inbox_message(subject="法院送达主题", credential_lawyer=owner)

        assert [r.id for r in search_inbox("法院送达", 10, user=owner)] == [msg.id]
        assert search_inbox("法院送达", 10, user=other) == []
        admin = LawyerFactory(is_admin=True)
        assert [r.id for r in search_inbox("法院送达", 10, user=admin)] == [msg.id]

    @pytest.mark.django_db
    def test_credentialless_orphan_only_admin(self) -> None:
        """无凭证且无上传人的历史数据 fail-closed：普通用户搜不到，管理员可见。"""
        msg = _make_inbox_message(subject="历史孤儿材料包")
        lawyer = LawyerFactory()
        admin = LawyerFactory(is_admin=True)

        assert search_inbox("历史孤儿", 10, user=lawyer) == []
        assert [r.id for r in search_inbox("历史孤儿", 10, user=admin)] == [msg.id]


class TestContactsSearchAdminOnly:
    @pytest.mark.django_db
    def test_normal_user_gets_empty(self) -> None:
        assert search_contacts("任何关键词", 10, user=LawyerFactory()) == []

    @pytest.mark.django_db
    def test_admin_sees_contacts(self) -> None:
        case = CaseFactory()
        CaseContact.objects.create(case=case, name="王法官")
        admin = LawyerFactory(is_admin=True)

        results = search_contacts("王法官", 10, user=admin)
        assert len(results) == 1
        assert results[0].title == "王法官"


class TestResolveRequestOrgAccess:
    @pytest.mark.django_db
    def test_missing_org_access_is_computed_and_backfilled(self) -> None:
        """JWT 时序坑：request.org_access 为 None 时补算并回填（不退化为仅本人）。"""
        from apps.core.dependencies.business import resolve_request_org_access
        from apps.organization.models import LawFirm, Team, TeamType

        firm = LawFirm.objects.create(name="firm-jwt")
        team = Team.objects.create(name="team-jwt", team_type=TeamType.LAWYER, law_firm=firm)
        lawyer_a, lawyer_b = LawyerFactory(), LawyerFactory()
        lawyer_a.lawyer_teams.add(team)
        lawyer_b.lawyer_teams.add(team)

        request = _factory.get("/api/v1/search")
        request.user = lawyer_a  # 已认证但中间件未设置 org_access（模拟纯 JWT 时序）
        org_access = resolve_request_org_access(request)
        assert org_access is not None
        assert lawyer_b.id in org_access["lawyers"]
        assert getattr(request, "org_access", None) is org_access

    @pytest.mark.django_db
    def test_existing_org_access_untouched(self) -> None:
        from apps.core.dependencies.business import resolve_request_org_access

        user = LawyerFactory()
        request = _factory.get("/api/v1/search")
        request.user = user
        cached = {"lawyers": {user.id}, "team_ids": set(), "extra_cases": set()}
        request.org_access = cached
        assert resolve_request_org_access(request) is cached

    def test_anonymous_returns_none(self) -> None:
        from django.contrib.auth.models import AnonymousUser

        from apps.core.dependencies.business import resolve_request_org_access

        request = _factory.get("/api/v1/search")
        request.user = AnonymousUser()
        with patch("apps.organization.middleware.get_or_compute_org_access") as mock_compute:
            assert resolve_request_org_access(request) is None
        mock_compute.assert_not_called()


class TestProjectFields:
    """项目语义字段（前端统称 projects）：cases 带所属委托合同的 id/名称/类型，
    contracts 带 case_type——前端据此把案件挂在合同分组下并分流
    /projects/:id（诉讼）或 /projects/:id/nonlit（非诉）。"""

    @pytest.mark.django_db
    def test_case_hit_carries_contract_info(self) -> None:
        admin = LawyerFactory(is_admin=True)
        contract = ContractFactory(name="张三委托代理合同", case_type=CaseType.CIVIL)
        case = CaseFactory(name="张三买卖合同纠纷一审", contract=contract)

        results = search_cases("张三", 10, user=admin)
        assert [r.id for r in results] == [case.id]
        hit = results[0]
        assert hit.contract_id == contract.id
        assert hit.contract_name == "张三委托代理合同"
        assert hit.case_type == CaseType.CIVIL

    @pytest.mark.django_db
    def test_case_without_contract_gives_empty_project_fields(self) -> None:
        """历史孤案（contract 为空）：contract_id=None，前端按未建页处理。"""
        from apps.cases.models import Case
        from apps.core.models.enums import SimpleCaseType

        admin = LawyerFactory(is_admin=True)
        Case.objects.create(name="王二历史孤案", case_type=SimpleCaseType.CIVIL)

        hit = search_cases("历史孤案", 10, user=admin)[0]
        assert hit.contract_id is None
        assert hit.contract_name == ""
        assert hit.case_type == ""

    @pytest.mark.django_db
    def test_contract_hit_carries_case_type(self) -> None:
        admin = LawyerFactory(is_admin=True)
        contract = _make_contract_with_assignment(admin, "李四常年法律顾问合同")
        contract.case_type = CaseType.ADVISOR
        contract.save(update_fields=["case_type"])

        results = search_contracts("李四", 10, user=admin, org_access=None)
        assert [r.id for r in results] == [contract.id]
        assert results[0].case_type == CaseType.ADVISOR


class TestGlobalSearchEndpoint:
    # 视图内搜索走 thread_sensitive=False 工作线程（独立 DB 连接），
    # 须用事务库让数据跨连接可见
    @pytest.mark.django_db(transaction=True)
    def test_http_admin_search_returns_full_phone_and_side(self) -> None:
        """HTTP 层冒烟：管理员经会话认证搜索，电话原样出参，side 透出到 JSON。"""
        from django.test import Client as TestClient

        admin = LawyerFactory(is_admin=True, is_staff=True)
        Client.objects.create(name="赵五", phone="13711112222", is_our_client=True)  # privacy-allow 虚构号码
        case = CaseFactory(name="HTTP冒烟案件")

        client = TestClient()
        client.force_login(admin)
        resp = client.get("/api/v1/search", {"q": "HTTP冒烟"})
        assert resp.status_code == 200
        payload = resp.json()
        assert any(item["id"] == case.id for item in payload["cases"])
        # 项目语义字段透出到 JSON（前端按合同分组 + 路由分流要用）
        case_hit = next(item for item in payload["cases"] if item["id"] == case.id)
        assert case_hit["contract_id"] == case.contract_id
        assert case_hit["contract_name"] == case.contract.name
        assert case_hit["case_type"] == case.contract.case_type
        # 未命中关键词的客户不出现在结果里
        assert payload["clients"] == []
        # 非当事人类别 side 恒为空串
        assert all(item["side"] == "" for item in payload["cases"])

        resp_client = client.get("/api/v1/search", {"q": "赵五"})
        assert resp_client.status_code == 200
        hits = resp_client.json()["clients"]
        assert [c["subtitle"] for c in hits] == ["13711112222"]  # privacy-allow 虚构号码
        assert [c["side"] for c in hits] == ["ours"]

    @pytest.mark.django_db(transaction=True)
    def test_http_lawyer_cannot_see_others_case(self) -> None:
        from django.test import Client as TestClient

        lawyer_b = LawyerFactory()
        case = _make_case_with_assignment(lawyer_b, "他人专属案件HTTP")
        lawyer_a = LawyerFactory()

        client = TestClient()
        client.force_login(lawyer_a)
        resp = client.get("/api/v1/search", {"q": "他人专属"})
        assert resp.status_code == 200
        assert resp.json()["cases"] == []

        client.force_login(lawyer_b)
        resp_b = client.get("/api/v1/search", {"q": "他人专属"})
        assert [item["id"] for item in resp_b.json()["cases"]] == [case.id]
