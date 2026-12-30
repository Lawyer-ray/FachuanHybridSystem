"""当事人抽取：不许把「裸后缀碎片」当成当事人名（2026-12-02 真机事故）。

## 事故现场

一封回传件的 OCR 文本里有这么一段（费用条款里的收款银行）。扫描件没有文本层，
OCR 把银行名断成了两行：

```
（3）收款银行及地址：中国建设银行
股份有限公司某某广场支行
```

第一行含「地址」被地址行闸门跳过，第二行没有地址词、于是进正则。`_ORG_RE` 的字符类
不含空白，真名拼不回来，而掉在行首的「股份有限公司」却恰好能拆成
`前缀=股份` + `后缀=有限公司`（`_ORG_SUFFIXES` 自带后缀嵌套：股份有限公司 ⊃ 有限公司），
`fullmatch` 通过 → 成了唯一候选名。

后果不是「没认出来」，而是**认错**：这个碎片拿去 `icontains` 命中库里 11 个无关案件的
当事人，台账上于是出现 5 条 0.6 分的假候选（全是同一批升平百货系案件），
真正的项目（非诉专项，没有案件）反而一条都没有。

本文件锁定的就是这条链路上的三个纯函数行为。
"""

from __future__ import annotations

from apps.message_hub.services.inbox_archive_service import (
    _is_envelope_page,
    _is_usable_party,
    _labeled_party_names,
    _normalize_labeled_person,
    _normalize_party,
    _party_candidates,
)


class TestBareSuffixFragmentIsRejected:
    """裸后缀不是当事人名。"""

    def test_chinese_stock_company_suffix_is_not_a_party(self) -> None:
        assert _is_usable_party("股份有限公司") is False

    def test_bare_limited_company_suffix_is_not_a_party(self) -> None:
        assert _is_usable_party("有限公司") is False

    def test_bare_limited_liability_suffix_is_not_a_party(self) -> None:
        assert _is_usable_party("有限责任公司") is False

    def test_normalize_returns_empty_for_fragment(self) -> None:
        """清洗函数与判据必须同源：判 False 的名字不能留着原文进清单。"""
        assert _normalize_party("股份有限公司") == ""

    def test_real_names_still_pass(self) -> None:
        assert _is_usable_party("佛山市某某塑料制品有限公司") is True
        assert _is_usable_party("江门市某某灯饰配件有限公司") is True

    def test_names_ending_with_stock_company_suffix_still_pass(self) -> None:
        """真名本身以「股份有限公司」结尾的必须仍然可用（只是不能**开头**）。"""
        assert _is_usable_party("佛山市某某调味食品股份有限公司") is True


class TestOcrLineBreakIsRepaired:
    """OCR 断行/断词后，名字要能拼回来。"""

    def test_internal_space_is_removed(self) -> None:
        assert _party_candidates(["佛山市某某塑料制品有限 公司"], 5) == ["佛山市某某塑料制品有限公司"]

    def test_full_width_space_inside_name(self) -> None:
        assert _party_candidates(["佛山市某某塑料制品有限\u3000公司"], 5) == ["佛山市某某塑料制品有限公司"]

    def test_bank_line_break_no_longer_yields_fragment(self) -> None:
        """事故现场的原样输入：以前返回 ['股份有限公司']，现在必须一条都没有。"""
        pages = ["（3）收款银行及地址：中国建设银行", "股份有限公司某某广场支行"]
        assert _party_candidates(pages, 5) == []

    def test_whole_address_line_is_still_skipped(self) -> None:
        assert _party_candidates(["（3）收款银行及地址：中国建设银行股份有限公司某某广场支行"], 5) == []


class TestTwoNamesAreNotGlued:
    """两个名字之间的空白不能被当成分词符删掉。"""

    def test_two_adjacent_names_do_not_become_one(self) -> None:
        names = _party_candidates(["甲公司 乙公司"], 5)
        assert "甲公司乙公司" not in names

    def test_suffix_count_guard(self) -> None:
        """一段匹配里出现两个后缀 → 肯定是跨了两个名字的边界，判不可用。"""
        assert _is_usable_party("甲公司乙公司") is False


class TestLabeledPartyNames:
    """字段位（甲方/委托人…）优先，且不受标签内部空白干扰。"""

    def test_plain_label(self) -> None:
        assert _labeled_party_names(["甲方：佛山市某某塑料制品有限公司"]) == ["佛山市某某塑料制品有限公司"]

    def test_label_split_by_full_width_space(self) -> None:
        assert _labeled_party_names(["甲\u3000方：佛山市某某塑料制品有限公司"]) == [
            "佛山市某某塑料制品有限公司"
        ]

    def test_label_followed_by_address_text(self) -> None:
        line = "委托人名称：佛山市某某塑料制品有限公司  地址：某市某路1号"
        assert _labeled_party_names([line]) == ["佛山市某某塑料制品有限公司"]


