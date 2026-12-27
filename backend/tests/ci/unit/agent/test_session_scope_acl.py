"""会话范围（case_id / contract_id）行级 ACL 回归（A-09）。

覆盖：
1. 建会话（create_session / POST /agent/sessions）绑定案件或合同时必须过
   CaseAccessPolicy / ContractAccessPolicy 同口径校验：无权或不存在一律 400，
   且不落库；
2. 本人有指派（含同团队可见）的案件 / 合同可正常绑定；
3. 列表 / annotate_scope_names 只对当前用户可见的实体返回真实名称，无权或
   不存在回退 ``案件 #id`` / ``合同 #id``，不泄露跨案件 / 合同名称；
4. 内部调用（子任务 / fork / 存量回填）不传 ``user`` 时保持原行为。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import async_to_sync

from apps.testing.factories import LawyerFactory

TEST_PASSWORD = "x-test-12345678"  # pragma: allowlist secret
BASE = "/api/v1/agent/sessions"


def _make_case_with_assignment(lawyer: Any, name: str = "某甲案件名称") -> Any:
    from apps.cases.models import Case, CaseAssignment

    case = Case.objects.create(name=name)
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    return case


def _make_contract_with_assignment(lawyer: Any, name: str = "某乙方项目名称") -> Any:
    from apps.contracts.models import Contract, ContractAssignment

    contract = Contract.objects.create(name=name, case_type="civil")
    ContractAssignment.objects.create(contract=contract, lawyer=lawyer)
    return contract


def _make_user_client(username: str) -> tuple[Any, Any]:
    """建一个普通律师 + 已登录客户端（真实会话鉴权路径）。"""
    from django.test import Client

    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"范围ACL所-{username}")
    user = Lawyer.objects.create_user(username=username, password=TEST_PASSWORD, law_firm=firm)
    client = Client()
    client.force_login(user)
    return user, client


class TestEnsureScopeAccessibleUnit:
    """非 DB 定向：范围校验的委派与失败口径（不触碰数据库）。"""

    def test_checks_case_and_contract_in_order(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import bot_service, session_service

        calls: list[tuple[str, int, Any]] = []

        async def fake_ensure(scope: str, ref_id: int, *, user: Any) -> None:
            calls.append((scope, ref_id, user))

        monkeypatch.setattr(bot_service, "_ensure_scope_accessible", fake_ensure)
        user = SimpleNamespace(pk=5)
        async_to_sync(session_service.ensure_session_scope_accessible)(user=user, case_id=3, contract_id=4)

        assert calls == [("case", 3, user), ("contract", 4, user)]

    def test_no_scope_is_noop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import bot_service, session_service

        ensure = AsyncMock()
        monkeypatch.setattr(bot_service, "_ensure_scope_accessible", ensure)
        async_to_sync(session_service.ensure_session_scope_accessible)(user=SimpleNamespace(pk=5))

        ensure.assert_not_called()

    def test_invisible_case_raises_validation_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import bot_service
        from apps.core.exceptions import ValidationException

        monkeypatch.setattr(bot_service, "_scope_visible_to_user", lambda scope, ref_id, user: False)
        with pytest.raises(ValidationException, match="案件不存在或无权访问"):
            async_to_sync(bot_service._ensure_scope_accessible)("case", 9, user=SimpleNamespace(pk=1))

    def test_invisible_contract_raises_validation_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import bot_service
        from apps.core.exceptions import ValidationException

        monkeypatch.setattr(bot_service, "_scope_visible_to_user", lambda scope, ref_id, user: False)
        with pytest.raises(ValidationException, match="项目不存在或无权访问"):
            async_to_sync(bot_service._ensure_scope_accessible)("contract", 9, user=SimpleNamespace(pk=1))


class TestCreateSessionScopeSentinel:
    """非 DB 定向：显式传 user（即使 None）必须校验；内部调用不传 user 保持放行。"""

    def _patch_storage(self, monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict[str, Any]], AsyncMock]:
        from apps.agent.services import session_service

        created: list[dict[str, Any]] = []

        async def fake_acreate(**kwargs: Any) -> Any:
            created.append(kwargs)
            return SimpleNamespace(**kwargs)

        fake_model = SimpleNamespace(objects=SimpleNamespace(acreate=fake_acreate))
        monkeypatch.setattr(session_service, "AgentSession", fake_model)
        monkeypatch.setattr(session_service, "resolve_contract_id", AsyncMock(return_value=None))
        monkeypatch.setattr(session_service, "default_agent_kind", lambda: "pi")
        ensure = AsyncMock()
        monkeypatch.setattr(session_service, "ensure_session_scope_accessible", ensure)
        return created, ensure

    def test_explicit_user_triggers_scope_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import session_service

        created, ensure = self._patch_storage(monkeypatch)
        user = SimpleNamespace(pk=1)
        async_to_sync(session_service.create_session)(title="t", user_id=1, origin="case", case_id=7, user=user)

        ensure.assert_awaited_once_with(user=user, case_id=7, contract_id=None)
        assert len(created) == 1
        assert created[0]["case_id"] == 7

    def test_explicit_none_user_is_fail_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import session_service

        _created, ensure = self._patch_storage(monkeypatch)
        ensure.side_effect = RuntimeError("fail-closed")
        with pytest.raises(RuntimeError, match="fail-closed"):
            async_to_sync(session_service.create_session)(title="t", user_id=None, origin="case", case_id=7, user=None)
        ensure.assert_awaited_once()

    def test_internal_caller_without_user_skips_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.services import session_service

        created, ensure = self._patch_storage(monkeypatch)
        async_to_sync(session_service.create_session)(title="t", user_id=None, origin="case", case_id=7)

        ensure.assert_not_awaited()
        assert len(created) == 1


class TestCreateSessionScopeAcl:
    @pytest.mark.django_db
    def test_foreign_case_rejected_and_nothing_created(self) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services.session_service import create_session
        from apps.core.exceptions import ValidationException

        owner, intruder = LawyerFactory(), LawyerFactory()
        case = _make_case_with_assignment(owner, "他人名下案件")

        with pytest.raises(ValidationException, match="案件不存在或无权访问"):
            async_to_sync(create_session)(
                title="越权会话", user_id=intruder.pk, origin="case", case_id=case.pk, user=intruder
            )
        assert not AgentSession.objects.filter(user_id=intruder.pk).exists()

    @pytest.mark.django_db
    def test_foreign_contract_rejected_and_nothing_created(self) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services.session_service import create_session
        from apps.core.exceptions import ValidationException

        owner, intruder = LawyerFactory(), LawyerFactory()
        contract = _make_contract_with_assignment(owner, "他人名下项目")

        with pytest.raises(ValidationException, match="项目不存在或无权访问"):
            async_to_sync(create_session)(
                title="越权会话", user_id=intruder.pk, origin="contract", contract_id=contract.pk, user=intruder
            )
        assert not AgentSession.objects.filter(user_id=intruder.pk).exists()

    @pytest.mark.django_db
    def test_missing_scope_entity_rejected(self) -> None:
        from apps.agent.services.session_service import create_session
        from apps.core.exceptions import ValidationException

        lawyer = LawyerFactory()
        with pytest.raises(ValidationException, match="案件不存在或无权访问"):
            async_to_sync(create_session)(title="悬空", user_id=lawyer.pk, origin="case", case_id=999_999, user=lawyer)

    @pytest.mark.django_db
    def test_missing_user_rejected_when_scope_given(self) -> None:
        from apps.agent.services.session_service import create_session
        from apps.core.exceptions import ValidationException

        case = _make_case_with_assignment(LawyerFactory())

        with pytest.raises(ValidationException, match="案件不存在或无权访问"):
            async_to_sync(create_session)(title="匿名", user_id=None, origin="case", case_id=case.pk, user=None)

    @pytest.mark.django_db
    def test_assigned_case_and_contract_allowed(self) -> None:
        from apps.agent.services.session_service import create_session

        lawyer = LawyerFactory()
        case = _make_case_with_assignment(lawyer)
        contract = _make_contract_with_assignment(lawyer)

        case_session = async_to_sync(create_session)(
            title="案件会话", user_id=lawyer.pk, origin="case", case_id=case.pk, user=lawyer
        )
        contract_session = async_to_sync(create_session)(
            title="项目会话", user_id=lawyer.pk, origin="contract", contract_id=contract.pk, user=lawyer
        )

        assert case_session.case_id == case.pk
        assert contract_session.contract_id == contract.pk

    @pytest.mark.django_db
    def test_team_member_can_bind_team_case(self) -> None:
        from apps.agent.services.session_service import create_session
        from apps.organization.models import LawFirm, Team, TeamType

        firm = LawFirm.objects.create(name="团队共享律所")
        team = Team.objects.create(name="共享团队", team_type=TeamType.LAWYER, law_firm=firm)
        owner = LawyerFactory(law_firm=firm)
        teammate = LawyerFactory(law_firm=firm)
        owner.lawyer_teams.add(team)
        teammate.lawyer_teams.add(team)
        case = _make_case_with_assignment(owner)

        session = async_to_sync(create_session)(
            title="团队案件会话", user_id=teammate.pk, origin="case", case_id=case.pk, user=teammate
        )

        assert session.case_id == case.pk

    @pytest.mark.django_db
    def test_http_create_cross_user_case_returns_400(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.api import session_api
        from apps.agent.models import AgentSession

        monkeypatch.setattr(session_api, "available_backend_kinds", lambda: ["pi"])
        owner, _ = _make_user_client("scope-owner")
        intruder, client = _make_user_client("scope-intruder")
        case = _make_case_with_assignment(owner, "他人跨案名称")

        resp = client.post(
            BASE,
            data={"title": "越权", "origin": "case", "case_id": case.pk, "agent_kind": "pi"},
            content_type="application/json",
        )

        assert resp.status_code == 400
        body = resp.json()
        assert "不存在或无权访问" in body["message"]
        assert not AgentSession.objects.filter(user_id=intruder.pk).exists()

    @pytest.mark.django_db
    def test_http_create_assigned_case_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.api import session_api
        from apps.agent.models import AgentSession

        monkeypatch.setattr(session_api, "available_backend_kinds", lambda: ["pi"])
        lawyer, client = _make_user_client("scope-own")
        case = _make_case_with_assignment(lawyer, "本人案件名称")

        resp = client.post(
            BASE,
            data={"title": "本人会话", "origin": "case", "case_id": case.pk, "agent_kind": "pi"},
            content_type="application/json",
        )

        assert resp.status_code == 200
        session_id = resp.json()["session_id"]
        assert AgentSession.objects.filter(session_id=session_id, case_id=case.pk).exists()


class TestSessionListScopeNameAcl:
    @pytest.mark.django_db
    def test_foreign_case_name_not_leaked_in_list(self) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services.session_service import list_sessions

        owner, intruder = LawyerFactory(), LawyerFactory()
        foreign_case = _make_case_with_assignment(owner, "他人跨案机密名称")
        own_case = _make_case_with_assignment(intruder, "本人案件名称")
        AgentSession.objects.create(title="越权旧会话", user=intruder, origin="case", case_id=foreign_case.pk)
        AgentSession.objects.create(title="本人会话", user=intruder, origin="case", case_id=own_case.pk)

        sessions = async_to_sync(list_sessions)(user_id=intruder.pk, limit=50)
        by_title = {s.title: s.scope_name for s in sessions}

        assert by_title["本人会话"] == "本人案件名称"
        assert by_title["越权旧会话"] == f"案件 #{foreign_case.pk}"
        assert "他人跨案机密名称" not in by_title["越权旧会话"]

    @pytest.mark.django_db
    def test_foreign_contract_name_not_leaked_in_list(self) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services.session_service import list_sessions
        from apps.client.models import Client
        from apps.contracts.models import Contract, ContractParty

        owner, intruder = LawyerFactory(), LawyerFactory()
        contract = _make_contract_with_assignment(owner, "他人委托合同名称")
        client = Client.objects.create(name="某某委托人", is_our_client=True)
        ContractParty.objects.create(contract=contract, client=client, role="PRINCIPAL")

        own_contract = _make_contract_with_assignment(intruder, "本人委托合同名称")
        own_client = Client.objects.create(name="本人委托人", is_our_client=True)
        ContractParty.objects.create(contract=own_contract, client=own_client, role="PRINCIPAL")

        AgentSession.objects.create(title="越权项目旧会话", user=intruder, origin="contract", contract_id=contract.pk)
        AgentSession.objects.create(title="本人项目会话", user=intruder, origin="contract", contract_id=own_contract.pk)

        sessions = async_to_sync(list_sessions)(user_id=intruder.pk, limit=50)
        by_title = {s.title: s.scope_name for s in sessions}

        assert by_title["本人项目会话"] == "本人委托人"
        assert by_title["越权项目旧会话"] == f"合同 #{contract.pk}"
        assert "某某委托人" not in by_title["越权项目旧会话"]

    @pytest.mark.django_db
    def test_owner_sees_real_contract_principal_name(self) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services.session_service import list_sessions
        from apps.client.models import Client
        from apps.contracts.models import ContractParty

        lawyer = LawyerFactory()
        contract = _make_contract_with_assignment(lawyer, "本人项目")
        client = Client.objects.create(name="某某委托客户", is_our_client=True)
        ContractParty.objects.create(contract=contract, client=client, role="PRINCIPAL")
        AgentSession.objects.create(title="项目会话", user=lawyer, origin="contract", contract_id=contract.pk)

        sessions = async_to_sync(list_sessions)(user_id=lawyer.pk, limit=50)

        assert [s.scope_name for s in sessions] == ["某某委托客户"]

    @pytest.mark.django_db
    def test_annotate_without_user_falls_back_to_ids(self) -> None:
        from apps.agent.models import AgentSession
        from apps.agent.services.session_service import annotate_scope_names

        owner = LawyerFactory()
        case = _make_case_with_assignment(owner, "无身份不可泄露的案件名")
        session = AgentSession.objects.create(title="t", origin="case", case_id=case.pk)

        annotated = async_to_sync(annotate_scope_names)([session], user=None)

        assert annotated[0].scope_name == f"案件 #{case.pk}"
