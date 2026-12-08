"""VLM 视觉转写的防幻觉闸门：提示词约束 + 数字锚点交叉校验。

两条目的是同一个：模型在模糊/被印章遮挡处**不要猜**。
- 源头：提示词禁止补全，看不清用 □；
- 事后：拿本地 OCR 当参照比高价值数字锚点，对不上就标记待核。

**只报不修**是这里最重要的设计约束：本地 OCR 是弱引擎（实测关键点命中：本地 3/9、视觉档 7/9），
用弱引擎覆盖强引擎是净损失；两个引擎不一致时，正确动作是让不确定变可见。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.document_recognition.services.text_extraction_service import (
    ANCHOR_PROBE_PAGES,
    TextExtractionResult,
    TextExtractionService,
)
from apps.document_recognition.services.vlm_ocr_service import (
    TRANSCRIBE_PROMPT,
    case_number_shape,
    digit_anchors,
    hallucination_signal,
)


class TestPromptForbidsCompletion:
    def test_prompt_bans_guessing(self):
        assert "禁止猜测补全" in TRANSCRIBE_PROMPT
        assert "□" in TRANSCRIBE_PROMPT

    def test_prompt_bans_adding_content(self):
        assert "不得添加原文没有的内容" in TRANSCRIBE_PROMPT

    def test_prompt_still_asks_for_verbatim(self):
        assert "逐字转录" in TRANSCRIBE_PROMPT


class TestDigitAnchors:
    def test_excludes_years(self):
        assert digit_anchors("2026年 2025年 1999年") == set()

    def test_keeps_long_runs(self):
        assert digit_anchors("案号 粤0604 电话 075788889999") == {"0604", "075788889999"}

    def test_folds_fullwidth_digits(self):
        assert digit_anchors("０６０４") == digit_anchors("0604")

    def test_ignores_short_runs(self):
        assert digit_anchors("第1条 3月 5日") == set()


class TestCaseNumberShape:
    @pytest.mark.parametrize(
        "text",
        [
            "（2026）粤0604民初1234号",  # privacy-allow 虚构案号
            "(2026)粤0604民初1234号",  # privacy-allow 虚构案号
            "（ 2026 ）  粤0604 民初 1234 号",
        ],
    )
    def test_normalizes_bracket_and_space_variants(self, text):
        assert case_number_shape(text) == "（2026）粤0604民初1234号"  # privacy-allow 虚构案号

    def test_returns_none_when_absent(self):
        assert case_number_shape("本案无案号，仅有受理费 120000 元") is None


class TestHallucinationSignal:
    """判据刻意保守：宁可漏报，不要误报。"""

    _VLM = "受理费120000元账号6222021234567890123联系电话075788889999"  # privacy-allow 虚构卡号
    _LOCAL_DISJOINT = "受理费998877元账号6200001111222233334联系电话075700001111"  # privacy-allow 虚构卡号

    def test_no_reference_means_no_signal(self):
        assert hallucination_signal(self._VLM, "") is None
        assert hallucination_signal("", self._LOCAL_DISJOINT) is None

    def test_thin_local_evidence_means_no_signal(self):
        assert hallucination_signal(self._VLM, "受理费120000元") is None

    def test_short_local_text_means_no_signal(self):
        # 本地 OCR 只吐出一小截 = 它自己就是弱结果，不够格当参照
        assert hallucination_signal(self._VLM * 5, self._LOCAL_DISJOINT) is None

    def test_zero_overlap_is_flagged(self):
        signal = hallucination_signal(self._VLM, self._LOCAL_DISJOINT)
        assert signal is not None
        assert "零重合" in signal

    def test_any_shared_anchor_suppresses_signal(self):
        # 只要共享一个数字锚点，就认为是同一份文书（宁可漏报）
        assert (
            hallucination_signal(self._VLM, "受理费120000元账号6200001111222233334电话075700001111") is None
        )  # privacy-allow 虚构卡号

    def test_case_number_mismatch_is_flagged(self):
        vlm = "（2026）粤0604民初1234号 受理费120000元 账号6222021234567890123"  # privacy-allow 虚构案号
        local = "（2026）粤0604民初9999号 受理费120000元 账号6222021234567890123"  # privacy-allow 虚构案号
        signal = hallucination_signal(vlm, local)
        assert signal is not None
        assert "案号不一致" in signal
        assert "1234" in signal and "9999" in signal

    def test_matching_case_number_is_clean(self):
        text = "（2026）粤0604民初1234号 受理费120000元 账号6222021234567890123"  # privacy-allow 虚构案号
        assert hallucination_signal(text, text) is None

    def test_never_raises_on_non_str(self):
        """旁路校验绝不能把已成功的转写拖下水。"""
        assert (
            hallucination_signal(MagicMock(), "受理费120000元账号6200001111222233334") is None
        )  # privacy-allow 虚构卡号
        assert hallucination_signal("受理费120000元", None) is None  # type: ignore[arg-type]


class TestCrossCheckWiring:
    """接线：命中只加 review_flags，不替换文本、不阻断任务。"""

    _VLM = "受理费120000元账号6222021234567890123联系电话075788889999"  # privacy-allow 虚构卡号
    _LOCAL_DISJOINT = "受理费998877元账号6200001111222233334联系电话075700001111"  # privacy-allow 虚构卡号

    def _svc(self) -> TextExtractionService:
        return TextExtractionService()

    def test_flag_added_and_vlm_text_kept(self):
        svc = self._svc()
        vlm = TextExtractionResult(self._VLM, "vlm", True)
        with patch.object(
            svc, "_extract_pdf_with_ocr", return_value=TextExtractionResult(self._LOCAL_DISJOINT, "ocr", True)
        ):
            result = svc._cross_check_vlm("/tmp/a.pdf", vlm)

        assert result.success is True
        assert result.text == self._VLM  # 绝不替换
        assert result.extraction_method == "vlm"
        assert result.review_flags
        assert "vlm_anchor_mismatch" in result.review_flags[0]

    def test_clean_pair_adds_no_flag(self):
        svc = self._svc()
        vlm = TextExtractionResult(self._VLM, "vlm", True)
        with patch.object(svc, "_extract_pdf_with_ocr", return_value=TextExtractionResult(self._VLM, "ocr", True)):
            result = svc._cross_check_vlm("/tmp/a.pdf", vlm)

        assert result.review_flags == ()
        assert result.text == self._VLM

    def test_probe_failure_adds_no_flag(self):
        svc = self._svc()
        vlm = TextExtractionResult(self._VLM, "vlm", True)
        with patch.object(svc, "_extract_pdf_with_ocr", return_value=TextExtractionResult("", "ocr", False)):
            result = svc._cross_check_vlm("/tmp/a.pdf", vlm)

        assert result.review_flags == ()

    def test_probe_exception_never_breaks_transcription(self):
        svc = self._svc()
        vlm = TextExtractionResult(self._VLM, "vlm", True)
        with patch.object(svc, "_extract_pdf_with_ocr", side_effect=RuntimeError("engine down")):
            result = svc._cross_check_vlm("/tmp/a.pdf", vlm)

        assert result is vlm  # 原样返回，连包装都不做

    def test_probe_pages_bounded_by_constant(self):
        svc = self._svc()
        vlm = TextExtractionResult(self._VLM, "vlm", True)
        with patch.object(svc, "_extract_pdf_with_ocr", return_value=TextExtractionResult("", "ocr", False)) as m:
            svc._cross_check_vlm("/tmp/a.pdf", vlm, max_pages=99)
        m.assert_called_once_with("/tmp/a.pdf", max_pages=ANCHOR_PROBE_PAGES)

    def test_zero_constant_disables_probe(self):
        svc = self._svc()
        vlm = TextExtractionResult(self._VLM, "vlm", True)
        with (
            patch("apps.document_recognition.services.text_extraction_service.ANCHOR_PROBE_PAGES", 0),
            patch.object(svc, "_extract_pdf_with_ocr") as m,
        ):
            result = svc._cross_check_vlm("/tmp/a.pdf", vlm)

        assert result is vlm
        m.assert_not_called()
