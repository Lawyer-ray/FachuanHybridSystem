"""多当事人抽取归一化层单测（全部虚构数据）。

锁定：
- 原文中文地位 → LegalStatus 英文 code，含「上诉人（原审原告）」双身份拆解；
- 未知地位不猜，留空并给 warning；
- 行政案型收敛（orig_plaintiff/orig_defendant 会被清除）；
- 主体类型推断（公司/局→legal，人名→natural，判断不了→unknown）；
- 库内精确匹配：id_number 优先，其次 name，无命中 match_kind=none；
- 代理人 is_lawyer 推断；suggested_side 仅提示。
"""

from __future__ import annotations

import pytest

from apps.contracts.services.contract.intake.party_normalize import (
    infer_party_kind,
    match_client,
    normalize_case_type_hint,
    normalize_legal_status,
    normalize_party_extraction,
    normalize_trial_level_hint,
)
from apps.contracts.services.contract.intake.party_schema import (
    DocumentParty,
    DocumentPartyAgent,
    DocumentPartyExtraction,
)

pytestmark = pytest.mark.unit


class TestLegalStatusMapping:
    def test_plain_plaintiff(self) -> None:
        status, orig, warnings = normalize_legal_status(raw_status="原告")
        assert status == "plaintiff"
        assert orig == ""
        assert warnings == []

    def test_dual_identity_appellant_orig_plaintiff(self) -> None:
        status, orig, warnings = normalize_legal_status(raw_status="上诉人(原审原告)")
        assert status == "appellant"
        assert orig == "orig_plaintiff"
        assert warnings == []

    def test_dual_identity_with_fullwidth_parens(self) -> None:
        status, orig, _ = normalize_legal_status(raw_status="上诉人（原审被告）")
        assert status == "appellant"
        assert orig == "orig_defendant"

    def test_appellee_not_split_by_appellant(self) -> None:
        status, orig, _ = normalize_legal_status(raw_status="被上诉人")
        assert status == "appellee"
        assert orig == ""

    def test_unknown_status_left_blank_with_warning(self) -> None:
        status, orig, warnings = normalize_legal_status(raw_status="奇怪的称呼")
        assert status == ""
        assert orig == ""
        assert any("无法映射" in w for w in warnings)

    def test_contract_party_raw_status_has_no_mapping(self) -> None:
        status, orig, warnings = normalize_legal_status(raw_status="甲方")
        assert status == ""
        assert orig == ""
        assert any("无法映射" in w for w in warnings)

    def test_english_code_passthrough(self) -> None:
        status, orig, _ = normalize_legal_status(raw_status="", legal_status="defendant")
        assert status == "defendant"
        assert orig == ""

    def test_administrative_drops_orig_status(self) -> None:
        status, orig, warnings = normalize_legal_status(raw_status="上诉人(原审原告)", case_type_hint="administrative")
        assert status == "appellant"
        assert orig == ""
        assert any("行政案件" in w for w in warnings)

    def test_civil_keeps_orig_status(self) -> None:
        status, orig, _ = normalize_legal_status(raw_status="上诉人(原审原告)", case_type_hint="civil")
        assert status == "appellant"
        assert orig == "orig_plaintiff"


class TestCaseTypeAndTrialHints:
    def test_administrative_hint(self) -> None:
        assert normalize_case_type_hint("行政") == "administrative"

    def test_unknown_hint_blank(self) -> None:
        assert normalize_case_type_hint("某种未知类型") == ""

    def test_trial_level_aliases(self) -> None:
        assert normalize_trial_level_hint("二审") == "second_trial"
        assert normalize_trial_level_hint("first_trial") == "first_trial"
        assert normalize_trial_level_hint("随便") == ""


class TestPartyKindInference:
    def test_company_is_legal(self) -> None:
        assert infer_party_kind(DocumentParty(name="虚构市政工程有限公司")) == "legal"

    def test_government_bureau_is_legal(self) -> None:
        assert infer_party_kind(DocumentParty(name="虚构区住房和城乡建设局")) == "legal"

    def test_declared_natural_wins(self) -> None:
        assert infer_party_kind(DocumentParty(name="虚构市政工程有限公司", kind="natural")) == "natural"

    def test_person_name_is_natural(self) -> None:
        assert infer_party_kind(DocumentParty(name="张虚构")) == "natural"

    def test_credit_code_91_is_legal(self) -> None:
        party = DocumentParty(name="虚构主体", credit_code="91110000TEST00001X")
        assert infer_party_kind(party) == "legal"

    def test_unjudgeable_is_unknown(self) -> None:
        assert infer_party_kind(DocumentParty(name="Abc Unknown Entity")) == "unknown"