class TestLabeledNaturalPerson:
    """字段位上的自然人姓名（没有机构后缀，不能走 ``_normalize_party`` 的机构校验）。"""

    def test_natural_person_names_are_accepted_at_label_positions(self) -> None:
        pages = ["甲方：张三", "委托人姓名 张三", "被告：李四"]
        assert _labeled_party_names(pages) == ["张三", "李四"]
        assert _party_candidates(pages) == ["张三", "李四"]

    def test_natural_person_name_with_middle_dot(self) -> None:
        assert _labeled_party_names(["甲方：古丽·买提"]) == ["古丽·买提"]
        assert _normalize_labeled_person("·张三") == ""
        assert _normalize_labeled_person("张·") == ""

    def test_party_candidates_include_labeled_person(self) -> None:
        pages = ["甲方：张三", "被告：李四", "某某饲料实业有限公司 诉 张三"]
        names = _party_candidates(pages)
        assert names[:2] == ["张三", "李四"]
        assert "某某饲料实业有限公司" in names

    def test_empty_or_noise_labels_are_rejected(self) -> None:
        pages = ["甲方：", "甲方：双方", "被告：答辩", "第三人：本人", "甲方：签名", "甲方：盖章"]
        assert _labeled_party_names(pages) == []

    def test_label_word_itself_is_not_a_person(self) -> None:
        for word in ("甲方", "乙方", "委托人", "原告", "被告", "第三人", "当事人", "申请人", "被申请人"):
            assert _normalize_labeled_person(word) == ""

    def test_org_label_still_goes_through_org_branch(self) -> None:
        assert _labeled_party_names(["甲方：某某有限公司"]) == ["某某有限公司"]
        assert _party_candidates(["甲方：某某有限公司"]) == ["某某有限公司"]

    def test_org_with_parentheses_is_not_truncated_into_person(self) -> None:
        assert _labeled_party_names(["甲方：某某（广州）科技有限公司"]) == ["某某（广州）科技有限公司"]

    def test_our_firm_and_law_firm_are_rejected(self) -> None:
        assert _labeled_party_names(["甲方：本所", "甲方：我方", "甲方：某某律师事务所"]) == []

    def test_person_name_with_parenthesized_note_is_cleaned(self) -> None:
        assert _labeled_party_names(["甲方：张三（身份证号：123）"]) == ["张三"]
        assert _labeled_party_names(["甲方：张三 地址：某市"]) == ["张三"]

    def test_person_name_is_deduped(self) -> None:
        assert _labeled_party_names(["甲方：张三", "委托人：张三", "委托人姓名 张三"]) == ["张三"]

    def test_labeled_person_does_not_change_org_normalizer(self) -> None:
        assert _normalize_party("张三") == ""


class TestLeadNoiseIsStripped:
    """正文里紧贴名字的过渡词不能被吃进名字（否则 icontains 一条也查不到）。"""

    def test_connective_before_name(self) -> None:
        pages = [
            "甲方：佛山市某某塑料制品有限公司",
            "鉴于：甲方拟就江门市某某灯饰配件有限公司 拖欠 款项 之事宜",
        ]
        names = _party_candidates(pages, 5)
        assert "佛山市某某塑料制品有限公司" in names
        assert "江门市某某灯饰配件有限公司" in names
        # 任何一条候选都必须能真的拿去查库：带过渡词的写法不能留在清单里
        assert all(not name.startswith("拟就") for name in names)
        assert all(not name.startswith("甲方拟就") for name in names)


class TestCourtDocumentParties:
    """回传件最常见的两种形态：一份聘用合同（甲方/乙方）+ 一段鉴于条款。"""

    def test_special_retainer_contract(self) -> None:
        pages = [
            "专项法律顾问聘用合同",
            "甲方：佛山市某某塑料制品有限公司",
            "统一社会信用代码：91440606MAKBK5CQ5D",  # privacy-allow 虚构信用代码
            "乙方：北京金诚同达（广州）律师事务所",  # privacy-allow 本所名称
            "鉴于：甲方拟就江门市某某灯饰配件有限公司 拖欠 款项 之事宜",
        ]
        names = _party_candidates(pages, 5)
        # 本所（乙方）必须被排除，委托人与其相对方必须在
        assert names[0] == "佛山市某某塑料制品有限公司"
        assert not any("律师事务所" in name for name in names)


class TestDeliveryNoiseIsNotParty:
    """投递面单 / 银行账户行里的机构名不是当事人（2026-12-30 真机：信封制造单位成了当事人）。"""

    def test_manufacturer_line_is_not_a_candidate(self) -> None:
        pages = ["制造单位：某某纸业有限公司\n顺丰速运 运单号 SF0001", "甲方：张三"]
        assert _party_candidates(pages) == ["张三"]

    def test_bank_account_line_is_not_a_candidate(self) -> None:
        pages = ["开户行：某某银行股份有限公司广州某某支行\n账号：6222000000000000", "甲方：张三"]
        names = _party_candidates(pages)
        assert "张三" in names
        assert not any("银行" in name for name in names)

    def test_envelope_page_whole_page_skipped(self) -> None:
        pages = [
            "顺丰速运 运单号 SF0001\n制造单位：某某包装材料有限公司\n收件人：张三\n寄件人：某某公司",
            "甲方：李四",
        ]
        names = _party_candidates(pages)
        assert names == ["李四"]

    def test_two_logistics_signals_without_legal_signal_is_envelope(self) -> None:
        envelope = "制造单位：某某包装材料有限公司\n顺丰速运 运单号 SF0001"
        assert _party_candidates([envelope]) == []
        assert _is_envelope_page(envelope) is True

    def test_one_signal_or_legal_signal_is_not_envelope(self) -> None:
        assert _is_envelope_page("制造单位：某某包装材料有限公司") is False
        assert _is_envelope_page("甲方：张三\n顺丰速运 运单号 SF0001") is False
