"""`infer_criminal_party_fields`：结构化 ContractParty.relation 优先，空才回退合同名正则。

虚构数据：委托人「某甲」/「某乙」，受益人「某丙」；不涉及真实姓名或案号。
"""

from __future__ import annotations

from types import SimpleNamespace

from apps.oa_filing.services.oa_scripts.jtn.adapter import infer_criminal_party_fields


class TestInferCriminalPartyFieldsStructuredRelation:
    def test_structured_relation_wins_over_contract_name_regex(self) -> None:
        principal = SimpleNamespace(name="某甲", client_type="natural")
        beneficiary = SimpleNamespace(name="某丙", client_type="natural")
        # 合同名仍写「妻子」，但委托人已改为女儿：必须采用结构化 relation。
        name, relation = infer_criminal_party_fields(
            "某甲就其妻子某丙涉嫌某罪一案侦查阶段委托合同",
            principals=[principal],
            beneficiaries=[beneficiary],
            which_side="10",
            principal_relations=["女儿"],
        )
        assert name == "某丙"
        assert relation == "女儿"

    def test_empty_relation_falls_back_to_contract_name_regex(self) -> None:
        principal = SimpleNamespace(name="某甲", client_type="natural")
        beneficiary = SimpleNamespace(name="某丙", client_type="natural")
        name, relation = infer_criminal_party_fields(
            "某甲就其妻子某丙涉嫌某罪一案侦查阶段委托合同",
            principals=[principal],
            beneficiaries=[beneficiary],
            which_side="10",
            principal_relations=[""],
        )
        assert name == "某丙"
        assert relation == "妻子"

    def test_missing_principal_relations_falls_back_to_regex(self) -> None:
        principal = SimpleNamespace(name="某乙", client_type="natural")
        beneficiary = SimpleNamespace(name="某丙", client_type="natural")
        name, relation = infer_criminal_party_fields(
            "某乙为其父亲某丙涉嫌某罪一案委托合同",
            principals=[principal],
            beneficiaries=[beneficiary],
            which_side="10",
        )
        assert name == "某丙"
        assert relation == "父亲"

    def test_beneficiary_also_principal_stays_self(self) -> None:
        principal = SimpleNamespace(name="某丙", client_type="natural")
        beneficiary = SimpleNamespace(name="某丙", client_type="natural")
        name, relation = infer_criminal_party_fields(
            "某丙涉嫌某罪一案委托合同",
            principals=[principal],
            beneficiaries=[beneficiary],
            which_side="10",
            principal_relations=["本人"],
        )
        assert name == "某丙"
        assert relation == "本人"

    def test_self_entrusted_without_beneficiary_unchanged(self) -> None:
        principal = SimpleNamespace(name="某甲", client_type="natural")
        name, relation = infer_criminal_party_fields(
            "某甲涉嫌某罪一案辩护委托合同",
            principals=[principal],
            beneficiaries=[],
            which_side="13",
            principal_relations=[""],
        )
        assert name == "某甲"
        assert relation == "本人"
