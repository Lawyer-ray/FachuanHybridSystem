"""专项法律顾问聘用合同：律师资料判定 / 文书身份归一 / 合同卷宗分支（纯函数，无 DB）。

现场真名是「专项法律顾问聘用合同」（客户盖章后寄回的签章件抬头），而卷宗里的既有写法
是「专项合同」（`专项合同（案名）V2_20261201.docx`）。这两件事都失效过：

1. 名字里没有「代理 / 委托」，`is_lawyer_material` 判 False，合同掉进兜底目录而不是
   `<案件根>/1-律师资料/1-合同`；
2. `canonical_doc_type` 认不出两者是同一份文书，回传件于是另起序号与版本。
"""

from __future__ import annotations

import pytest

from apps.cases.services.material.scan_archive_naming import (
    canonical_doc_type,
    contract_subdir_keyword,
    infer_target_name,
    is_lawyer_material,
)

CASE = "张某诉某公司买卖合同纠纷一案"


class TestSpecialContractIsLawyerMaterial:
    """律所自有档案：卷宗的《专项合同》与回传件的抬头写法都要落 `1-律师资料/1-合同`。"""

    @pytest.mark.parametrize(
        "name",
        [
            "专项法律顾问聘用合同",  # 回传签章件的真名（命中的是「聘用合同」「专项合同」）
            "专项合同",  # 卷宗里的既有写法
            "专项法律顾问合同",  # 命中的是「顾问合同」「法律顾问」
            "专项_法律顾问_聘用合同",  # 拆解侧名字过了 sanitize_upload_filename（`/`、括号变 `_`）
            "常年法律顾问合同",
        ],
    )
    def test_special_contract_names_are_lawyer_docs(self, name):
        assert is_lawyer_material(name)

    def test_service_quality_card_is_still_a_lawyer_doc(self):
        """`监督卡` 这类既有特征不能被新增词挤掉（原判据不能回归）。"""
        assert is_lawyer_material("律师办案服务质量监督卡")

    @pytest.mark.parametrize("name", ["授权委托书", "起诉状", "信封", "所函", "律师事务所所函", "证据清单"])
    def test_filing_and_junk_materials_are_not_lawyer_docs(self, name):
        """授权委托书 / 所函 的 segment_type 也是「委托材料」，但它们必须留在立案材料。"""
        assert not is_lawyer_material(name)


class TestSpecialContractIdentity:
    """三种写法要认成同一份文书，身份键取卷宗里的写法「专项合同」。"""

    def test_three_writings_share_one_identity(self):
        assert (
            canonical_doc_type("专项法律顾问聘用合同")
            == canonical_doc_type("专项法律顾问合同")
            == canonical_doc_type("专项合同")
        )

    def test_identity_is_the_dossier_writing(self):
        assert canonical_doc_type("专项法律顾问聘用合同") == "专项合同"

    def test_does_not_swallow_the_retainer_family(self):
        """「专项代理合同」是《民商事合同》家族，不能被专项合同组抢走。"""
        assert canonical_doc_type("专项代理合同") == canonical_doc_type("民商事合同")
        assert canonical_doc_type("专项代理合同") != canonical_doc_type("专项合同")

    def test_other_consulting_contracts_keep_their_own_identity(self):
        """常年法律顾问合同不是同一份文书：专项合同组的别名刻意都带「专项」。"""
        assert canonical_doc_type("常年法律顾问合同") != canonical_doc_type("专项合同")

    def test_scan_follows_the_dossier_contract_version(self):
        """归一的真收益：卷宗里已有《专项合同》V2 docx，回传的签章件要接上 1/V2，不是另起 1/V1。"""
        existing = [f"1-专项合同（{CASE}）V2_20261201.docx"]
        target = infer_target_name(existing, doc_type="专项法律顾问聘用合同", case_name=CASE)
        assert (target.ordinal, target.version, target.matched_existing) == (1, 2, True)


class TestContractSubdirKeyword:
    """文书名 → 合同卷宗分支关键字（`1-律师资料/1-合同`、`2-客户资料`、`3-办案`）。"""

    def test_lawyer_contract_goes_to_lawyer_zone(self):
        assert contract_subdir_keyword("专项法律顾问聘用合同") == ("律师资料", "合同")
        assert contract_subdir_keyword("专项合同") == ("律师资料", "合同")

    @pytest.mark.parametrize("name", ["法定代表人身份证明", "营业执照", "主体信息表", "身份_证明材料"])
    def test_client_identity_goes_to_customer_zone(self, name):
        assert contract_subdir_keyword(name) == ("客户资料",)

    @pytest.mark.parametrize("name", ["起诉状", "代理词", "证据清单", "庭审笔录", ""])
    def test_everything_else_goes_to_case_zone(self, name):
        assert contract_subdir_keyword(name) == ("办案",)

    def test_lawyer_check_wins_over_client_identity_words(self):
        """律师资料优先：合同名里带「身份证明」也不能把合同本身挪去客户资料。"""
        assert contract_subdir_keyword("专项法律顾问聘用合同（附身份证明）") == ("律师资料", "合同")
