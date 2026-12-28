"""Tests for typo_checker batch planning (``plan_typo_batches``)."""

from __future__ import annotations

import itertools
import json
from unittest.mock import MagicMock

import pytest
from django.test import override_settings

from apps.contract_review.services.review.typo_checker import (
    TYPO_BATCH_SIZE,
    TypoChecker,
    plan_typo_batches,
    typo_batch_size,
)


class TestTypoBatchSize:
    def test_default_is_twenty(self):
        assert TYPO_BATCH_SIZE == 20
        assert typo_batch_size() == TYPO_BATCH_SIZE

    @override_settings(CONTRACT_REVIEW_TYPO_BATCH_SIZE=60)
    def test_setting_overrides_default(self):
        assert typo_batch_size() == 60

    @override_settings(CONTRACT_REVIEW_TYPO_BATCH_SIZE="abc")
    def test_invalid_setting_falls_back_to_default(self):
        assert typo_batch_size() == TYPO_BATCH_SIZE

    @override_settings(CONTRACT_REVIEW_TYPO_BATCH_SIZE=0)
    def test_non_positive_setting_falls_back_to_default(self):
        assert typo_batch_size() == TYPO_BATCH_SIZE


class TestPlanTypoBatches:
    @staticmethod
    def _assert_covers(bounds: list[tuple[int, int]], paragraph_count: int) -> None:
        """批次必须无缝、不重叠、按序覆盖全部段落。"""
        assert bounds[0][0] == 0
        assert bounds[-1][1] == paragraph_count
        for (start, end), (next_start, _next_end) in itertools.pairwise(bounds):
            assert end == next_start
            assert end > start

    def test_twenty_per_batch_keeps_fifty_paragraphs_at_three_batches(self):
        """50 段 @20 仍是 3 批（尾批 10 段够大，不合并）。"""
        assert plan_typo_batches(50, 20) == [(0, 20), (20, 40), (40, 50)]

    def test_tail_batch_of_one_merges_into_previous(self):
        """241 段 @20：尾批只有 1 段，并进上一批 → 12 批而不是 13 批。"""
        bounds = plan_typo_batches(241, 20)

        assert len(bounds) == 12
        assert bounds[-1] == (220, 241)
        self._assert_covers(bounds, 241)

    def test_sixty_per_batch_gives_four_batches_for_241_paragraphs(self):
        bounds = plan_typo_batches(241, 60)

        assert bounds == [(0, 60), (60, 120), (120, 180), (180, 241)]

    def test_single_batch_document_is_not_merged_away(self):
        assert plan_typo_batches(3, 20) == [(0, 3)]

    def test_empty_document_plans_nothing(self):
        assert plan_typo_batches(0, 20) == []
        assert plan_typo_batches(10, 0) == []

    @pytest.mark.parametrize("paragraph_count", [1, 7, 20, 50, 241, 400])
    @pytest.mark.parametrize("batch_size", [20, 60])
    def test_batches_always_cover_every_paragraph(self, paragraph_count, batch_size):
        bounds = plan_typo_batches(paragraph_count, batch_size)

        self._assert_covers(bounds, paragraph_count)
        # 合并只吃尾批：除最后一批外都不超过批大小
        assert all(end - start <= batch_size for start, end in bounds[:-1])


class TestCheckTyposBatchWiring:
    def test_sixty_per_batch_cuts_llm_calls_from_thirteen_to_four(self):
        """241 段：@20 旧口径 13 次往返，@60 + 尾批合并 4 次。"""
        llm = MagicMock()
        resp = MagicMock()
        resp.content = json.dumps([])
        llm.complete.return_value = resp
        checker = TypoChecker(llm)
        paragraphs = [f"第{i}段合同正文" for i in range(241)]

        with override_settings(CONTRACT_REVIEW_TYPO_BATCH_SIZE=60):
            assert checker.check_typos(paragraphs) == []

        assert llm.complete.call_count == 4
        prompts = [call.kwargs["prompt"] for call in llm.complete.call_args_list]
        for start in (0, 60, 120, 180):
            assert any(f"[段落{start}] " in prompt for prompt in prompts)
        # 尾批并进第 4 批：最后一批同时带段落 180 与 240
        last = next(prompt for prompt in prompts if "[段落180] " in prompt)
        assert "[段落240] " in last
