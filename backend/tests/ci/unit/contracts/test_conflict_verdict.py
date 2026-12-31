"""合同利冲判定引擎测试（纯逻辑：离线、不建库、不联网）。

覆盖五档表（block / approve / review / none / unknown）、状态开关、身份识别、
同案去重取严、以及输出契约字段。
"""

from __future__ import annotations

import pytest

from apps.contracts.services.contract.conflict.verdict import (
    CaseParty,
    ConflictHit,
    ConflictProjectRow,
    ConflictVerdict,
    HitRole,
    classify_role,
    decide,
    degraded_result,
    is_natural_person_name,
    is_status_open,
    manager_is_teammate,
    manager_is_viewer,
    matched_party_type,
    merge_hits,
    to_hit,
)

_PRINCIPAL = "PRINCIPAL"
_OPPOSING = "OPPOSING"


def _hit(
    *,
    role: HitRole,
    status_open: bool,
    project_no: str = "P-1",
    status: str = "在办中",
    customer_name: str = "北京某某有限公司",
    manager_name: str = "王律师",
    manager_is_me: bool = False,
    manager_is_teammate: bool = False,
) -> ConflictHit:
    return ConflictHit(
        role=role,
        project_name=f"{project_no}买卖合同纠纷",
        project_no=project_no,
        customer_name=customer_name,
        status=status,
        status_open=status_open,
        manager_name=manager_name,
        manager_is_me=manager_is_me,
        manager_is_teammate=manager_is_teammate,
        relation="原告",
        apptype="诉讼",
        card_no="",
    )


class TestIsStatusOpen:
    """未结 = 在办中 / 待提交 / 利冲*；其余（含空）一律已结。"""

    @pytest.mark.parametrize("status", ["在办中", "待提交", "利冲审批中", "利冲"])
    def test_open_statuses(self, status: str) -> None:
        assert is_status_open(status) is True

    @pytest.mark.parametrize(
        "status",
        [
            "已结案",
            "已归档",
            "已撤销",
            "已过有效期",
            "未成功签约终止",
            "信息有误待修改",
            "有冲突待重新操作",
            "",
            "   ",
        ],
    )
    def test_closed_statuses(self, status: str) -> None:
        assert is_status_open(status) is False

    def test_ignores_surrounding_blank(self) -> None:
        assert is_status_open(" 在办中 ") is True