class TestClientMatch:
    def test_exact_id_wins_over_name(self) -> None:
        lookup = {"91110000TEST00001X": (7, "某某公司"), "重名": (8, "另一个人")}
        kind, cid, label = match_client(credit_code="91110000TEST00001X", name="重名", client_lookup=lookup)
        assert (kind, cid, label) == ("exact_id", 7, "某某公司")

    def test_exact_name(self) -> None:
        lookup = {"虚构甲方公司": (3, "虚构甲方公司")}
        assert match_client(credit_code="", name="虚构甲方公司", client_lookup=lookup) == (
            "exact_name",
            3,
            "虚构甲方公司",
        )

    def test_no_match(self) -> None:
        assert match_client(credit_code="X", name="不存在公司", client_lookup={}) == ("none", None, "")


class TestNormalizeExtraction:
    def test_three_parties_with_agents_and_matching(self) -> None:
        extraction = DocumentPartyExtraction(
            document_kind="judgment",
            court_name="虚构市中级人民法院",
            case_number="（2026）虚构行终1号",
            case_type_hint="administrative",
            trial_level_hint="二审",
            parties=[
                DocumentParty(
                    name="张虚构",
                    raw_status="上诉人(原审原告)",
                    legal_status="appellant",
                    orig_legal_status="orig_plaintiff",
                    kind="natural",
                    legal_representative="",
                    agents=[DocumentPartyAgent(name="李代理", role="委托诉讼代理人", firm="虚构律师事务所")],
                ),
                DocumentParty(
                    name="虚构区住房和城乡建设局",
                    raw_status="被上诉人(原审被告)",
                    legal_status="appellee",
                    orig_legal_status="orig_defendant",
                    kind="legal",
                    legal_representative="王负责",
                    address="虚构区某某路1号",
                ),
                DocumentParty(
                    name="虚构第三人公司",
                    raw_status="第三人",
                    legal_status="third",
                    kind="legal",
                    credit_code="91110000TEST00001X",
                ),
            ],
        )
        lookup = {"91110000TEST00001X": (11, "虚构第三人公司")}
        result = normalize_party_extraction(extraction, client_lookup=lookup)
        assert result["case_type_hint"] == "administrative"
        assert result["trial_level_hint"] == "second_trial"
        assert len(result["parties"]) == 3
        first, second, third = result["parties"]
        assert first["legal_status"] == "appellant"
        assert first["orig_legal_status"] == ""  # 行政案收敛
        assert first["agents"][0]["is_lawyer"] is True
        assert first["match_kind"] == "none"
        assert second["legal_status"] == "appellee"
        assert second["legal_representative"] == "王负责"
        assert second["suggested_side"] == "opposing"
        assert third["match_kind"] == "exact_id"
        assert third["client_id"] == 11
        assert third["client_label"] == "虚构第三人公司"

    def test_blank_party_dropped(self) -> None:
        extraction = DocumentPartyExtraction(parties=[DocumentParty(name=""), DocumentParty(name="张虚构")])
        result = normalize_party_extraction(extraction)
        assert [p["name"] for p in result["parties"]] == ["张虚构"]

    def test_no_parties_yields_warning(self) -> None:
        result = normalize_party_extraction(DocumentPartyExtraction(parties=[]))
        assert result["parties"] == []
        assert any("未识别到任何当事人" in w for w in result["warnings"])

    def test_agent_without_name_dropped(self) -> None:
        party = DocumentParty(
            name="虚构公司",
            agents=[
                DocumentPartyAgent(name="", role="委托代理人"),
                DocumentPartyAgent(name="赵代理", role="委托代理人"),
            ],
        )
        result = normalize_party_extraction(DocumentPartyExtraction(parties=[party]))
        assert [a["name"] for a in result["parties"][0]["agents"]] == ["赵代理"]

    def test_suggested_side_prefers_orig_status(self) -> None:
        party = DocumentParty(
            name="虚构公司",
            raw_status="上诉人(原审被告)",
            legal_status="appellant",
            orig_legal_status="orig_defendant",
        )
        result = normalize_party_extraction(DocumentPartyExtraction(parties=[party]))
        assert result["parties"][0]["suggested_side"] == "opposing"
