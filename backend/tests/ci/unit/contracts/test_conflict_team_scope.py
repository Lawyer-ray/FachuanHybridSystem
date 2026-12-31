"""利冲「律师团队」范围测试：只认 lawyer_teams，biz_teams 绝不参与。"""

from __future__ import annotations

import pytest

from apps.contracts.services.contract.conflict.team_scope import teammate_names_of_lawyer
from apps.organization.models import LawFirm, Lawyer, Team, TeamType
from apps.testing.factories import LawyerFactory


class TestTeammateNamesOfLawyerLightweight:
    """无 lawyer_teams 属性的轻量对象：直接返回空集，不碰 DB。"""

    def test_object_without_lawyer_teams_returns_empty_set(self) -> None:
        class FakeUser:
            id = 1
            real_name = "王律师"

        assert teammate_names_of_lawyer(FakeUser()) == set()

    def test_object_with_none_lawyer_teams_returns_empty_set(self) -> None:
        class FakeUser:
            lawyer_teams = None

        assert teammate_names_of_lawyer(FakeUser()) == set()


class _EmptyTeamManager:
    """只有 values_list('id') 的空团队管理器（模拟无团队律师）。"""

    def values_list(self, *args: object, **kwargs: object) -> list[int]:
        return []


class TestTeammateNamesOfLawyerNoTeam:
    def test_lawyer_without_teams_returns_empty_set(self) -> None:
        class NoTeamLawyer:
            lawyer_teams = _EmptyTeamManager()

        assert teammate_names_of_lawyer(NoTeamLawyer()) == set()


@pytest.mark.django_db
class TestTeammateNamesOfLawyer:
    def _lawyer(self, firm: LawFirm, *, real_name: str) -> Lawyer:
        lawyer = LawyerFactory(law_firm=firm)
        lawyer.real_name = real_name
        lawyer.save(update_fields=["real_name"])
        return lawyer

    def test_returns_real_names_of_same_lawyer_team(self) -> None:
        firm = LawFirm.objects.create(name="firm-ts-1")
        team = Team.objects.create(name="team-ts-1", team_type=TeamType.LAWYER, law_firm=firm)
        me = self._lawyer(firm, real_name="李律师")
        teammate = self._lawyer(firm, real_name="王律师")
        me.lawyer_teams.add(team)
        teammate.lawyer_teams.add(team)

        assert teammate_names_of_lawyer(me) == {"李律师", "王律师"}

    def test_biz_team_members_are_not_included(self) -> None:
        """同业务团队不同律师团队：不返回（同业务组仍属撞单要核）。"""
        firm = LawFirm.objects.create(name="firm-ts-2")
        biz_team = Team.objects.create(name="biz-ts-2", team_type=TeamType.BIZ, law_firm=firm)
        lawyer_team = Team.objects.create(name="team-ts-2", team_type=TeamType.LAWYER, law_firm=firm)
        me = self._lawyer(firm, real_name="李律师")
        biz_only = self._lawyer(firm, real_name="赵律师")
        me.lawyer_teams.add(lawyer_team)
        biz_only.biz_teams.add(biz_team)
        me.biz_teams.add(biz_team)

        assert teammate_names_of_lawyer(me) == {"李律师"}

    def test_other_lawyer_team_members_are_not_included(self) -> None:
        firm = LawFirm.objects.create(name="firm-ts-3")
        team_a = Team.objects.create(name="team-ts-3-a", team_type=TeamType.LAWYER, law_firm=firm)
        team_b = Team.objects.create(name="team-ts-3-b", team_type=TeamType.LAWYER, law_firm=firm)
        me = self._lawyer(firm, real_name="李律师")
        other = self._lawyer(firm, real_name="周律师")
        me.lawyer_teams.add(team_a)
        other.lawyer_teams.add(team_b)

        assert teammate_names_of_lawyer(me) == {"李律师"}

    def test_blank_real_names_are_skipped(self) -> None:
        firm = LawFirm.objects.create(name="firm-ts-4")
        team = Team.objects.create(name="team-ts-4", team_type=TeamType.LAWYER, law_firm=firm)
        me = self._lawyer(firm, real_name="李律师")
        blank = self._lawyer(firm, real_name="")
        spaces = self._lawyer(firm, real_name="   ")
        me.lawyer_teams.add(team)
        blank.lawyer_teams.add(team)
        spaces.lawyer_teams.add(team)

        assert teammate_names_of_lawyer(me) == {"李律师"}

    def test_lawyer_without_any_team_returns_empty_set(self) -> None:
        firm = LawFirm.objects.create(name="firm-ts-5")
        loner = self._lawyer(firm, real_name="李律师")
        self._lawyer(firm, real_name="王律师")

        assert teammate_names_of_lawyer(loner) == set()
