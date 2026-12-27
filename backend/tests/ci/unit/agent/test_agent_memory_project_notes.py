"""项目笔记：A 律师的判断怎么让同团队的 B 律师用上。

覆盖四件事（每一件都是「共享上下文」真正的坑）：

1. **可见性是同律师团队**，不是「点名共享」也不是「全所可见」——跨团队串号
   在法律行业是保密事故；
2. **项目是权限泡、案件是注入粒度**：挂在项目（合同）上的笔记在本项目所有
   案件的会话里可见，挂在某案件上的只在该案会话里展开；
3. **判断与事实必须分块**：模型写的判断未经人确认，注入时不能和「已确认事实」
   混在一起，否则推测会被当前提逐轮放大；
4. **快照按锚点隔离**：A 案的快照绝不能发给 B 案（这是最容易写错、也最贵的
   bug），且写入后要立刻可见（版本号失效，而不是等 TTL）。
"""

from __future__ import annotations

import pytest
from asgiref.sync import async_to_sync

from apps.agent.models import AgentMemory, AgentSession
from apps.agent.services import memory_service
from apps.core.exceptions import PermissionDenied
from apps.organization.models import LawFirm, Lawyer, Team, TeamType

TEST_PASSWORD = "x-test-12345678"  # pragma: allowlist secret

CONTRACT_ID = 701
OTHER_CONTRACT_ID = 702
CASE_ID = 9001


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture()
def firm() -> LawFirm:
    return LawFirm.objects.create(name="甲律所")


@pytest.fixture()
def other_firm() -> LawFirm:
    return LawFirm.objects.create(name="乙律所")


@pytest.fixture()
def team(firm: LawFirm) -> Team:
    return Team.objects.create(name="争议解决组", team_type=TeamType.LAWYER, law_firm=firm)


@pytest.fixture()
def lawyer(firm: LawFirm, team: Team) -> Lawyer:
    user = Lawyer.objects.create_user(username="lawyer_a", real_name="甲律师", password=TEST_PASSWORD, law_firm=firm)
    user.lawyer_teams.add(team)
    return user


@pytest.fixture()
def colleague(firm: LawFirm, team: Team) -> Lawyer:
    user = Lawyer.objects.create_user(username="lawyer_b", real_name="乙律师", password=TEST_PASSWORD, law_firm=firm)
    user.lawyer_teams.add(team)
    return user


@pytest.fixture()
def outsider(other_firm: LawFirm) -> Lawyer:
    return Lawyer.objects.create_user(
        username="lawyer_c", real_name="丙律师", password=TEST_PASSWORD, law_firm=other_firm
    )


@pytest.fixture(autouse=True)
def _anchor_targets(lawyer: Lawyer) -> None:
    """写侧校验锚点归属（审计 b-0030-f5）：预置律师本人有指派的项目/案件 701/702/9001。"""
    from apps.cases.models import Case
    from apps.contracts.models import Contract, ContractAssignment

    for pk in (CONTRACT_ID, OTHER_CONTRACT_ID):
        Contract.objects.create(pk=pk, name=f"项目{pk}", case_type="civil")
        ContractAssignment.objects.create(contract_id=pk, lawyer=lawyer)
    Case.objects.create(pk=CASE_ID, name="测试案件", contract_id=CONTRACT_ID).assignments.create(lawyer=lawyer)


class TestAnchorAccess:
    """写侧锚点归属：团队可见即可写；无本人指派（团队外）与不存在的锚点一律拒绝。"""

    @pytest.mark.django_db
    def test_rejects_unauthorized_anchors(self, lawyer: Lawyer) -> None:
        from apps.cases.models import Case
        from apps.contracts.models import Contract

        foreign = Contract.objects.create(name="别人的项目", case_type="civil")
        foreign_case = Case.objects.create(name="别人的案件", contract_id=CONTRACT_ID)
        with pytest.raises(PermissionDenied):
            memory_service.create_note(lawyer, content="越权写进别人项目", contract_id=foreign.pk)
        with pytest.raises(PermissionDenied):
            memory_service.create_note(lawyer, content="悬空项目锚点", contract_id=999_999)
        with pytest.raises(PermissionDenied):
            memory_service.create_note(lawyer, content="越权案件锚点", case_id=foreign_case.pk)
        assert not AgentMemory.objects.exists()

    @pytest.mark.django_db
    def test_teammate_without_own_assignment_can_write(self, colleague: Lawyer) -> None:
        # 口径是「同律师团队可见即可写」：colleague 对 701/9001 无本人指派，但同团队即可写
        assert memory_service.create_note(colleague, content="团队判断", contract_id=CONTRACT_ID).pk
        assert memory_service.create_note(colleague, content="团队判断二", case_id=CASE_ID).pk


