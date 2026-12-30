"""Playwright 立案链路「特殊案件」填写回归（不起真浏览器）。

OA 立案页 project_is_teshu 是带 data-type="ChangeTeshu" 的 select，选「是」后
OA 前端才显示 project_special_reason（textarea）；所以必须先设 is_teshu 再填
special_reason。本测用 AsyncMock 记录 _set_select / _set_field 调用序列。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import CaseInfo
from apps.oa_filing.services.oa_scripts.jtn.filing.playwright_filing import PlaywrightFilingMixin

_PREFIX = "ctl00_ctl00_mainContentPlaceHolder_projmainPlaceHolder_project_"


def _make_case_info(**overrides: Any) -> CaseInfo:
    base: dict[str, Any] = {
        "manager_id": "",
        "manager_name": "",
        "category": "04",
        "stage": "0402",
        "which_side": "01",
        "kindtype": "",
        "kindtype_sed": "",
        "kindtype_thr": "",
        "case_name": "某公司诉某市某区税务局行政处罚一案",
        "case_desc": "案情简介",
        "start_date": "2026-12-30",
        "is_special": "1",
        "special_reason": "涉及行政机关",
    }
    base.update(overrides)
    return CaseInfo(**base)


def _make_mixin() -> tuple[PlaywrightFilingMixin, list[tuple[str, str, str]]]:
    """构造 mixin 并把表单类方法替成记录器，返回 (mixin, calls)。"""
    calls: list[tuple[str, str, str]] = []

    async def _set_select(page: Any, element_id: str, value: str) -> None:
        _ = page
        calls.append(("select", element_id, value))

    async def _set_field(page: Any, element_id: str, value: str) -> None:
        _ = page
        calls.append(("field", element_id, value))

    mixin = PlaywrightFilingMixin()
    mixin._page = MagicMock()
    mixin._set_select = AsyncMock(side_effect=_set_select)  # type: ignore[method-assign]
    mixin._set_field = AsyncMock(side_effect=_set_field)  # type: ignore[method-assign]
    mixin._set_select_chosen = AsyncMock(return_value=True)  # type: ignore[method-assign]
    mixin._settle_project_ajax = AsyncMock()  # type: ignore[method-assign]
    mixin._wait_select_option = AsyncMock(return_value=True)  # type: ignore[method-assign]
    mixin._fill_case_contact = AsyncMock()  # type: ignore[method-assign]
    return mixin, calls


class TestPlaywrightFillCaseInfoSpecialCase:
    @pytest.mark.asyncio
    async def test_administrative_case_selects_teshu_then_fills_reason(self) -> None:
        mixin, calls = _make_mixin()
        await mixin._fill_case_info(_make_case_info())

        teshu_idx = calls.index(("select", f"{_PREFIX}is_teshu", "1"))
        reason_idx = calls.index(("field", f"{_PREFIX}special_reason", "涉及行政机关"))
        assert teshu_idx < reason_idx, "必须先选 is_teshu=1（触发 ChangeTeshu 显示原因框）再填 special_reason"

    @pytest.mark.asyncio
    async def test_non_special_case_clears_reason(self) -> None:
        mixin, calls = _make_mixin()
        await mixin._fill_case_info(
            _make_case_info(category="03", stage="0301", is_special="0", special_reason="不应写入")
        )

        assert ("select", f"{_PREFIX}is_teshu", "0") in calls
        assert ("field", f"{_PREFIX}special_reason", "") in calls
        assert ("field", f"{_PREFIX}special_reason", "不应写入") not in calls
