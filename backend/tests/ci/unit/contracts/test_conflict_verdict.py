"""合同利冲判定引擎测试（纯逻辑：离线、不建库、不联网）。

覆盖五档表（block / approve / review / none / unknown）、状态开关、身份识别、
同案去重取严、以及输出契约字段。
"""

from __future__ import annotations

import pytest

from apps.contracts.services.contract.conflict.verdict import (
    ConflictHit,
    ConflictProjectRow,
    ConflictVerdict,
    HitRole,
    classify_role,
    decide,
    degraded_result,
    is_natural_person_name,
    is_status_open,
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
) -> ConflictHit:
    return ConflictHit(
        role=role,
        project_name=f"{project_no}买卖合同纠纷",
        project_no=project_no,
        customer_name=customer_name,
        status=status,
        status_open=status_open,
        manager_name="王律师",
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
    """customer_name == 查询名 → 本所客户；否则 → 案中他方。"""

    def test_same_name_is_our_client(self) -> None:
        assert classify_role("北京某某有限公司", query_name="北京某某有限公司") is HitRole.OUR_CLIENT

    def test_other_name_is_adverse_party(self) -> None:
        assert classify_role("某乙公司", query_name="某甲公司") is HitRole.ADVERSE_PARTY

    def test_ignores_surrounding_blank(self) -> None:
        assert classify_role(" 张三 ", query_name="张三") is HitRole.OUR_CLIENT

    def test_empty_customer_name_is_adverse_party(self) -> None:
        assert classify_role("", query_name="张三") is HitRole.ADVERSE_PARTY


class TestIsNaturalPersonName:
    """自然人粗筛：2–4 个汉字且不含单位常用词。"""

    @pytest.mark.parametrize(("name", "expected"), [("张三", True), ("欧阳修文", True), ("张", False)])
    def test_length_bounds(self, name: str, expected: bool) -> None:
        assert is_natural_person_name(name) is expected

    @pytest.mark.parametrize("name", ["北京某某科技有限公司", "某某工作室", "某某律师事务所", "Acme Ltd", ""])
    def test_organization_like_names_are_not_persons(self, name: str) -> None:
        assert is_natural_person_name(name) is False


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

        hit = to_hit(row, query_name="张三")

        assert hit.role is HitRole.OUR_CLIENT
        assert hit.status_open is True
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
        }


class TestDecide:
    """五档表：block > approve > review，none = 0 命中，unknown 只能由降级产生。"""

    @pytest.mark.parametrize(
        ("side", "role", "status_open", "expected"),
        [
            (_PRINCIPAL, HitRole.ADVERSE_PARTY, True, ConflictVerdict.BLOCK),
            (_PRINCIPAL, HitRole.ADVERSE_PARTY, False, ConflictVerdict.APPROVE),
            (_PRINCIPAL, HitRole.OUR_CLIENT, True, ConflictVerdict.REVIEW),
            (_PRINCIPAL, HitRole.OUR_CLIENT, False, ConflictVerdict.REVIEW),
            (_OPPOSING, HitRole.OUR_CLIENT, True, ConflictVerdict.BLOCK),
            (_OPPOSING, HitRole.OUR_CLIENT, False, ConflictVerdict.APPROVE),
            (_OPPOSING, HitRole.ADVERSE_PARTY, True, ConflictVerdict.REVIEW),
            (_OPPOSING, HitRole.ADVERSE_PARTY, False, ConflictVerdict.REVIEW),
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
