"""外部模板「词表对齐 + 填充报告口径」的契约测试。

钉住两条 2026-12-11 真机实测得出的结论（不是推测）：

1. **提示词必须带 registry 词表**：不给词表时同一份法院空白表 13 个位置的 semantic_label
   与 registry 键零命中，正文渲染成 13 个 `/`；给词表后命中 8/13。
2. **兜底斜杠不能算「填充成功」**：旧口径把「写入 `/` 成功」计进 `filled_count`，
   于是 report 说 13/13 成功、正文全是斜杠，看接口的人无从分辨。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.documents.services.external_template.analysis_service import AnalysisService
from apps.documents.services.external_template.filling_service import FillingService
from apps.documents.services.placeholders.fallback import PLACEHOLDER_FALLBACK_VALUE

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_analysis(service_keys: list[list[str]] | None = None) -> AnalysisService:
    """构造 AnalysisService，registry 里的每个 service 携带一组占位符键。"""
    services = []
    for keys in service_keys if service_keys is not None else [["案件案号", "管辖法院"], ["申请人名称"]]:
        svc = MagicMock()
        svc.get_placeholder_keys.return_value = list(keys)
        svc.name = f"svc-{keys[0] if keys else 'empty'}"
        services.append(svc)
    registry = MagicMock()
    registry.get_all_services.return_value = services
    return AnalysisService(
        fingerprint_service=MagicMock(),
        llm_service=MagicMock(),
        placeholder_registry=registry,
    )


def _make_mapping(semantic_label: str) -> MagicMock:
    m = MagicMock()
    m.semantic_label = semantic_label
    m.fill_type = "text"
    m.position_locator = {"type": "paragraph", "paragraph_index": 0}
    m.position_description = "para 0"
    m.sort_order = 0
    m.id = 1
    return m


# ---------------------------------------------------------------------------
# 提示词：词表注入
# ---------------------------------------------------------------------------


class TestPromptVocabulary:
    def test_vocabulary_is_aggregated_deduped_and_sorted(self) -> None:
        svc = _make_analysis([["管辖法院", "案件案号"], ["案件案号", "申请人名称"]])
        with patch(
            "apps.documents.services.placeholders.fallback.get_service_placeholder_keys",
            side_effect=lambda s: s.get_placeholder_keys(),
        ):
            keys = svc._build_registry_vocabulary()
        assert keys == sorted(set(keys))
        assert keys == sorted(["管辖法院", "案件案号", "申请人名称"])

    def test_prompt_contains_every_registry_key(self) -> None:
        svc = _make_analysis([["案件案号", "管辖法院"], ["申请人名称"]])
        with patch(
            "apps.documents.services.placeholders.fallback.get_service_placeholder_keys",
            side_effect=lambda s: s.get_placeholder_keys(),
        ):
            prompt = svc._build_llm_prompt({"paragraphs": [{"position_locator": {"type": "paragraph"}}]})
        for key in ("案件案号", "管辖法院", "申请人名称"):
            assert key in prompt
        # 没有词表时模型会自己造词（实测「被执行人姓名或名称」对不上「被申请人名称」）
        assert "custom:" in prompt

    def test_prompt_without_vocabulary_keeps_legacy_shape(self) -> None:
        """registry 没初始化（空词表）时不能吐出一张空表让模型瞎猜。"""
        svc = _make_analysis([])
        with patch(
            "apps.documents.services.placeholders.fallback.get_service_placeholder_keys",
            side_effect=lambda s: s.get_placeholder_keys(),
        ):
            prompt = svc._build_llm_prompt({"paragraphs": []})
        assert "可用占位符词表" not in prompt
        assert "semantic_label" in prompt

    def test_analyze_uses_extended_max_tokens(self) -> None:
        """4096 真机撞顶截断 → JSON 未闭合 → 整次分析作废且不重试。"""
        assert AnalysisService.ANALYZE_MAX_TOKENS >= 16384


# ---------------------------------------------------------------------------
# 填充报告：兜底斜杠不计入 filled_count
# ---------------------------------------------------------------------------


class TestFillReportFallbackAccounting:
    def _service(self) -> FillingService:
        return FillingService(placeholder_registry=MagicMock())

    def test_fallback_value_is_not_counted_as_filled(self) -> None:
        svc = self._service()
        mappings: list[Any] = [_make_mapping("案件案号"), _make_mapping("银行账号")]
        doc = MagicMock()

        with patch.object(svc, "_write_by_fill_type", return_value=True):
            filled, fallback, skipped, manual_needed, errors = svc._apply_mappings(
                doc,
                mappings,
                {"案件案号": "（20XX）粤01执某某号"},
                {},
                template_id=1,
            )

        assert filled == 1  # 只有真值算填好
        assert fallback == 1  # 银行账号词表里没有 → 兜底斜杠
        assert skipped == 0
        assert manual_needed == ["银行账号"]
        assert errors == []

    def test_all_fallback_means_zero_filled(self) -> None:
        """真机复现的形状：13 个位置全部无值 —— 旧口径报 filled=13。"""
        svc = self._service()
        mappings = [_make_mapping(f"标签{i}") for i in range(13)]
        with patch.object(svc, "_write_by_fill_type", return_value=True):
            filled, fallback, skipped, manual_needed, _ = svc._apply_mappings(
                MagicMock(), mappings, {}, {}, template_id=1
            )

        assert filled == 0
        assert fallback == 13
        assert skipped == 0
        assert len(manual_needed) == 13

    def test_custom_values_are_real_fills(self) -> None:
        """人工补录的值算真值，不算兜底。"""
        svc = self._service()
        with patch.object(svc, "_write_by_fill_type", return_value=True):
            filled, fallback, _, manual_needed, _ = svc._apply_mappings(
                MagicMock(),
                [_make_mapping("银行账号")],
                {},
                {"银行账号": "6222****"},
                template_id=1,
            )

        assert (filled, fallback, manual_needed) == (1, 0, [])

    def test_service_level_slash_also_counts_as_fallback(self) -> None:
        """第二层兜底：键命中了，但该案件没这个值，service 自己回退成 `/`。

        真机案例：`案件案号` 命中了词表（算 hit），值却是 `/` —— 若只按
        ``needs_manual`` 判兜底，这里会被计成 filled。
        """
        svc = self._service()
        with patch.object(svc, "_write_by_fill_type", return_value=True):
            filled, fallback, skipped, manual_needed, _ = svc._apply_mappings(
                MagicMock(),
                [_make_mapping("案件案号")],
                {"案件案号": PLACEHOLDER_FALLBACK_VALUE},
                {},
                template_id=1,
            )

        assert (filled, fallback, skipped) == (0, 1, 0)
        assert manual_needed == []  # 值层面兜底不算 manual_needed（键是命中的）

    def test_blank_service_value_counts_as_fallback(self) -> None:
        svc = self._service()
        with patch.object(svc, "_write_by_fill_type", return_value=True):
            filled, fallback, _, _, _ = svc._apply_mappings(
                MagicMock(), [_make_mapping("案件案号")], {"案件案号": "   "}, {}, template_id=1
            )

        assert (filled, fallback) == (0, 1)

    def test_write_failure_stays_skipped(self) -> None:
        """写失败既不是 filled 也不是 fallback，必须留在 skipped + errors。"""
        svc = self._service()
        with patch.object(svc, "_write_by_fill_type", return_value=False):
            filled, fallback, skipped, _, errors = svc._apply_mappings(
                MagicMock(), [_make_mapping("案件案号")], {"案件案号": "x"}, {}, template_id=1
            )

        assert (filled, fallback, skipped) == (0, 0, 1)
        assert len(errors) == 1

    @pytest.mark.parametrize("label", ["银行账号", "开户银行网点"])
    def test_fallback_value_constant_is_slash(self, label: str) -> None:
        svc = self._service()
        value, needs_manual = svc._resolve_mapping_value(_make_mapping(label), {}, {})
        assert (value, needs_manual) == (PLACEHOLDER_FALLBACK_VALUE, True)


# ---------------------------------------------------------------------------
# 同段多空：空位级写入
# ---------------------------------------------------------------------------


class _Run:
    def __init__(self, text: str = "") -> None:
        self.text = text


class _Paragraph:
    """最小可用的段落替身：文本由 runs 拼出，行为与 python-docx 一致。"""

    def __init__(self, text: str) -> None:
        self.runs: list[_Run] = [_Run(text)]

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)

    def add_run(self, value: str) -> None:
        self.runs.append(_Run(value))


class _Doc:
    def __init__(self, texts: list[str]) -> None:
        self.paragraphs = [_Paragraph(t) for t in texts]


class TestBlankSpans:
    def test_spaces_and_underscores(self) -> None:
        from apps.documents.services.external_template.filling_service import _blank_spans

        text = "我方依据生效的            （法律文书）申请执行被执行人        （20XX）粤01执字____号"
        assert len(_blank_spans(text)) == 3

    def test_leading_indent_and_trailing_padding_ignored(self) -> None:
        from apps.documents.services.external_template.filling_service import _blank_spans

        # 段首两个全角空格是排版缩进，段尾空白是撑行，都不是「待填的空」
        assert _blank_spans("　　当事人：") == []
        assert _blank_spans("当事人：张三　　　　") == []


class TestSlotPlanning:
    def test_two_mappings_two_blanks_form_one_group(self) -> None:
        svc = FillingService(placeholder_registry=MagicMock())
        doc = _Doc(["申请执行被执行人        与        纠纷"])
        mappings = [_make_mapping("被执行人名称"), _make_mapping("案由")]
        for m in mappings:
            m.position_locator = {"type": "paragraph", "paragraph_index": 0}

        plan = svc._plan_slot_groups(doc, mappings)

        assert plan == {0: mappings}

    def test_single_mapping_keeps_whole_paragraph_write(self) -> None:
        """「年　月　日」这类一段一值不能被拆成空位写入，否则会把年和日拆坏。"""
        svc = FillingService(placeholder_registry=MagicMock())
        doc = _Doc(["年   月   日"])
        mappings = [_make_mapping("日期")]
        mappings[0].position_locator = {"type": "paragraph", "paragraph_index": 0}

        assert svc._plan_slot_groups(doc, mappings) == {}

    def test_more_mappings_than_blanks_falls_back(self) -> None:
        svc = FillingService(placeholder_registry=MagicMock())
        doc = _Doc(["只有        一个空"])
        mappings = [_make_mapping("a"), _make_mapping("b")]
        for m in mappings:
            m.position_locator = {"type": "paragraph", "paragraph_index": 0}

        assert svc._plan_slot_groups(doc, mappings) == {}

    def test_slots_written_in_reading_order(self) -> None:
        """回归：逐条写会让空位前移、第 2 个值写进第 3 个空——必须整段一次写完。"""
        from apps.documents.services.external_template.filling_service import _write_paragraph_slots

        para = _Paragraph("申请人            ，被执行人            ，标的            ，备注            。")
        assert _write_paragraph_slots(para, ["甲", "乙", "丙", "丁"]) is True
        assert para.text == "申请人甲，被执行人乙，标的丙，备注丁。"

    def test_insufficient_blanks_leaves_text_untouched(self) -> None:
        from apps.documents.services.external_template.filling_service import _write_paragraph_slots

        para = _Paragraph("年   月   日")
        assert _write_paragraph_slots(para, ["2026", "12", "11"]) is False
        assert para.text == "年   月   日"

    def test_slot_values_reach_docx_and_counts_split(self) -> None:
        """同段 4 空：真值 2 条 + 兜底 2 条，正文里四个空都要有值。"""
        svc = FillingService(placeholder_registry=MagicMock())
        doc = _Doc(["生效的        申请执行        (    )执字    号"])
        mappings = [_make_mapping(label) for label in ("判决书名称", "被申请人名称", "年份", "序号")]
        for m in mappings:
            m.position_locator = {"type": "paragraph", "paragraph_index": 0}

        filled, fallback, skipped, manual_needed, _ = svc._apply_mappings(
            doc,
            mappings,
            {"判决书名称": "民事判决书", "被申请人名称": "张三", "年份": PLACEHOLDER_FALLBACK_VALUE},
            {},
            template_id=1,
        )

        assert (filled, fallback, skipped) == (2, 2, 0)
        assert manual_needed == ["序号"]
        assert doc.paragraphs[0].text == "生效的民事判决书申请执行张三(/)执字/号"


# ---------------------------------------------------------------------------
# 结构相似复用 + 同机构 few-shot（「越用越准」的载体）
# ---------------------------------------------------------------------------


class TestStructureReuse:
    def test_signature_normalizes_blank_width(self) -> None:
        a = {"paragraphs": [{"text": "申请执行被执行人　　　　"}]}
        b = {"paragraphs": [{"text": "申请执行被执行人　　　　　　　"}]}
        svc = _make_analysis()
        assert svc._structure_signature(a) == svc._structure_signature(b)

    def test_similar_template_requires_same_paragraph_count(self) -> None:
        svc = _make_analysis()
        target = {"paragraphs": [{"text": "一"}, {"text": "二"}]}
        shorter = MagicMock()
        shorter.structure_json = {"paragraphs": [{"text": "一"}]}
        with patch("apps.documents.models.external_template.ExternalTemplate.objects") as mock_objects:
            mock_objects.filter.return_value.exclude.return_value.exclude.return_value.only.return_value = [shorter]
            found, score = svc._find_similar_template(target, MagicMock(law_firm_id=1, pk=9))
        assert (found, score) == (None, 0.0)

    def test_similar_template_hit_above_threshold(self) -> None:
        svc = _make_analysis()
        target = {"paragraphs": [{"text": "申请执行被执行人"}, {"text": "执行案号"}]}
        candidate = MagicMock()
        candidate.structure_json = {"paragraphs": [{"text": "申请执行被申请执行人"}, {"text": "执行案号"}]}
        with patch("apps.documents.models.external_template.ExternalTemplate.objects") as mock_objects:
            mock_objects.filter.return_value.exclude.return_value.exclude.return_value.only.return_value = [candidate]
            found, score = svc._find_similar_template(target, MagicMock(law_firm_id=1, pk=9))
        assert found is candidate
        assert score >= AnalysisService.STRUCTURE_REUSE_THRESHOLD


class TestFewShot:
    def test_no_source_name_means_no_examples(self) -> None:
        svc = _make_analysis()
        assert svc._build_fewshot_examples(MagicMock(source_name="")) == []

    def test_prompt_lists_previous_labels(self) -> None:
        svc = _make_analysis([["案件案号"]])
        with patch(
            "apps.documents.services.placeholders.fallback.get_service_placeholder_keys",
            side_effect=lambda s: s.get_placeholder_keys(),
        ):
            prompt = svc._build_llm_prompt(
                {"paragraphs": []},
                fewshot=[{"position": "段落 5", "label": "案件案号"}],
            )
        assert "同一机构此前已人工确认过的映射" in prompt
        assert "段落 5 → 案件案号" in prompt


# ---------------------------------------------------------------------------
# 词表：微信号有真实数据源（Client.wechat_alias）
# ---------------------------------------------------------------------------


class TestWechatPlaceholder:
    def test_key_and_metadata_registered(self) -> None:
        from apps.documents.services.placeholders.case.case_common_service import CaseCommonPlaceholderService

        assert "案件我方当事人微信号" in CaseCommonPlaceholderService.placeholder_keys
        assert "案件我方当事人微信号" in CaseCommonPlaceholderService.placeholder_metadata


# ---------------------------------------------------------------------------
# 银行账户：从财产线索解析（数据源是 PropertyClue，不是 Client 字段）
# ---------------------------------------------------------------------------


class TestParseBankClue:
    """线上实际存在的三种写法都要能吃下。"""

    def test_labeled_fullwidth_colon(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import parse_bank_clue

        parsed = parse_bank_clue("开户银行（网点）： 某农业银行某支行 \r\n账号： 6222 0000 0000 0000 \r\n户名： 某某")
        assert parsed["bank_name"] == "某农业银行某支行"
        assert parsed["account_no"] == "6222000000000000"
        assert parsed["account_name"] == "某某"

    def test_two_bare_lines(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import parse_bank_clue

        parsed = parse_bank_clue("中国邮政储蓄银行某营业所\n6222100000000000")
        assert parsed["bank_name"] == "中国邮政储蓄银行某营业所"
        assert parsed["account_no"] == "6222100000000000"

    def test_numbered_lines_with_parentheses(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import parse_bank_clue

        parsed = parse_bank_clue("1.某人的银行账户\n(1)户名：某某\n(2)银行名称：某银行某分行\n(3)银行账号：6222 3000 0000 0000")
        assert parsed["account_name"] == "某某"
        assert parsed["bank_name"] == "某银行某分行"
        assert parsed["account_no"] == "6222300000000000"

    def test_garbage_yields_empty_not_guess(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import parse_bank_clue

        parsed = parse_bank_clue("详见附件回单")
        assert parsed == {"bank_name": "", "account_no": "", "account_name": ""}

    def test_empty_content(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import parse_bank_clue

        assert parse_bank_clue("")["account_no"] == ""


class TestBankAccountPlaceholderService:
    def test_keys_registered(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import (
            KEY_ACCOUNT_NAME,
            KEY_ACCOUNT_NO,
            KEY_BANK_NAME,
            OurPartyBankAccountPlaceholderService,
        )

        assert OurPartyBankAccountPlaceholderService.placeholder_keys == [
            KEY_BANK_NAME,
            KEY_ACCOUNT_NO,
            KEY_ACCOUNT_NAME,
        ]

    def test_no_case_returns_empty_keys(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import (
            OurPartyBankAccountPlaceholderService,
        )

        result = OurPartyBankAccountPlaceholderService().generate({})
        assert set(result.values()) == {""}

    def test_first_parsable_clue_wins(self) -> None:
        from apps.documents.services.placeholders.case.party_bank_account_service import (
            OurPartyBankAccountPlaceholderService,
        )

        svc = OurPartyBankAccountPlaceholderService()
        clue = MagicMock(id=1, content="户名：某某\n开户行：某支行\n账号：6222 0000 0000 0000")
        with patch("apps.client.models.PropertyClue.objects") as mock_clue:
            mock_clue.filter.return_value.order_by.return_value = [clue]
            parsed = svc._first_parsable_clue(1)
        assert parsed is not None
        assert parsed["account_no"] == "6222000000000000"
