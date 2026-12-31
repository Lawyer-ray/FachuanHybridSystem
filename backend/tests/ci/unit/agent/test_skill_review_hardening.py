"""提审安全边界回归：提审不换线上 / 跨所团队隔离 / 软告警进回执。

这组用例盯住四条都以「静默」形态出现过的失效：

1. **提审即上线（P0）**：个人技能提升到团队/所内时，行会换成共享层的新身份。只改
   ``scope`` 而不把 ``status`` 打回 ``draft``、不清 ``published_revision`` 的话，
   ``resolve`` 会把它当成已审批的共享线上版——作者点「提交申请」，全团队/全所的 AI
   当场换指令。这里用「提交前团队看不到 → 提交后团队仍看不到 → 通过后才看到」三段
   钉住它，并证明通过后的正文与提审前作者自用的正文一致。
2. **提审不改共享线上**：共享技能原地提审（驳回后再提审）时，``status`` 与
   ``published_revision`` 纹丝不动，``/resolve`` 继续交付已批准那一版。
3. **跨所团队不外泄**：``lawyer_teams`` 只有表单级 ``limit_choices_to``，数据库没有
   「律师与团队同所」约束。脏数据不能让外所团队技能被读到、被计入配额，或被选成
   提审落位（口径对齐 ``resolve._shared_scope_filter`` 的 firm + team_type）。
4. **软告警不再静默**：``soft`` 命中除了日志，还要随提审回执
   （``acknowledged_soft``）返回给前端与 MCP ``submit_skill_for_review`` 调用方。
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from apps.agent.models import AgentSkill, AgentSkillRevision
from apps.agent.services.skills import resolve, scopes, user_skills
from apps.organization.models import LawFirm, Lawyer, Team

TEST_PASSWORD = "x-test-12345678"  # pragma: allowlist secret
BASE = "/api/v1/agent/skills"


def _make_firm(name: str) -> LawFirm:
    return LawFirm.objects.create(name=name)


def _make_user(username: str, firm: LawFirm, *, is_admin: bool = False) -> tuple[Lawyer, Any]:
    from django.test import Client

    user = Lawyer.objects.create_user(username=username, password=TEST_PASSWORD, law_firm=firm, is_admin=is_admin)
    client = Client()
    client.force_login(user)
    return user, client


def _make_team(firm: LawFirm, name: str, *, team_type: str = "lawyer") -> Team:
    return Team.objects.create(law_firm=firm, name=name, team_type=team_type)


def _send(client: Any, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"content_type": "application/json"}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
    return getattr(client, method)(url, **kwargs)


def _content(client: Any, key: str) -> Any:
    return client.get(f"{BASE}/resolve/{key}/content")


def _create_personal(client: Any, *, name: str = "mine-rule", body: str = "# 个人自用版") -> dict:
    response = _send(
        client,
        "post",
        BASE,
        {"name": name, "title": "我的规范", "description": "个人使用", "body": body},
    )
    assert response.status_code == 201, response.content.decode("utf-8", "ignore")
    return response.json()


def _create_firm_skill(client: Any, *, name: str = "firm-rule", body: str = "# 第一版") -> dict:
    response = _send(
        client,
        "post",
        BASE,
        {"name": name, "title": "所内规范", "description": "全所统一使用", "body": body, "scope": "law_firm"},
    )
    assert response.status_code == 201, response.content.decode("utf-8", "ignore")
    return response.json()


def _team_skill(team: Team, *, name: str, body: str) -> AgentSkill:
    """已发布（有线上快照）的团队技能——用来验证它会不会跨所被读到/被计数。"""
    skill = AgentSkill.objects.create(
        scope=AgentSkill.Scope.TEAM,
        team=team,
        name=name,
        title=f"{name}-标题",
        description="团队规范",
        body=body,
        status=AgentSkill.Status.ACTIVE,
        version=1,
    )
    revision = AgentSkillRevision.objects.create(
        skill=skill,
        version=1,
        title=skill.title,
        description=skill.description,
        body=skill.body,
        status=skill.status,
    )
    skill.published_revision = revision
    skill.save(update_fields=["published_revision"])
    return skill


def _row(key: str) -> AgentSkill:
    return AgentSkill.objects.get(pk=key.removeprefix("skill:"))


@pytest.mark.django_db
class TestPromotionDoesNotPublish:
    def test_promote_to_team_stays_draft_until_approved(self) -> None:
        """P0：个人技能提审到团队后线上为空；通过后才第一次出现，且正文不变。"""
        firm = _make_firm("提审所")
        team = _make_team(firm, "诉讼一组")
        author, author_client = _make_user("promote-author", firm, is_admin=True)
        author.lawyer_teams.add(team)
        member, member_client = _make_user("promote-member", firm)
        member.lawyer_teams.add(team)

        created = _create_personal(author_client, body="# 个人自用版")
        key = created["key"]
        # 提交前：作者按个人版取到；团队成员（还没有团队版）看不到
        assert "# 个人自用版" in _content(author_client, key).json()["content"]
        assert _content(member_client, key).status_code == 404

        response = _send(
            author_client,
            "post",
            f"{BASE}/{key}/submit",
            {"target_scope": "team", "note": "推广到团队"},
        )
        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        submitted = response.json()
        assert submitted["scope"] == "team"
        assert submitted["status"] == "draft"
        assert submitted["review_status"] == "pending"
        assert submitted["acknowledged_soft"] == []

        stored = _row(key)
        assert stored.scope == AgentSkill.Scope.TEAM
        assert stored.team_id == team.pk
        assert stored.status == AgentSkill.Status.DRAFT
        assert stored.published_revision_id is None

        # 提审后：团队的线上仍为空（提交前也没有）；作者的旧个人版也不再冒充线上。
        assert _content(member_client, key).status_code == 404
        assert _content(author_client, key).status_code == 404
        assert key not in {item["key"] for item in _send(member_client, "get", BASE).json()["skills"]}

        approved = _send(
            author_client,
            "post",
            f"{BASE}/{key}/review",
            {"decision": "approve", "acknowledged_firm_wide": True},
        ).json()
        assert approved["status"] == "active"
        assert approved["published_version"] == 1
        # 通过后团队才第一次看到这条指令，正文与提审前作者自用的那份一模一样
        assert "# 个人自用版" in _content(member_client, key).json()["content"]

    def test_promote_to_firm_has_no_live_version_until_approved(self) -> None:
        """所内分支同一口径：提审后 ``published_revision`` 必须为空，共享层看不到。"""
        firm = _make_firm("所内提审所")
        _, client = _make_user("promote-firm-admin", firm, is_admin=True)
        created = _create_personal(client, body="# 所内候选版")
        assert "# 所内候选版" in _content(client, created["key"]).json()["content"]

        response = _send(
            client,
            "post",
            f"{BASE}/{created['key']}/submit",
            {"target_scope": "law_firm", "acknowledged_firm_wide": True},
        )
        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        submitted = response.json()
        assert submitted["scope"] == "law_firm"
        assert submitted["status"] == "draft"
        assert _row(created["key"]).published_revision_id is None
        assert _content(client, created["key"]).status_code == 404

    def test_archived_personal_skill_cannot_be_promoted(self) -> None:
        """已下线的个人技能不能被提审顺手复活（提升会把 status 改回 draft）。"""
        firm = _make_firm("下线所")
        team = _make_team(firm, "下线组")
        author, client = _make_user("archived-author", firm)
        author.lawyer_teams.add(team)
        created = _create_personal(client)
        _send(client, "post", f"{BASE}/{created['key']}/archive", {})

        response = _send(client, "post", f"{BASE}/{created['key']}/submit", {"target_scope": "team"})
        assert response.status_code == 409
        stored = _row(created["key"])
        assert stored.scope == AgentSkill.Scope.LAWYER
        assert stored.status == AgentSkill.Status.ARCHIVED

    def test_shared_resubmit_after_reject_keeps_live_revision(self) -> None:
        """共享技能原地提审不动线上：驳回后再提审，``/resolve`` 仍是已批准那一版。"""
        firm = _make_firm("驳回所")
        _, client = _make_user("resubmit-admin", firm, is_admin=True)
        key = _create_firm_skill(client)["key"]
        _send(client, "post", f"{BASE}/{key}/submit", {})
        _send(client, "post", f"{BASE}/{key}/review", {"decision": "approve", "acknowledged_firm_wide": True})
        assert "# 第一版" in _content(client, key).json()["content"]

        _send(
            client,
            "put",
            f"{BASE}/{key}",
            {"title": "所内规范", "description": "全所统一使用", "body": "# 第二版", "version": 1},
        )
        _send(client, "post", f"{BASE}/{key}/review", {"decision": "reject", "note": "措辞不合规"})
        assert "# 第一版" in _content(client, key).json()["content"]

        response = _send(client, "post", f"{BASE}/{key}/submit", {"note": "已改"})
        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        resubmitted = response.json()
        assert resubmitted["status"] == "active"
        assert resubmitted["published_version"] == 1
        assert resubmitted["acknowledged_soft"] == []
        # 提审只换修订流状态，线上仍是已批准的第一版
        assert "# 第一版" in _content(client, key).json()["content"]
        stored = _row(key)
        assert stored.status == AgentSkill.Status.ACTIVE
        assert stored.published_revision is not None
        assert stored.published_revision.version == 1


@pytest.mark.django_db
class TestSubmitReceiptSoftFindings:
    def test_soft_findings_are_returned_in_submit_receipt(self) -> None:
        """软告警随提审回执返回（不再只写日志），字段与 ``/skills/validate`` 同形。"""
        firm = _make_firm("软告警所")
        team = _make_team(firm, "诉讼二组")
        author, client = _make_user("soft-author", firm)
        author.lawyer_teams.add(team)
        key = _create_personal(client, body="给华信有限公司发函时，先走送达确认。")["key"]  # pragma: allowlist secret

        response = _send(client, "post", f"{BASE}/{key}/submit", {"target_scope": "team"})
        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        acknowledged = response.json()["acknowledged_soft"]
        assert [item["code"] for item in acknowledged] == ["entity_name"]
        assert acknowledged[0]["level"] == "soft"
        assert acknowledged[0]["field"] == "body"
        # 回执只带脱敏后的片段：闸门自己不能变成新的泄漏点
        assert acknowledged[0]["excerpt"] == "华*有限公司"  # pragma: allowlist secret


@pytest.mark.django_db
class TestCrossFirmTeamScope:
    def test_foreign_team_skill_is_not_counted_or_delivered(self) -> None:
        """外所团队技能：不读、不计数；本所团队技能照常计数（证明不是恒零）。"""
        own_firm = _make_firm("本所")
        foreign_firm = _make_firm("外所")
        own_team = _make_team(own_firm, "本所诉讼组")
        foreign_team = _make_team(foreign_firm, "外所诉讼组")
        user, client = _make_user("cross-firm-user", own_firm)
        # 历史脏数据：律师被加进了外所团队（M2M 没有「同所」约束）
        user.lawyer_teams.add(own_team, foreign_team)

        own_skill = _team_skill(own_team, name="own-rule", body="# 本所规范")
        foreign_skill = _team_skill(foreign_team, name="foreign-rule", body="# 外所规范")

        assert scopes.lawyer_teams(user) == [own_team]
        assert user_skills.quota_for_user(user.pk)["by_scope"]["team"] == 1
        deliverable = {entry["name"] for entry in resolve.resolve_for_user(user.pk)}
        assert "own-rule" in deliverable
        assert "foreign-rule" not in deliverable
        assert _content(client, f"skill:{own_skill.pk}").status_code == 200
        assert _content(client, f"skill:{foreign_skill.pk}").status_code == 404

    def test_foreign_and_biz_teams_are_not_promotion_targets(self) -> None:
        """落位目标必须「本所 + 律师团队」：外所团队与业务团队都不可选。"""
        own_firm = _make_firm("落位所")
        foreign_firm = _make_firm("落位外所")
        own_team = _make_team(own_firm, "落位诉讼组")
        foreign_team = _make_team(foreign_firm, "落位外所组")
        biz_team = _make_team(own_firm, "落位业务组", team_type="biz")
        user, client = _make_user("promote-target-user", own_firm)
        user.lawyer_teams.add(own_team, foreign_team, biz_team)

        assert scopes.target_team(user) == own_team
        assert scopes.target_team(user, foreign_team.pk) is None
        assert scopes.target_team(user, biz_team.pk) is None

        created = _create_personal(client)
        response = _send(
            client,
            "post",
            f"{BASE}/{created['key']}/submit",
            {"target_scope": "team", "team_id": foreign_team.pk},
        )
        assert response.status_code == 403
        # 被拒的提审不能留下任何副作用：仍是个人技能、线上仍是自己那一版
        stored = _row(created["key"])
        assert stored.scope == AgentSkill.Scope.LAWYER
        assert stored.status == AgentSkill.Status.ACTIVE
        assert stored.published_revision_id is not None


@pytest.mark.django_db
class TestSubmitOwnership:
    """011-be-agent-1：凭他人个人技能 UUID 提审不能接管或读正文（一律 404）。"""

    def test_cannot_promote_other_lawyers_personal_skill_by_uuid(self) -> None:
        firm = _make_firm("归属所")
        team = _make_team(firm, "归属组")
        owner, owner_client = _make_user("skill-owner-u", firm)
        attacker, attacker_client = _make_user("skill-attacker-u", firm)
        attacker.lawyer_teams.add(team)
        # 攻击者是管理员时连所内层也能选，必须同样被归属挡住
        admin, admin_client = _make_user("skill-admin-u", firm, is_admin=True)

        created = _create_personal(owner_client, body="# 受害人的个人指令")
        key = created["key"]

        for client, scope in (
            (attacker_client, "team"),
            (admin_client, "law_firm"),
            (admin_client, "team"),
        ):
            response = _send(
                client,
                "post",
                f"{BASE}/{key}/submit",
                {"target_scope": scope, "acknowledged_firm_wide": True, "team_id": team.pk},
            )
            assert response.status_code == 404, response.content.decode("utf-8", "ignore")
            assert "受害人的个人指令" not in response.content.decode("utf-8", "ignore")

        stored = _row(key)
        assert stored.scope == AgentSkill.Scope.LAWYER
        assert stored.lawyer_id == owner.pk
        assert stored.status == AgentSkill.Status.ACTIVE
        assert stored.published_revision_id is not None
        assert stored.review_status == AgentSkill.ReviewStatus.NONE
        assert stored.body == "# 受害人的个人指令"

    def test_promote_scope_helper_rejects_non_owner_directly(self) -> None:
        """服务层兜底：直接调 ``_promote_scope`` 也不能接管他人的个人技能。"""
        from apps.agent.services.skills import review as skill_review
        from apps.agent.services.skills.errors import SkillNotFound

        firm = _make_firm("归属兜底所")
        team = _make_team(firm, "归属兜底组")
        owner, owner_client = _make_user("skill-owner-d", firm)
        attacker, _ = _make_user("skill-attacker-d", firm)
        attacker.lawyer_teams.add(team)
        created = _create_personal(owner_client)
        skill = _row(created["key"])

        with pytest.raises(SkillNotFound):
            skill_review._promote_scope(
                attacker,
                skill,
                AgentSkill.Scope.TEAM,
                acknowledged_firm_wide=False,
                team_id=team.pk,
            )
        skill.refresh_from_db()
        assert skill.scope == AgentSkill.Scope.LAWYER
        assert skill.lawyer_id == owner.pk