class TestClassifyRole:
    """身份判定：先看 OA 对该主体的标注（``sct_typename``），没有才退回客户字段相等。"""

    def test_same_name_is_our_client(self) -> None:
        assert classify_role("北京某某有限公司", query_name="北京某某有限公司") is HitRole.OUR_CLIENT

    def test_other_name_is_adverse_party(self) -> None:
        assert classify_role("某乙公司", query_name="某甲公司") is HitRole.ADVERSE_PARTY

    def test_ignores_surrounding_blank(self) -> None:
        assert classify_role(" 张三 ", query_name="张三") is HitRole.OUR_CLIENT

    def test_empty_customer_name_is_adverse_party(self) -> None:
        assert classify_role("", query_name="张三") is HitRole.ADVERSE_PARTY

    # ── OA 标注（sct_typename）优先：一案多当事人时客户字段只写其中一部分 ──

    def test_oa_client_mark_wins_over_customer_field(self) -> None:
        """实测形状：客户字段是自然人甲、检索名是同一案的公司乙，OA 标注乙为「客户名称」。

        旧口径只看客户字段 → 判成案中他方 → 在办案子被判 block，把「我们自己代理的案子」
        报成对立冲突。
        """
        parties = (
            CaseParty(name="康某某", party_type="客户名称"),
            CaseParty(name="某某制品有限公司", party_type="客户名称"),
        )
        assert classify_role("康某某", query_name="某某制品有限公司", parties=parties) is HitRole.OUR_CLIENT

    def test_oa_adverse_mark_wins_over_customer_field(self) -> None:
        parties = (CaseParty(name="某乙公司", party_type="对方当事人"),)
        assert classify_role("某乙公司", query_name="某乙公司", parties=parties) is HitRole.ADVERSE_PARTY

    def test_oa_principal_mark_is_our_client(self) -> None:
        """实测形状：OA 把本方当事人标成「委托方」，即使客户字段写的是同案另一主体。

        漏掉这个标注会把本所的委托人判成案中他方：已结案时整枚徽标变成「需审批」，
        律师看到的就是「我自己的当事人为什么要审批」。
        """
        parties = (
            CaseParty(name="某甲公司", party_type="客户名称"),
            CaseParty(name="某乙公司", party_type="委托方"),
        )
        assert classify_role("某甲公司", query_name="某乙公司", parties=parties) is HitRole.OUR_CLIENT

    def test_related_party_mark_is_not_our_client(self) -> None:
        """「委托方关联方」不是我方当事人：不能因前缀含「委托方」被认成本所客户。"""
        parties = (CaseParty(name="某乙公司", party_type="委托方关联方"),)
        assert (
            classify_role("某甲公司", query_name="某乙公司", parties=parties) is HitRole.ADVERSE_PARTY
        )

    def test_non_side_marker_falls_back_to_customer_field(self) -> None:
        """``sct_typename`` 也可能是主体类别（``个人``），它不是立场，必须退回旧口径。"""
        parties = (CaseParty(name="张三", party_type="个人"),)
        assert classify_role("张三", query_name="张三", parties=parties) is HitRole.OUR_CLIENT
        assert classify_role("李四", query_name="张三", parties=parties) is HitRole.ADVERSE_PARTY

    def test_conflicting_marks_take_the_severe_side(self) -> None:
        """同一名字在一行里标注矛盾 → 取更严的一侧（宁可多判一次冲突）。"""
        parties = (
            CaseParty(name="某乙公司", party_type="客户名称"),
            CaseParty(name="某乙公司", party_type="对方当事人"),
        )
        assert classify_role("某乙公司", query_name="某乙公司", parties=parties) is HitRole.ADVERSE_PARTY

    def test_customer_field_with_several_clients(self) -> None:
        """客户字段并列多个主体时按分隔符拆开比对，不再整串比较。"""
        assert classify_role("甲商贸、乙实业", query_name="乙实业") is HitRole.OUR_CLIENT
        assert classify_role("甲商贸；乙实业", query_name="乙实业") is HitRole.OUR_CLIENT
        assert classify_role("甲商贸、乙实业", query_name="丙物流") is HitRole.ADVERSE_PARTY

    def test_normalizes_bracket_width_and_blank(self) -> None:
        assert classify_role("北京某某公司(甲方)", query_name="北京某某公司（甲方）") is HitRole.OUR_CLIENT
        assert classify_role("北京 某某公司", query_name="北京某某公司") is HitRole.OUR_CLIENT

    def test_matched_party_type_reports_oa_mark(self) -> None:
        parties = (
            CaseParty(name="康某某", party_type="客户名称"),
            CaseParty(name="某乙公司", party_type="对方当事人"),
        )
        assert matched_party_type("某乙公司", parties) == "对方当事人"
        assert matched_party_type("康某某（乙方）", parties) == ""


class TestIsNaturalPersonName:
    """自然人粗筛：2–4 个汉字且不含单位常用词。"""

    @pytest.mark.parametrize(("name", "expected"), [("张三", True), ("欧阳修文", True), ("张", False)])
    def test_length_bounds(self, name: str, expected: bool) -> None:
        assert is_natural_person_name(name) is expected

    @pytest.mark.parametrize("name", ["北京某某科技有限公司", "某某工作室", "某某律师事务所", "Acme Ltd", ""])
    def test_organization_like_names_are_not_persons(self, name: str) -> None:
        assert is_natural_person_name(name) is False


class TestManagerIsViewer:
    """负责人是不是本人：只做归一后的相等，未知一律 False。"""

    def test_same_name_matches(self) -> None:
        assert manager_is_viewer("房某某", "房某某") is True

    def test_ignores_blank_and_bracket_width(self) -> None:
        assert manager_is_viewer(" 房某某 ", "房某某") is True

    def test_other_person_does_not_match(self) -> None:
        assert manager_is_viewer("房某某", "黄某某") is False

    @pytest.mark.parametrize("viewer", [None, "", "   "])
    def test_unknown_viewer_never_matches(self, viewer: str | None) -> None:
        assert manager_is_viewer("房某某", viewer) is False

    def test_empty_manager_never_matches(self) -> None:
        assert manager_is_viewer("", "") is False


