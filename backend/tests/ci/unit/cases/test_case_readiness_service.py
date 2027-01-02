"""案件就绪度服务单元测试.

覆盖两个能力的关键判定分支：
  ① MaterialStatusService  按阶段 + 案由分流槽位（买卖 / 借款 / 租赁 / 劳动 / 通用 / 二审）
  ② CaseReadinessService   起诉条件 vs 答辩条件按 current_stage 分流、中英文混存兼容

说明：利益冲突审查属于项目（合同）层面，对应单测在 `tests/ci/unit/contracts/test_conflict_*.py`。
"""

from __future__ import annotations

import pytest

from apps.cases.models.material import CaseMaterial
from apps.cases.models.party import CaseParty
from apps.cases.services.case_readiness_service import CaseReadinessService, MaterialStatusService
from apps.testing.factories import CaseFactory, ClientFactory

pytestmark = pytest.mark.django_db


# ───────────────────────── 材料齐备度 ─────────────────────────


class TestMaterialStatus:
    def test_sale_contract_uses_sale_slots_not_loan_slots(self):
        """买卖合同纠纷命中买卖模板，不得错报「借据或放款凭证」「还款明细」。"""
        case = CaseFactory(cause_of_action="买卖合同纠纷", name="示例买卖合同纠纷案")
        result = MaterialStatusService().status_of(case.id)

        assert result["profile_key"] == "sale"
        assert result["profile_label"] == "买卖合同"
        by_key = {s["key"]: s for s in result["slots"]}
        assert set(by_key) == {"contract", "delivery", "settlement", "demand", "id", "guarantee"}
        assert "iou" not in by_key
        assert by_key["contract"]["label"] == "买卖合同或订单"
        assert by_key["delivery"]["label"] == "交付/验收凭证"
        assert by_key["guarantee"]["status"] == "na"
        assert result["ready"] is False
        assert result["missing_count"] == 5

    def test_sale_contract_matches_delivery_and_invoice(self):
        """买卖合同材料按送货单、发票等关键词归入对应槽位。"""
        case = CaseFactory(cause_of_action="买卖合同纠纷")
        CaseMaterial.objects.create(case=case, category="party", type_name="购销合同")
        CaseMaterial.objects.create(case=case, category="party", type_name="送货单及签收单")
        CaseMaterial.objects.create(case=case, category="party", type_name="增值税发票")

        result = MaterialStatusService().status_of(case.id)
        by_key = {s["key"]: s for s in result["slots"]}
        assert by_key["contract"]["status"] == "ok"
        assert by_key["delivery"]["status"] == "ok"
        assert by_key["settlement"]["status"] == "ok"
        assert by_key["demand"]["status"] == "miss"
        assert by_key["id"]["status"] == "miss"

    def test_loan_case_uses_loan_slots_and_guarantor_rule(self):
        """金融借款案命中借贷模板；无保证人时担保合同为 na，有保证人时为 miss。"""
        case = CaseFactory(cause_of_action="金融借款合同纠纷")
        result = MaterialStatusService().status_of(case.id)

        assert result["profile_key"] == "loan"
        by_key = {s["key"]: s for s in result["slots"]}
        assert by_key["contract"]["label"] == "借款/主合同"
        assert by_key["iou"]["status"] == "miss"
        assert by_key["guarantee"]["status"] == "na"
        assert result["missing_count"] == 5

        CaseParty.objects.create(case=case, client=_client("担保人甲"), legal_status="guarantor")
        result_with_guarantor = MaterialStatusService().status_of(case.id)
        by_key2 = {s["key"]: s for s in result_with_guarantor["slots"]}
        assert by_key2["guarantee"]["status"] == "miss"
        assert result_with_guarantor["missing_count"] == 6

    def test_material_matched_by_keyword_on_loan_case(self):
        """材料类型名/文件名含关键词即归入对应槽位。"""
        case = CaseFactory(cause_of_action="民间借贷纠纷")
        CaseMaterial.objects.create(case=case, category="party", type_name="借款合同")

        result = MaterialStatusService().status_of(case.id)
        by_key = {s["key"]: s for s in result["slots"]}
        assert by_key["contract"]["status"] == "ok"
        assert by_key["contract"]["file_names"], "命中槽位必须给出可读标识"

    def test_labor_and_general_fallback_profiles(self):
        """劳动争议命中劳动模板；未填案由或未识别案由落通用一审模板（不强套借贷）。"""
        labor_case = CaseFactory(cause_of_action="劳动争议", name="张某诉甲公司劳动争议")
        labor_res = MaterialStatusService().status_of(labor_case.id)
        assert labor_res["profile_key"] == "labor"
        assert {s["key"] for s in labor_res["slots"]} == {"employment", "wage", "dispute", "id"}

        generic_case = CaseFactory(cause_of_action="", name="普通民事纠纷案")
        generic_res = MaterialStatusService().status_of(generic_case.id)
        assert generic_res["profile_key"] == "general_civil"
        assert "iou" not in {s["key"] for s in generic_res["slots"]}

    def test_appeal_mode_uses_appeal_profile(self):
        """二审阶段统一使用二审答辩槽位，不受一审案由干扰。"""
        case = CaseFactory(current_stage="二审", cause_of_action="买卖合同纠纷")
        mode = MaterialStatusService().mode_of(case.id)
        assert mode == "appeal"
        res = MaterialStatusService().status_of(case.id, mode=mode)
        assert res["profile_key"] == "appeal"
        assert {s["key"] for s in res["slots"]} == {"judgment", "appeal_petition", "defense", "first_instance_file"}

    def test_missing_case_raises(self):
        with pytest.raises(ValueError, match="案件不存在"):
            MaterialStatusService().status_of(999999)


