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
    _is_usable_party,
    _labeled_party_names,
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