class TestManagerIsTeammate:
    """负责人是不是同律师团队成员：只做归一后的相等，未知 / 空名单一律 False。"""

    def test_same_name_matches(self) -> None:
        assert manager_is_teammate("王律师", ["王律师", "李律师"]) is True

    def test_ignores_blank_and_bracket_width(self) -> None:
        assert manager_is_teammate(" 王律师（合伙人） ", ["王律师(合伙人)"]) is True
        assert manager_is_teammate(" 王 律 师 ", ["王律师"]) is True

    def test_not_in_list_is_false(self) -> None:
        assert manager_is_teammate("王律师", ["李律师"]) is False

    @pytest.mark.parametrize("manager", ["", "   "])
    def test_empty_manager_never_matches(self, manager: str) -> None:
        assert manager_is_teammate(manager, ["王律师", ""]) is False

    @pytest.mark.parametrize("teammates", [[], [""], ["   "]], ids=["empty", "blank", "spaces"])
    def test_empty_or_blank_names_never_match(self, teammates: list[str]) -> None:
        assert manager_is_teammate("王律师", teammates) is False

    def test_none_elements_are_ignored(self) -> None:
        assert manager_is_teammate("王律师", [None, "李律师"]) is False  # type: ignore[list-item]


class TestToHit:
    def test_fills_role_and_status_open(self) -> None:
        row = ConflictProjectRow(
            project_no="JN2026-0001",
            project_name="某某买卖合同纠纷",
            customer_name="张三",
            status="在办中",
            manager_name="李律师",
            apptype="诉讼",
            relation="原告",
            card_no="",
        )

        hit = to_hit(row, query_name="张三", viewer_name="李律师")

        assert hit.role is HitRole.OUR_CLIENT
        assert hit.status_open is True
        assert hit.manager_is_me is True  # 这行案子的负责人就是查看的人
        assert hit.manager_is_teammate is False
        assert hit.to_dict() == {
            "role": "本所客户",
            "project_name": "某某买卖合同纠纷",
            "project_no": "JN2026-0001",
            "customer_name": "张三",
            "status": "在办中",
            "status_open": True,
            "manager_name": "李律师",
            "relation": "原告",
            "apptype": "诉讼",
            "card_no": "",
            "party_type": "",
            "manager_is_me": True,
            "manager_is_teammate": False,
        }

    def test_marks_teammate_manager(self) -> None:
        row = ConflictProjectRow(
            project_no="JN2026-0002",
            project_name="某某买卖合同纠纷",
            customer_name="张三",
            status="在办中",
            manager_name="王律师",
            apptype="诉讼",
            relation="原告",
            card_no="",
        )

        hit = to_hit(row, query_name="张三", viewer_name="别人", teammate_names=["李律师", "王律师"])

        assert hit.manager_is_me is False
        assert hit.manager_is_teammate is True