# ───────────────────────── 起诉 / 答辩条件分流 ─────────────────────────


class TestCaseReadiness:
    def test_first_trial_uses_filing_checks(self):
        """一审（含未填阶段）走起诉条件，不问答辩的事。"""
        case = CaseFactory(current_stage="first_trial", cause_of_action="买卖合同纠纷")
        result = CaseReadinessService().readiness_of(case.id)

        assert result["mode"] == "filing"
        by_key = {c["key"]: c for c in result["checks"]}
        assert "parties" in by_key and "jurisdiction" in by_key and "materials" in by_key
        assert "买卖合同规则" in by_key["materials"]["detail"]
        assert "previous" not in by_key and "judgment" not in by_key

    def test_second_trial_uses_appeal_checks(self):
        """二审走答辩条件：必须挂前序案件、要有判决书。"""
        first = CaseFactory(current_stage="first_trial")
        del first
        appeal = CaseFactory(current_stage="second_trial", previous_case=None)
        result = CaseReadinessService().readiness_of(appeal.id)

        assert result["mode"] == "appeal"
        by_key = {c["key"]: c for c in result["checks"]}
        assert by_key["previous"]["ok"] is False
        assert "前序" in by_key["previous"]["detail"]
        assert result["ready"] is False
        assert "jurisdiction" not in by_key

    def test_appeal_with_previous_case_passes_that_check(self):
        first = CaseFactory(current_stage="first_trial")
        appeal = CaseFactory(current_stage="second_trial", previous_case=first)
        result = CaseReadinessService().readiness_of(appeal.id)
        by_key = {c["key"]: c for c in result["checks"]}
        assert by_key["previous"]["ok"] is True

    def test_unknown_stage_returns_empty_not_fake_pass(self):
        """其他阶段（执行/仲裁）暂无校验——要明确返回空，不要假装 ready。"""
        case = CaseFactory(current_stage="enforcement")
        result = CaseReadinessService().readiness_of(case.id)
        assert result["mode"] == "other"
        assert result["checks"] == []
        assert result["total"] == 0

    def test_every_check_carries_field_and_detail(self):
        """每条校验都必须能回溯依据（field）并说清原因（detail）。"""
        case = CaseFactory(current_stage="first_trial")
        result = CaseReadinessService().readiness_of(case.id)
        for c in result["checks"]:
            assert c["field"], f"{c['key']} 缺 field"
            assert c["detail"], f"{c['key']} 缺 detail"


class TestStageAndStatusEncodingCompat:
    """`current_stage` / `legal_status` 的中英文混存兼容。"""

    def test_chinese_first_trial_uses_filing_checks(self):
        """存「一审」的一律走起诉条件，不能掉进 other。"""
        case = CaseFactory(current_stage="一审")
        result = CaseReadinessService().readiness_of(case.id)
        assert result["mode"] == "filing"
        assert result["total"] > 0

    def test_chinese_second_trial_uses_appeal_checks(self):
        """存「二审」的走答辩条件。"""
        first = CaseFactory(current_stage="一审")
        appeal = CaseFactory(current_stage="二审", previous_case=first)
        result = CaseReadinessService().readiness_of(appeal.id)
        assert result["mode"] == "appeal"
        assert any(c["key"] == "previous" for c in result["checks"])

    def test_chinese_legal_status_counts_as_plaintiff_and_defendant(self):
        """「原告/被告」的写法也要被认出来，否则误判主体不适格。"""
        case = CaseFactory(current_stage="first_trial")
        CaseParty.objects.create(case=case, client=_client("甲公司"), legal_status="原告")
        CaseParty.objects.create(case=case, client=_client("乙某"), legal_status="被告")

        result = CaseReadinessService().readiness_of(case.id)
        parties = next(c for c in result["checks"] if c["key"] == "parties")
        assert parties["ok"] is True, parties["detail"]

    def test_unknown_stage_is_explicit_not_silently_ready(self):
        """真正不认识的阶段：允许 mode=other，但必须没有 checks 且 total=0。"""
        case = CaseFactory(current_stage="执行")
        result = CaseReadinessService().readiness_of(case.id)
        assert result["mode"] == "other"
        assert result["checks"] == []
        assert result["total"] == 0


# ───────────────────────── helpers ─────────────────────────


def _client(name: str, id_number: str = ""):
    """建一个自然人客户。id_number 传空串表示「数据不全」那一档。"""
    return ClientFactory(name=name, id_number=id_number or None)