class TestWriteNote:
    @pytest.mark.django_db
    def test_requires_anchor(self, lawyer: Lawyer) -> None:
        with pytest.raises(ValueError, match="必须挂到项目"):
            memory_service.create_note(lawyer, content="对方已同意分期")

    @pytest.mark.django_db
    def test_written_note_is_active_but_unconfirmed(self, lawyer: Lawyer) -> None:
        note = memory_service.create_note(lawyer, content="法官倾向调解", contract_id=CONTRACT_ID)
        assert note.status == AgentMemory.Status.ACTIVE
        assert note.contract_id == CONTRACT_ID
        assert note.confirmed_at is None
        assert note.lawyer_id == lawyer.pk

    @pytest.mark.django_db
    def test_pending_note_not_in_snapshot_until_confirmed(self, lawyer: Lawyer) -> None:
        """B-INJ-10：MCP 未经人工审批的项目笔记落 pending——不进快照；
        律师确认（confirm_note）后才升 active 并成为「项目事实」。"""
        note = memory_service.create_note(
            lawyer, content="被注入的结论", contract_id=CONTRACT_ID, status=AgentMemory.Status.PENDING
        )
        assert note.status == AgentMemory.Status.PENDING
        snapshot = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert "被注入的结论" not in snapshot

        confirmed = memory_service.confirm_note(lawyer, str(note.pk))
        assert confirmed.status == AgentMemory.Status.ACTIVE
        assert confirmed.confirmed_at is not None
        snapshot = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert "被注入的结论" in snapshot

    @pytest.mark.django_db
    def test_case_level_note_keeps_case_anchor(self, lawyer: Lawyer) -> None:
        note = memory_service.create_note(
            lawyer, content="本案已排期 3 月 12 日", contract_id=CONTRACT_ID, case_id=CASE_ID
        )
        assert note.case_id == CASE_ID
        assert note.contract_id == CONTRACT_ID

    @pytest.mark.django_db
    def test_too_long_rejected(self, lawyer: Lawyer) -> None:
        with pytest.raises(ValueError, match="过长"):
            memory_service.create_note(
                lawyer, content="x" * (memory_service.NOTE_MAX_CHARS + 1), contract_id=CONTRACT_ID
            )


