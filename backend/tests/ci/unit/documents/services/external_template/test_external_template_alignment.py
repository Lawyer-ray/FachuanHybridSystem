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
