"""b-0238-f1：行政/刑事阶段码没有 OA「代理何方」实测选项表时不得静默填 01（原告）。"""

from __future__ import annotations

import logging

import pytest

from apps.oa_filing.services.oa_scripts.jtn.adapter import map_which_side_value


def test_admin_first_trial_defendant_is_not_forced_to_plaintiff_01(caplog: pytest.LogCaptureFixture) -> None:
    """行政一审（0402）我方是被告：代理何方留空由用户在 OA 手选，不填成 01 原告。"""
    with caplog.at_level(logging.WARNING, logger="apps.oa_filing.jtn_adapter"):
        assert map_which_side_value("defendant", "0402") == ""
    assert "0402" in caplog.text


def test_criminal_first_trial_leaves_which_side_blank(caplog: pytest.LogCaptureFixture) -> None:
    """刑事一审（0503）同样无实测选项表：留空，不落到任何猜值。"""
    with caplog.at_level(logging.WARNING, logger="apps.oa_filing.jtn_adapter"):
        assert map_which_side_value("plaintiff", "0503") == ""
    assert "0503" in caplog.text


def test_measured_stages_keep_their_options() -> None:
    """民商事/仲裁阶段已有实测选项表，映射结果不变（回归）。"""
    assert map_which_side_value("defendant", "0301") == "02"
    assert map_which_side_value("respondent", "0304") == "06"
    assert map_which_side_value("defendant", "") == "01"  # 非诉无阶段沿用 01
