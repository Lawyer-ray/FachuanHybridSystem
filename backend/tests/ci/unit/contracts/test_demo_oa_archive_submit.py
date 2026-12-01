"""演示动作 `oa_archive_submit` 的门禁与契约单测。

为什么不并进 `test_demo_litigation.py`：那个文件守的是「种子常量自洽 + 库名门禁」，
这个文件守的是「新增动作不会绕开演示库门禁、回执号稳定可念」。两者改动的理由不同，
合在一起会让「种子改了要动哪个测试」变成一个要去翻 diff 的问题。

为什么不连真实演示库：本文件的断言全部是「在非 demo 库上必须拒绝」和「动作已登记」，
用 patch 换库名就能证；连库反而会让单测依赖 `make demo-seed` 跑过。
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from ninja.errors import HttpError

from apps.contracts.services.demo_litigation_service import DemoLitigationService


def test_oa_archive_submit_registered_as_run_action() -> None:
    """动作名必须登记在 handlers 里：没登记时前端只会收到一个 400，现场看起来像按钮坏了。"""
    service = DemoLitigationService()
    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_demo"}):
        with patch.object(DemoLitigationService, "_run_oa_archive_submit", return_value={"summary": "ok"}) as handler:
            result = service.run_action("oa_archive_submit", None)
    handler.assert_called_once()
    assert result["action"] == "oa_archive_submit"
    assert result["success"] is True
    assert result["summary"] == "ok"


def test_oa_archive_submit_rejected_outside_demo_db() -> None:
    """真库/开发库必须 403：这条动作会读归档目录与合同，放宽门禁等于把演示接口开到生产。"""
    service = DemoLitigationService()
    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_dev"}):
        with pytest.raises(HttpError) as exc_info:
            service.run_action("oa_archive_submit", None)
    assert exc_info.value.status_code == 403


def test_unknown_action_still_400() -> None:
    """新增动作不能把「未知动作」的既有契约改掉。"""
    service = DemoLitigationService()
    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_demo"}):
        with pytest.raises(HttpError) as exc_info:
            service.run_action("no_such_action", None)
    assert exc_info.value.status_code == 400


def test_receipt_is_derived_from_oa_case_number() -> None:
    """回执号必须确定性：现场重复点按钮不能换编号。

    直接调私有方法会连带查库，所以这里只验「派生规则」这一段：把库访问整体 patch 掉，
    留一个假 contract + 假 Final PDF，断言回执号与归档记录的组装结果。
    """
    from pathlib import Path

    service = DemoLitigationService()
    fake_pdf = Path("/tmp/demo-final.pdf")

    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_demo"}):
        with (
            patch("apps.contracts.models.Contract.objects.filter") as filter_mock,
            patch.object(DemoLitigationService, "_locate_archive_pdf", return_value=fake_pdf),
            patch.object(DemoLitigationService, "_get_archive_dir", return_value=None),
        ):
            filter_mock.return_value.first.return_value = object()
            first = service._run_oa_archive_submit(None)
            second = service._run_oa_archive_submit(None)

    assert first["receipt"] == "OA-ARCH-2026-0418-01"
    assert first["receipt"] == second["receipt"]
    assert first["filename"] == "demo-final.pdf"
    assert first["archive_records"] == []
    assert "回执 OA-ARCH-2026-0418-01" in first["summary"]
