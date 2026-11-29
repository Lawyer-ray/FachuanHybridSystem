"""团队作用域的资格判定：本所 + 律师团队（技能写面与配额共用的唯一口径）。

## 为什么需要它

``resolve._shared_scope_filter`` 在**读**面上把 TEAM 收窄成「律师所属团队的 id 集合」，
再由 ``permissions.same_firm`` 逐条校验「团队属于本所 + ``team_type=lawyer``」。写面
（提审落位）与配额计数没有同一步逐条过滤：落位靠 ``can_create_team`` 事后拒绝
（表现是「选得到、提交才 403」），配额则完全不校验。两处过去都只查 ``lawyer_teams``
成员关系，而 ``limit_choices_to`` 只是表单约束，数据库里没有「律师与团队同所」
这条不变量——一条历史脏数据（并所、误加成员）就能让技能落到外所团队，或让配额
把外所条目算进本所律师的占用。

本模块把同一条口径（``law_firm_id`` 相等且非空 + ``team_type == "lawyer"``）收成一个
函数，``review._promote_scope`` 与 ``user_skills.quota_for_user`` 都调它：前者不会
选中外所团队（即使成员关系脏），后者不会把外所条目算进本所律师的占用。

## 无律所律师一律返回空

``law_firm_id is None`` 不能与任何团队相等（``None == None`` 会把无律所律师和无律所
团队误判成同所），所以这里 fail-closed：没有律所就没有可发布、可计数的团队。
"""

from __future__ import annotations

from typing import Any


def lawyer_teams(lawyer: Any) -> list[Any]:
    """可承载技能的团队：律师本人所属 + 与本所同所 + ``team_type=lawyer``。

    顺序沿用 ``lawyer.lawyer_teams`` 的返回顺序：``target_team`` 取第一个即「单团队
    律所」的缺省落位。业务团队（``biz``）是案件分工单元，不承载技能指令。
    """
    firm_id = getattr(lawyer, "law_firm_id", None)
    if firm_id is None:
        return []
    try:
        teams = lawyer.lawyer_teams.all()
    except (AttributeError, ValueError):  # 未保存的实例 / 无 M2M
        return []
    return [
        team
        for team in teams
        if getattr(team, "team_type", "") == "lawyer" and getattr(team, "law_firm_id", None) == firm_id
    ]


def target_team(lawyer: Any, team_id: int | None = None) -> Any | None:
    """提审/新建时的目标团队：给了 ``team_id`` 就必须命中，否则取第一个。"""
    teams = lawyer_teams(lawyer)
    if team_id is not None:
        return next((team for team in teams if team.pk == team_id), None)
    return teams[0] if teams else None
