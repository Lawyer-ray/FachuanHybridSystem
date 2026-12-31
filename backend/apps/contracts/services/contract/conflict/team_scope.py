"""利冲「律师团队」范围：发起人所属律师团队（lawyer_teams）全体成员的显示姓名。

只读 lawyer_teams（律师团队）；biz_teams（业务团队/业务组）绝不参与利冲豁免口径。
"""

from __future__ import annotations

from typing import Any


def teammate_names_of_lawyer(lawyer: Any) -> set[str]:
    """返回该律师所在**律师团队**（``lawyer_teams``）全部成员的 ``real_name`` 集合。

    业务团队（``biz_teams``）绝不参与：同业务组不同律师团队仍属撞单要核。

    轻量对象（如单测 FakeUser）没有 ``lawyer_teams`` 属性时直接返回空集，不碰数据库；
    返回空集 = 今天的行为（fail-closed，同侧在办仍报 review）。
    """
    teams = getattr(lawyer, "lawyer_teams", None)
    if teams is None:
        return set()
    team_ids = list(teams.values_list("id", flat=True))
    if not team_ids:
        return set()
    from apps.organization.models import Lawyer

    return {
        name
        for name in Lawyer.objects.filter(lawyer_teams__id__in=team_ids).values_list("real_name", flat=True).distinct()
        if name and name.strip()
    }