class TestDecide:
    """五档表：block > approve > review，none = 0 命中，unknown 只能由降级产生。"""

    @pytest.mark.parametrize(
        ("side", "role", "status_open", "expected"),
        [
            (_PRINCIPAL, HitRole.ADVERSE_PARTY, True, ConflictVerdict.BLOCK),
            (_PRINCIPAL, HitRole.ADVERSE_PARTY, False, ConflictVerdict.APPROVE),
            (_PRINCIPAL, HitRole.OUR_CLIENT, True, ConflictVerdict.REVIEW),
            (_PRINCIPAL, HitRole.OUR_CLIENT, False, ConflictVerdict.NONE),
            (_OPPOSING, HitRole.OUR_CLIENT, True, ConflictVerdict.BLOCK),
            (_OPPOSING, HitRole.OUR_CLIENT, False, ConflictVerdict.APPROVE),
            (_OPPOSING, HitRole.ADVERSE_PARTY, True, ConflictVerdict.REVIEW),
            (_OPPOSING, HitRole.ADVERSE_PARTY, False, ConflictVerdict.NONE),
        ],
    )
    def test_five_level_table(self, side: str, role: HitRole, status_open: bool, expected: ConflictVerdict) -> None:
        result = decide(
            side=side,
            names=["北京某某有限公司"],
            hits=[_hit(role=role, status_open=status_open)],
        )

        assert result.verdict is expected
        assert result.advice
        assert result.total == 1
        assert result.degraded_reason is None

    def test_no_hits_is_none(self) -> None:
        result = decide(side=_PRINCIPAL, names=["张三"], hits=[])

        assert result.verdict is ConflictVerdict.NONE
        assert result.total == 0
        assert result.degraded_reason is None
        assert "利冲审批" in result.advice

    @pytest.mark.parametrize(("side", "role"), [(_PRINCIPAL, HitRole.OUR_CLIENT), (_OPPOSING, HitRole.ADVERSE_PARTY)])
    def test_same_side_open_case_handled_by_me_is_not_a_conflict(self, side: str, role: HitRole) -> None:
        """同侧在办 + 负责人是自己 = 本来就是我的案子，不算冲突（第 4 条事实）。"""
        result = decide(
            side=side,
            names=["甲有限公司"],
            hits=[_hit(role=role, status_open=True, manager_name="本人", manager_is_me=True)],
        )

        assert result.verdict is ConflictVerdict.NONE
        assert result.total == 1
        # 文案必须说「是你自己的案子」，不能复用「未命中任何案件」那句
        assert "你自己经手" in result.advice

    @pytest.mark.parametrize(("side", "role"), [(_PRINCIPAL, HitRole.OUR_CLIENT), (_OPPOSING, HitRole.ADVERSE_PARTY)])
    def test_same_side_open_case_handled_by_others_is_review(self, side: str, role: HitRole) -> None:
        """同侧在办 + 负责人在别人手里 = 撞单，要人工确认（这一档不能被上面的规则放宽）。"""
        result = decide(
            side=side,
            names=["甲有限公司"],
            hits=[_hit(role=role, status_open=True, manager_name="别人", manager_is_me=False)],
        )

        assert result.verdict is ConflictVerdict.REVIEW

    def test_own_case_never_softens_a_real_conflict(self) -> None:
        """对立面与谁在办无关：自己经手的在办案照样 block。"""
        result = decide(
            side=_PRINCIPAL,
            names=["甲有限公司"],
            hits=[_hit(role=HitRole.ADVERSE_PARTY, status_open=True, manager_is_me=True)],
        )

        assert result.verdict is ConflictVerdict.BLOCK

    @pytest.mark.parametrize(("side", "role"), [(_PRINCIPAL, HitRole.OUR_CLIENT), (_OPPOSING, HitRole.ADVERSE_PARTY)])
    def test_same_side_open_case_handled_by_teammate_is_not_a_conflict(self, side: str, role: HitRole) -> None:
        """同侧在办 + 负责人是同律师团队成员 = 视同自己经手，不算冲突（不等于本人经手）。"""
        result = decide(
            side=side,
            names=["甲有限公司"],
            hits=[
                _hit(
                    role=role,
                    status_open=True,
                    manager_name="王律师",
                    manager_is_me=False,
                    manager_is_teammate=True,
                )
            ],
        )

        assert result.verdict is ConflictVerdict.NONE
        assert "律师团队" in result.advice
        assert "你自己经手" not in result.advice

    def test_block_wins_over_approve_and_review(self) -> None:
        hits = [
            _hit(role=HitRole.OUR_CLIENT, status_open=False, project_no="P-1"),
            _hit(role=HitRole.ADVERSE_PARTY, status_open=False, project_no="P-2"),
            _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-3"),
        ]

        assert decide(side=_PRINCIPAL, names=["甲有限公司"], hits=hits).verdict is ConflictVerdict.BLOCK

    def test_unknown_side_falls_back_to_stricter_principal(self) -> None:
        """身份未知时按我方委托人处理：宁可多判一次 block（block ⊃ review）。"""
        hits = [_hit(role=HitRole.ADVERSE_PARTY, status_open=True)]

        assert decide(side="BENEFICIARY", names=["甲有限公司"], hits=hits).verdict is ConflictVerdict.BLOCK

    @pytest.mark.parametrize(
        ("side", "role", "status_open", "expected"),
        [
            (_PRINCIPAL, HitRole.ADVERSE_PARTY, True, ConflictVerdict.BLOCK),
            (_PRINCIPAL, HitRole.ADVERSE_PARTY, False, ConflictVerdict.APPROVE),
            (_OPPOSING, HitRole.OUR_CLIENT, True, ConflictVerdict.BLOCK),
            (_OPPOSING, HitRole.OUR_CLIENT, False, ConflictVerdict.APPROVE),
        ],
    )
    def test_teammate_manager_never_softens_a_real_conflict(
        self, side: str, role: HitRole, status_open: bool, expected: ConflictVerdict
    ) -> None:
        """对立面不因同团队放宽：同团队经手的对立面在办照样 block，已结仍 approve。"""
        result = decide(
            side=side,
            names=["甲有限公司"],
            hits=[
                _hit(
                    role=role,
                    status_open=status_open,
                    manager_name="王律师",
                    manager_is_me=False,
                    manager_is_teammate=True,
                )
            ],
        )

        assert result.verdict is expected

    def test_own_case_takes_own_advice_even_when_also_teammate(self) -> None:
        """本人负责（即使名字也在团队名单里）→ 仍用「你自己经手」文案。"""
        result = decide(
            side=_PRINCIPAL,
            names=["甲有限公司"],
            hits=[
                _hit(
                    role=HitRole.OUR_CLIENT,
                    status_open=True,
                    manager_name="李律师",
                    manager_is_me=True,
                    manager_is_teammate=True,
                )
            ],
        )

        assert result.verdict is ConflictVerdict.NONE
        assert "你自己经手" in result.advice

    def test_natural_person_same_name_multiple_hits_is_at_least_review(self) -> None:
        hits = [
            _hit(role=HitRole.OUR_CLIENT, status_open=False, project_no="P-1"),
            _hit(role=HitRole.OUR_CLIENT, status_open=False, project_no="P-2"),
        ]

        assert decide(side=_PRINCIPAL, names=["张三"], hits=hits).verdict is ConflictVerdict.REVIEW

    def test_natural_person_same_name_does_not_lower_a_block(self) -> None:
        """同名多条只「加」review 触发面，不该把已成立的 block 拉下来。"""
        hits = [
            _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-1"),
            _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-2"),
        ]

        assert decide(side=_PRINCIPAL, names=["张三"], hits=hits).verdict is ConflictVerdict.BLOCK


