"""开演前体检必须抓得住「同一个 message_id 有两行」。

**为什么单独立一条**：那个形态不会让任何接口报错——`reset_show_state` / `get_context` /
本体检三处各拿 `.first()`，看起来一切正常，唯一症状是第 1 幕开场画面「已经切完了」。
体检是唯一能在开演前看见它的地方（2026-12-04 实际出现过：IMAP 那行 18 段、
手动上传那行 33 段，两行 `received_at` 完全相同）。
"""

from __future__ import annotations

from datetime import datetime
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command

from apps.contracts.management.commands.seed_demo_litigation import INBOX_MESSAGE_ID
from apps.message_hub.models import InboxMessage, MessageSource

pytestmark = pytest.mark.django_db

RECEIVED_AT = datetime(2026, 11, 24, 10, 32, tzinfo=ZoneInfo("Asia/Shanghai"))
_ENSURE_DEMO_DB = "apps.contracts.services.demo_litigation_service.DemoLitigationService.ensure_demo_db"


def _make_pack(*, display_name: str, segs: int) -> InboxMessage:
    source = MessageSource.objects.create(
        source_type="manual_upload",
        display_name=display_name,
        sync_since=RECEIVED_AT,
    )
    return InboxMessage.objects.create(
        source=source,
        message_id=INBOX_MESSAGE_ID,
        subject="恒晟五金——扫描件（45 页）",  # privacy-allow（演示虚构主体）
        sender="客户",
        received_at=RECEIVED_AT,
        has_attachments=True,
        attachments_meta=[{"filename": "45页.pdf", "local_path": "inbox_attachments/demo/x.pdf", "page_count": 45}],
        draft_state={"segs": [{"no": i} for i in range(segs)]} if segs else {},
    )


def _run_check() -> str:
    """跑一次体检，返回 stdout。体检默认会 raise SystemExit(1)（本测试环境缺律师/归档等）。"""
    out = StringIO()
    # 体检第一道闸门是「库名必须以 _demo 结尾」；测试库叫 test_fachuan_dev，这里只放行它。
    with patch(_ENSURE_DEMO_DB, return_value="fachuan_match_demo"):
        with pytest.raises(SystemExit):
            call_command("check_demo_match_show", stdout=out)
    return out.getvalue()


def test_flags_two_rows_with_same_message_id() -> None:
    _make_pack(display_name="演示：律所工作邮箱（IMAP）", segs=18)
    _make_pack(display_name="演示：诉讼线客户扫描件", segs=33)

    out = _run_check()

    assert "种子包唯一性" in out
    assert "有 2 行" in out
    # 两行的来源与段数都要摊在脸上，人才知道该留哪一封
    assert "IMAP" in out
    assert "18 段" in out and "33 段" in out


def test_single_row_passes_that_check() -> None:
    _make_pack(display_name="演示：诉讼线客户扫描件", segs=0)

    out = _run_check()

    assert "种子包唯一性：1 行" in out


def test_does_not_delete_anything() -> None:
    """只报不删：体检跑完，重复行仍在（删哪封是人拍板的事）。"""
    _make_pack(display_name="A", segs=18)
    _make_pack(display_name="B", segs=33)

    _run_check()

    assert InboxMessage.objects.filter(message_id=INBOX_MESSAGE_ID).count() == 2
