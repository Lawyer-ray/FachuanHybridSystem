"""立案合同附件上传的 iframe / file input 时序回归单测（不起真浏览器）。

背景（2026-12-24 事故，session 133/134）：WP-06 把固定 sleep 改成 wait_for_frame 后，
`page.frames` 一挂载 iframe 就带 URL（此时文档还没解析完），wait_for_frame 立刻返回；
紧随其后的 `input[type=file].count()` 返回 0 → 报「上传弹窗内未找到文件选择控件」。

本测钉住修复口径：不能再用裸 count() 判断控件存在，必须等控件真正出现
（wait_for_selector，与归档上传 _upload_files 同款等待）；超时才报错。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from apps.oa_filing.services.oa_scripts.jtn.filing import playwright_filing as pf_mod
from apps.oa_filing.services.oa_scripts.jtn.filing.playwright_filing import PlaywrightFilingMixin


def _upload_frame(*, wait_error: Exception | None = None) -> MagicMock:
    """mock 上传弹窗 frame：wait_for_selector 可配置超时。"""
    frame = MagicMock()
    frame.wait_for_selector = AsyncMock(side_effect=wait_error) if wait_error else AsyncMock()
    file_input = MagicMock()
    file_input.first = MagicMock()
    file_input.first.set_input_files = AsyncMock()
    frame.locator = MagicMock(return_value=file_input)
    frame.evaluate = AsyncMock()
    return frame


def _upload_page(frame: Any) -> MagicMock:
    """mock 主页面：上传按钮可点，wait_for_frame 返回给定 frame。"""
    page = MagicMock()
    upload_btn = MagicMock()
    upload_btn.count = AsyncMock(return_value=1)
    upload_btn.first = MagicMock()
    upload_btn.first.click = AsyncMock()
    rows_locator = MagicMock()
    rows_locator.count = AsyncMock(return_value=1)
    page.locator = MagicMock(side_effect=lambda selector: upload_btn if "upFile_contract" in selector else rows_locator)
    page.evaluate = AsyncMock()
    return page


@pytest.fixture
def patch_flow(monkeypatch: pytest.MonkeyPatch):
    """把 wait_for_frame / poll_until / sleep 换成确定性替身。"""
    holder: dict[str, Any] = {}

    async def _wait_for_frame(page, predicate, *, timeout=10.0, interval=0.15):
        _ = page, predicate, timeout, interval
        return holder["frame"]

    monkeypatch.setattr(pf_mod, "wait_for_frame", _wait_for_frame)
    monkeypatch.setattr(pf_mod, "poll_until", AsyncMock(return_value=True))
    monkeypatch.setattr(pf_mod, "asyncio", MagicMock(sleep=AsyncMock()))
    return holder


class TestUploadContractFilesWaitsForInput:
    @pytest.mark.asyncio
    async def test_waits_for_file_input_selector_before_counting(self, patch_flow) -> None:
        """iframe 挂载后必须先等 input[type=file] 出现，不能裸 count()。"""
        frame = _upload_frame()
        patch_flow["frame"] = frame
        page = _upload_page(frame)
        mixin = PlaywrightFilingMixin()

        await mixin._upload_contract_files(page, ["/tmp/contract.docx"])

        frame.wait_for_selector.assert_awaited_once_with('input[type="file"]', state="attached", timeout=15_000)
        frame.locator.assert_called_with('input[type="file"]')

    @pytest.mark.asyncio
    async def test_timeout_raises_readable_error(self, patch_flow) -> None:
        """等待控件超时才报「上传弹窗内未找到文件选择控件」。"""
        frame = _upload_frame(wait_error=PlaywrightTimeoutError("timeout 15000ms exceeded"))
        patch_flow["frame"] = frame
        page = _upload_page(frame)
        mixin = PlaywrightFilingMixin()

        with pytest.raises(RuntimeError, match="上传弹窗内未找到文件选择控件"):
            await mixin._upload_contract_files(page, ["/tmp/contract.docx"])


class TestFillCaseContactDoesNotLogPii:
    @pytest.mark.asyncio
    async def test_contact_result_logs_only_counts_and_flags(self, caplog: pytest.LogCaptureFixture) -> None:
        """V3-08-1：联系人填写结果只记计数与布尔标记，不把 nameValue/phoneValue 原文写进日志。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import CaseInfo

        fake_phone = "138" + "0013" + "8000"
        page = MagicMock()
        page.wait_for_selector = AsyncMock()
        page.evaluate = AsyncMock(return_value={"names": 1, "phones": 1, "nameValue": "某甲", "phoneValue": fake_phone})
        mixin = PlaywrightFilingMixin()
        mixin._page = page
        info = CaseInfo(
            manager_id="",
            manager_name="",
            category="03",
            stage="0301",
            which_side="02",
            kindtype="KindType03_10",
            kindtype_sed="KindType03_1013",
            kindtype_thr="",
            case_name="测试案件",
            contact_name="某甲",
            contact_phone=fake_phone,
        )

        with caplog.at_level("INFO", logger="apps.oa_filing.jtn"):
            await mixin._fill_case_contact(info)

        assert fake_phone not in caplog.text
        assert "某甲" not in caplog.text
        assert "phone_filled=True" in caplog.text
        assert "name_filled=True" in caplog.text