class TestMergeHits:
    """同一案件被多个名称命中时，保留对该 side 更严重的一条。"""

    def test_same_project_keeps_more_severe_hit(self) -> None:
        our_client = _hit(role=HitRole.OUR_CLIENT, status_open=True, project_no="P-1")
        adverse = _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-1")

        merged = merge_hits(_PRINCIPAL, [our_client, adverse])

        assert len(merged) == 1
        assert merged[0].role is HitRole.ADVERSE_PARTY

    def test_severity_wins_regardless_of_input_order(self) -> None:
        our_client = _hit(role=HitRole.OUR_CLIENT, status_open=True, project_no="P-1")
        adverse = _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-1")

        merged = merge_hits(_PRINCIPAL, [adverse, our_client])

        assert len(merged) == 1
        assert merged[0].role is HitRole.ADVERSE_PARTY

    def test_opposing_side_prefers_our_client_hit(self) -> None:
        our_client = _hit(role=HitRole.OUR_CLIENT, status_open=True, project_no="P-1")
        adverse = _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-1")

        merged = merge_hits(_OPPOSING, [adverse, our_client])

        assert len(merged) == 1
        assert merged[0].role is HitRole.OUR_CLIENT

    def test_different_projects_are_all_kept_in_order(self) -> None:
        first = _hit(role=HitRole.ADVERSE_PARTY, status_open=True, project_no="P-1")
        second = _hit(role=HitRole.OUR_CLIENT, status_open=False, project_no="P-2")

        merged = merge_hits(_PRINCIPAL, [first, second])

        assert [hit.project_no for hit in merged] == ["P-1", "P-2"]


class TestResultContract:
    """输出结构 = {verdict, advice, hits[], total, degraded_reason}。"""

    def test_to_dict_matches_output_contract(self) -> None:
        hits = [_hit(role=HitRole.ADVERSE_PARTY, status_open=True)]

        payload = decide(side=_PRINCIPAL, names=["北京某某有限公司"], hits=hits).to_dict()

        assert set(payload) == {"verdict", "advice", "hits", "total", "degraded_reason"}
        assert payload["verdict"] == "block"
        assert payload["total"] == 1
        assert payload["degraded_reason"] is None
        assert set(payload["hits"][0]) == {
            "role",
            "project_name",
            "project_no",
            "customer_name",
            "status",
            "status_open",
            "manager_name",
            "relation",
            "apptype",
            "card_no",
            "party_type",
            "manager_is_me",
            "manager_is_teammate",
        }
        assert payload["hits"][0]["role"] == "案中他方"

    def test_degraded_result_is_unknown_and_carries_reason(self) -> None:
        payload = degraded_result("利冲接口调用失败：ConnectTimeout").to_dict()

        assert payload["verdict"] == "unknown"
        assert payload["total"] == 0
        assert payload["hits"] == []
        assert payload["degraded_reason"] == "利冲接口调用失败：ConnectTimeout"
        assert "没查成" in payload["advice"]
        assert "不代表没有冲突" in payload["advice"]
