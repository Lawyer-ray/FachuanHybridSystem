"""b-0238-f1 & 2026-12-28 实测枚举：各阶段代理何方按 OA WhichSideGetList 实测表映射，未实测阶段留空。"""

from __future__ import annotations

import logging

import pytest

from apps.oa_filing.services.oa_scripts.jtn.adapter import map_which_side_value


def test_admin_first_trial_defendant_maps_to_02_not_01() -> None:
    """行政一审（0402，2026-12-28 实测）我方是被告：映射到 02 被告，绝不落成 01 原告。"""
    assert map_which_side_value("defendant", "0402") == "02"
    assert map_which_side_value("plaintiff", "0402") == "01"


def test_criminal_stages_use_measured_which_side_options() -> None:
    """刑事各阶段（2026-12-28 实测 WhichSideGetList）：犯罪嫌疑人/被告人/上诉人/受害人/自诉人/证人。"""
    assert map_which_side_value("criminal_defendant", "0501") == "10"  # 侦查 → 犯罪嫌疑人
    assert map_which_side_value("criminal_defendant", "0502") == "10"  # 审查起诉 → 犯罪嫌疑人
    assert map_which_side_value("criminal_defendant", "0503") == "13"  # 一审 → 被告人
    assert map_which_side_value("criminal_defendant", "0504") == "03"  # 二审 → 上诉人
    assert map_which_side_value("victim", "0501") == "27"  # 侦查 → 受害人
    assert map_which_side_value("victim", "0500") == "12"  # 自诉 → 自诉人
    assert map_which_side_value("witness", "0501") == "28"  # 侦查 → 证人


def test_unmeasured_stage_still_leaves_which_side_blank(caplog: pytest.LogCaptureFixture) -> None:
    """未实测的未知阶段码仍留空并告警，绝不静默填 01 原告。"""
    with caplog.at_level(logging.WARNING, logger="apps.oa_filing.jtn_adapter"):
        assert map_which_side_value("defendant", "9999") == ""
    assert "9999" in caplog.text


def test_measured_stages_keep_their_options() -> None:
    """民商事/仲裁阶段已有实测选项表，映射结果不变（回归）。"""
    assert map_which_side_value("defendant", "0301") == "02"
    assert map_which_side_value("respondent", "0304") == "06"
    assert map_which_side_value("defendant", "") == "01"  # 非诉无阶段沿用 01