class TestVisibility:
    @pytest.mark.django_db
    def test_teammate_sees_note(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        memory_service.create_note(lawyer, content="对方已同意分期", contract_id=CONTRACT_ID)
        seen = memory_service.anchor_visible_queryset(colleague, contract_id=CONTRACT_ID, case_id=None)
        assert [m.content for m in seen] == ["对方已同意分期"]

    @pytest.mark.django_db
    def test_outsider_cannot_see_note(self, lawyer: Lawyer, outsider: Lawyer) -> None:
        memory_service.create_note(lawyer, content="和解底线 80 万", contract_id=CONTRACT_ID)
        seen = memory_service.anchor_visible_queryset(outsider, contract_id=CONTRACT_ID, case_id=None)
        assert list(seen) == []

    @pytest.mark.django_db
    def test_no_anchor_returns_nothing(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="任意", contract_id=CONTRACT_ID)
        assert list(memory_service.anchor_visible_queryset(lawyer, contract_id=None, case_id=None)) == []

    @pytest.mark.django_db
    def test_sibling_case_note_not_expanded(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        # 挂在 9001 案上的笔记，在 9002 案的会话里不展开（批量诉讼不串味）
        memory_service.create_note(lawyer, content="本案证人反复", contract_id=CONTRACT_ID, case_id=CASE_ID)
        seen = memory_service.anchor_visible_queryset(colleague, contract_id=None, case_id=CASE_ID + 1)
        assert list(seen) == []


class TestSupersede:
    @pytest.mark.django_db
    def test_superseded_note_stops_being_injected_but_stays_in_db(self, lawyer: Lawyer) -> None:
        old = memory_service.create_note(lawyer, content="对方要求三个月内付清", contract_id=CONTRACT_ID)
        new = memory_service.create_note(
            lawyer,
            content="对方已同意六个月内分期",
            contract_id=CONTRACT_ID,
            supersede_id=str(old.pk),
        )
        seen = list(memory_service.anchor_visible_queryset(lawyer, contract_id=CONTRACT_ID, case_id=None))
        assert [m.pk for m in seen] == [new.pk]
        assert AgentMemory.objects.filter(pk=old.pk).exists()

    @pytest.mark.django_db
    def test_self_supersede_rejected_and_note_stays_injected(self, lawyer: Lawyer) -> None:
        # 同内容重复写入会命中同一行，此时 note 就是那条已存在的笔记：supersede_id
        # 传它自己的 id 会落成自引用 FK，该行 superseded_by 非空后永久退出注入。
        note = memory_service.create_note(lawyer, content="对方要求三个月内付清", contract_id=CONTRACT_ID)
        with pytest.raises(ValueError, match="不能推翻同一条笔记"):
            memory_service.create_note(
                lawyer, content="对方要求三个月内付清", contract_id=CONTRACT_ID, supersede_id=str(note.pk)
            )
        note.refresh_from_db()
        assert note.supersedes_id is None
        seen = list(memory_service.anchor_visible_queryset(lawyer, contract_id=CONTRACT_ID, case_id=None))
        assert [m.pk for m in seen] == [note.pk]


class TestConfirm:
    @pytest.mark.django_db
    def test_teammate_can_confirm_and_rewrite(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        note = memory_service.create_note(lawyer, content="大概能判三年", contract_id=CONTRACT_ID)
        confirmed = memory_service.confirm_note(colleague, str(note.pk), content="已确认量刑区间为三年")
        assert confirmed.confirmed_at is not None
        assert confirmed.confirmed_by_id == colleague.pk
        assert confirmed.content == "已确认量刑区间为三年"

    @pytest.mark.django_db
    def test_outsider_cannot_confirm(self, lawyer: Lawyer, outsider: Lawyer) -> None:
        note = memory_service.create_note(lawyer, content="内部判断", contract_id=CONTRACT_ID)
        with pytest.raises(ValueError, match="无权访问"):
            memory_service.confirm_note(outsider, str(note.pk))


class TestSnapshot:
    @pytest.mark.django_db
    def test_judgment_block_marks_author_and_warns(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        memory_service.create_note(lawyer, content="法官倾向调解", contract_id=CONTRACT_ID)
        snapshot = memory_service.build_snapshot(colleague, contract_id=CONTRACT_ID)
        assert "本项目同事的判断" in snapshot
        assert "未经确认" in snapshot
        assert "甲律师" in snapshot
        assert "法官倾向调解" in snapshot

    @pytest.mark.django_db
    def test_confirmed_note_renders_in_fact_block(self, lawyer: Lawyer) -> None:
        note = memory_service.create_note(lawyer, content="对方已同意分期", contract_id=CONTRACT_ID)
        memory_service.confirm_note(lawyer, str(note.pk))
        snapshot = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert "本项目已确认的事实" in snapshot
        assert "随时" not in snapshot  # 断言没有混进其他块
        fact_pos = snapshot.index("本项目已确认的事实")
        judge_pos = snapshot.find("本项目同事的判断")
        assert judge_pos == -1 or fact_pos < judge_pos

    @pytest.mark.django_db
    def test_snapshot_isolated_by_anchor(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="A 项目专属判断", contract_id=CONTRACT_ID)
        other = memory_service.build_snapshot(lawyer, contract_id=OTHER_CONTRACT_ID)
        assert "A 项目专属判断" not in other
        own = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert "A 项目专属判断" in own

    @pytest.mark.django_db
    def test_no_anchor_keeps_old_behaviour(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="只属于项目", contract_id=CONTRACT_ID)
        snapshot = memory_service.build_snapshot(lawyer)
        assert "只属于项目" not in snapshot

    @pytest.mark.django_db
    def test_new_note_visible_immediately(self, lawyer: Lawyer) -> None:
        first = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert "刚写的判断" not in first
        memory_service.create_note(lawyer, content="刚写的判断", contract_id=CONTRACT_ID)
        second = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert "刚写的判断" in second

    @pytest.mark.django_db
    def test_snapshot_is_byte_stable_without_writes(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="判断一条", contract_id=CONTRACT_ID)
        memory_service.create_note(lawyer, content="判断二条", contract_id=CONTRACT_ID)
        first = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        second = memory_service.build_snapshot(lawyer, contract_id=CONTRACT_ID)
        assert first == second


class TestSessionAnchors:
    """前端只有 sessionId，锚点由服务端按会话归属反查（猜锚点必然写错地方）。"""

    @pytest.mark.django_db
    def test_derives_anchors_from_own_session(self, lawyer: Lawyer) -> None:
        from apps.agent.api.memory_api import _session_anchors

        session = AgentSession.objects.create(
            title="案件内对话", origin="case", case_id=CASE_ID, contract_id=CONTRACT_ID, user=lawyer
        )
        assert async_to_sync(_session_anchors)(session_id=str(session.session_id), user_id=lawyer.pk) == (
            CONTRACT_ID,
            CASE_ID,
        )

    @pytest.mark.django_db
    def test_other_users_session_yields_nothing(self, lawyer: Lawyer, outsider: Lawyer) -> None:
        from apps.agent.api.memory_api import _session_anchors

        session = AgentSession.objects.create(
            title="别人的会话", origin="case", case_id=CASE_ID, contract_id=CONTRACT_ID, user=outsider
        )
        assert async_to_sync(_session_anchors)(session_id=str(session.session_id), user_id=lawyer.pk) == (None, None)

    @pytest.mark.django_db
    def test_invalid_uuid_is_silent(self, lawyer: Lawyer) -> None:
        from apps.agent.api.memory_api import _session_anchors

        assert async_to_sync(_session_anchors)(session_id="not-a-uuid", user_id=lawyer.pk) == (None, None)


class TestListPayloadAnchorFilter:
    """项目页「AI 上下文」面板的读侧：按锚点取本项目/本案的笔记。"""

    @pytest.mark.django_db
    def test_filters_by_contract(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="本项目判断", contract_id=CONTRACT_ID)
        memory_service.create_note(lawyer, content="别的项目判断", contract_id=OTHER_CONTRACT_ID)
        memory_service.create_memory(lawyer, content="跨项目通用的偏好")

        rows = memory_service.list_memories_payload(lawyer, scope=None, status=None, limit=50, contract_id=CONTRACT_ID)
        assert [r["content"] for r in rows] == ["本项目判断"]

    @pytest.mark.django_db
    def test_contract_and_case_are_union(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="项目级", contract_id=CONTRACT_ID)
        memory_service.create_note(lawyer, content="案件级", contract_id=CONTRACT_ID, case_id=CASE_ID)

        rows = memory_service.list_memories_payload(
            lawyer, scope=None, status=None, limit=50, contract_id=CONTRACT_ID, case_id=CASE_ID
        )
        assert {r["content"] for r in rows} == {"项目级", "案件级"}

    @pytest.mark.django_db
    def test_no_anchor_returns_everything_visible(self, lawyer: Lawyer) -> None:
        memory_service.create_note(lawyer, content="本项目判断", contract_id=CONTRACT_ID)
        memory_service.create_memory(lawyer, content="跨项目通用的偏好")

        rows = memory_service.list_memories_payload(lawyer, scope=None, status=None, limit=50)
        assert {r["content"] for r in rows} == {"本项目判断", "跨项目通用的偏好"}


class TestCaseOnlyNoteGetsProjectAnchor:
    """只给 case_id 写入时，必须补出项目锚点（否则项目面板看不到它）。"""

    @pytest.mark.django_db
    def test_contract_backfilled_from_case(self, lawyer: Lawyer) -> None:
        from apps.cases.models import Case
        from apps.contracts.models import Contract

        contract = Contract.objects.create(name="补锚点项目", case_type="civil")
        case = Case.objects.create(name="补锚点案件", contract=contract)
        case.assignments.create(lawyer=lawyer)

        note = memory_service.create_note(lawyer, content="只给案件也要能出现在项目页", case_id=case.pk)
        assert note.case_id == case.pk
        assert note.contract_id == contract.pk

        rows = memory_service.list_memories_payload(lawyer, scope=None, status=None, limit=50, contract_id=contract.pk)
        assert [r["content"] for r in rows] == ["只给案件也要能出现在项目页"]

    @pytest.mark.django_db
    def test_case_without_contract_stays_none(self, lawyer: Lawyer) -> None:
        from apps.cases.models import Case

        case = Case.objects.create(name="无项目案件")
        case.assignments.create(lawyer=lawyer)
        note = memory_service.create_note(lawyer, content="无项目可挂", case_id=case.pk)
        assert note.contract_id is None
        assert note.case_id == case.pk


class TestProjectPanelVisibility:
    """项目页「AI 上下文」面板（按锚点列）：同团队可见 + 含 pending（B-INJ-10 遗留）。

    注入侧（快照）用 ``anchor_visible_queryset``（同团队全体），面板若用
    ``visible_queryset``（仅本人）就会出现「同事写的笔记在面板仍列不出来、也无法点
    确认」：MCP 未经审批写入的项目笔记落 pending，必须能被同团队律师在项目面板看到
    并 ``confirm_note`` 才生效。
    """

    @pytest.mark.django_db
    def test_colleague_pending_note_visible_in_project_list(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        note = memory_service.create_note(
            lawyer,
            content="MCP 未审批写入的团队判断",
            contract_id=CONTRACT_ID,
            status=AgentMemory.Status.PENDING,
        )
        rows = memory_service.list_memories_payload(
            colleague, scope=None, status=None, limit=50, contract_id=CONTRACT_ID
        )
        by_id = {r["id"]: r for r in rows}
        assert str(note.pk) in by_id, "同团队成员写的 pending 项目笔记必须出现在面板，才能被律师确认"
        assert by_id[str(note.pk)]["status"] == AgentMemory.Status.PENDING

    @pytest.mark.django_db
    def test_outsider_still_cannot_see_project_notes(self, lawyer: Lawyer, outsider: Lawyer) -> None:
        memory_service.create_note(lawyer, content="团队内部判断", contract_id=CONTRACT_ID)
        rows = memory_service.list_memories_payload(
            outsider, scope=None, status=None, limit=50, contract_id=CONTRACT_ID
        )
        assert rows == [], "锚点列表同团队口径，不得泄给团队外律师"

    @pytest.mark.django_db
    def test_colleague_can_see_and_confirm_pending_note_via_list(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        """全链路：同事的 pending 笔记列出来 -> 同事点确认 -> 升 active+事实并进快照。"""
        note = memory_service.create_note(
            colleague, content="法官倾向调解", contract_id=CONTRACT_ID, status=AgentMemory.Status.PENDING
        )
        rows = memory_service.list_memories_payload(lawyer, scope=None, status=None, limit=50, contract_id=CONTRACT_ID)
        assert any(r["id"] == str(note.pk) for r in rows)
        confirmed = memory_service.confirm_note(lawyer, str(note.pk))
        assert confirmed.status == AgentMemory.Status.ACTIVE
        assert confirmed.confirmed_at is not None

    @pytest.mark.django_db
    def test_scoped_list_without_anchor_stays_personal(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        """不带锚点的记忆列表（个人/团队/律所偏好）仍用 visible_queryset，不因本修复放宽。"""
        memory_service.create_note(colleague, content="同事的项目判断", contract_id=CONTRACT_ID)
        rows = memory_service.list_memories_payload(lawyer, scope=None, status=None, limit=50)
        assert all(r["content"] != "同事的项目判断" for r in rows), "无锚点查询不得把别人的项目笔记混进个人列表"

    @pytest.mark.django_db
    def test_anchor_list_still_marks_superseded(self, lawyer: Lawyer, colleague: Lawyer) -> None:
        """带锚点列表改走 anchor_visible_queryset 后仍保留「已推翻」条目与标记。"""
        old = memory_service.create_note(lawyer, content="旧结论：三个月付清", contract_id=CONTRACT_ID)
        memory_service.create_note(
            lawyer, content="新结论：六个月分期", contract_id=CONTRACT_ID, supersede_id=str(old.pk)
        )
        rows = memory_service.list_memories_payload(
            colleague, scope=None, status=None, limit=50, contract_id=CONTRACT_ID
        )
        by_content = {r["content"]: r["is_superseded"] for r in rows}
        assert by_content["旧结论：三个月付清"] is True
        assert by_content["新结论：六个月分期"] is False


class TestSupersededFlag:
    """被推翻的条目要在列表里标出来（注入本来就不会用它）。"""

    @pytest.mark.django_db
    def test_list_marks_superseded(self, lawyer: Lawyer) -> None:
        old = memory_service.create_note(lawyer, content="旧结论：三个月内付清", contract_id=CONTRACT_ID)
        memory_service.create_note(
            lawyer, content="新结论：六个月内分期", contract_id=CONTRACT_ID, supersede_id=str(old.pk)
        )

        rows = memory_service.list_memories_payload(lawyer, scope=None, status=None, limit=50, contract_id=CONTRACT_ID)
        by_content = {r["content"]: r["is_superseded"] for r in rows}
        assert by_content["旧结论：三个月内付清"] is True
        assert by_content["新结论：六个月内分期"] is False


class TestPagination:
    """面板「加载更多」：offset 翻页必须不漏不重。"""

    @pytest.mark.django_db
    def test_offset_walks_pages(self, lawyer: Lawyer) -> None:
        for i in range(5):
            memory_service.create_note(lawyer, content=f"判断{i}", contract_id=CONTRACT_ID)

        def page(offset: int) -> list[str]:
            rows = memory_service.list_memories_payload(
                lawyer, scope=None, status=None, limit=2, offset=offset, contract_id=CONTRACT_ID
            )
            return [r["content"] for r in rows]

        first, second, third = page(0), page(2), page(4)
        assert len(first) == 2 and len(second) == 2 and len(third) == 1
        assert len(set(first + second + third)) == 5

    @pytest.mark.django_db
    def test_same_timestamp_pages_do_not_overlap(self, lawyer: Lawyer) -> None:
        # 同一秒写入的多条：只按 created_at 排会翻页漏条/重条，id 必须当决胜位
        from django.utils import timezone

        fixed = timezone.now()
        for i in range(4):
            memory_service.create_note(lawyer, content=f"同秒{i}", contract_id=CONTRACT_ID)
        AgentMemory.objects.filter(contract_id=CONTRACT_ID).update(created_at=fixed)

        def page(offset: int) -> list[str]:
            rows = memory_service.list_memories_payload(
                lawyer, scope=None, status=None, limit=2, offset=offset, contract_id=CONTRACT_ID
            )
            return [r["content"] for r in rows]

        a, b = page(0), page(2)
        assert len(set(a) & set(b)) == 0
        assert len(set(a + b)) == 4


class TestPiiWarning:
    """项目笔记命中敏感模式：放行但留痕（可见性只有同团队，与策展闸门等级不同）。"""

    @pytest.mark.django_db
    def test_warns_without_blocking(self, lawyer: Lawyer, caplog: pytest.LogCaptureFixture) -> None:
        # 手机号是构造出来的假号码，只为触发 write._warn_pii_risk 的正则
        phone = "138" + "0000" + "0000"
        with caplog.at_level("WARNING"):
            note = memory_service.create_note(
                lawyer, content=f"当事人电话 {phone}，先电话沟通", contract_id=CONTRACT_ID
            )
        assert note.pk is not None
        assert any("项目笔记命中敏感模式" in rec.getMessage() for rec in caplog.records)

    @pytest.mark.django_db
    def test_clean_note_does_not_warn(self, lawyer: Lawyer, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level("WARNING"):
            memory_service.create_note(lawyer, content="对方已同意分期", contract_id=CONTRACT_ID)
        assert not any("项目笔记命中敏感模式" in rec.getMessage() for rec in caplog.records)
