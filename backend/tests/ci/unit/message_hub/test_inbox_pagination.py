"""收件箱分页与计数：keyset 游标、未读/总数接口、回传件台账按消息去重。

背景（实测真库 fachuan_dev）：
- 收件箱 643 条（邮箱 404 + 一张网 239），首屏 ``limit=200`` 拉回 ~126 KB；页签角标与
  未读数从 200 行列表推导，被截断成 200 / 161（真实未读 365）。
- 回传件台账 297 行，前 50 条消息就对应 291 行（单条失败消息可攒 69 行）；按 ``limit=200``
  取台账会被失败历史吃光，后面页的消息静默丢徽标。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.message_hub.api.inbox_api import count_inbox_messages, list_messages
from apps.message_hub.models import InboxMessage, MessageSource, ReturnedFiling
from apps.message_hub.services.inbox_query import decode_inbox_cursor
from apps.organization.models import AccountCredential, LawFirm, Lawyer


class _AdminRequest:
    """只提供 list_messages / count_inbox_messages 用到的 request.user。"""

    def __init__(self) -> None:
        self.user = type("_U", (), {"id": 1, "is_admin": True, "is_superuser": True, "is_authenticated": True})()


def _source() -> MessageSource:
    return MessageSource.objects.create(
        source_type="imap",
        display_name="邮箱（分页测试）",
        credential=None,
        is_enabled=True,
        sync_since=timezone.now(),
    )


def _msg(source: MessageSource, msg_id: str, *, received_at: datetime | None = None, read: bool = False) -> InboxMessage:
    return InboxMessage.objects.create(
        source=source,
        message_id=msg_id,
        subject=f"主题 {msg_id}",
        sender="发件人 <a@example.com>",
        received_at=received_at or timezone.now(),
        read_at=timezone.now() if read else None,
    )


def _page(limit: int, cursor: str | None = None) -> list[dict[str, Any]]:
    rows = list_messages(_AdminRequest(), limit=limit, cursor=cursor, slim=True)
    import json

    return json.loads(rows.content)  # type: ignore[attr-defined]


def _cursor_of(last_row: dict[str, Any]) -> str:
    return f"{last_row['received_at']}|{last_row['id']}"


@pytest.mark.django_db
class TestInboxCursorPagination:
    def test_cursor_pages_do_not_overlap_and_cover_all(self) -> None:
        source = _source()
        base = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        for i in range(5):
            _msg(source, f"m{i}", received_at=base.replace(minute=i))

        page1 = _page(2)
        assert len(page1) == 2
        page2 = _page(2, _cursor_of(page1[-1]))
        page3 = _page(2, _cursor_of(page2[-1]))
        assert len(page3) == 1

        ids = [r["id"] for r in page1 + page2 + page3]
        assert len(ids) == len(set(ids)) == 5

    def test_same_received_at_breaks_tie_by_id(self) -> None:
        """同一时刻的多条消息：只按 received_at 比较会重复或漏行，必须用 (received_at, id)。"""
        source = _source()
        when = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        for i in range(4):
            _msg(source, f"tie{i}", received_at=when)

        page1 = _page(2)
        page2 = _page(2, _cursor_of(page1[-1]))
        assert len(page2) == 2
        assert {r["id"] for r in page1} & {r["id"] for r in page2} == set()
        assert {r["id"] for r in page1} | {r["id"] for r in page2} == set(
            InboxMessage.objects.values_list("id", flat=True)
        )

    def test_top_insert_does_not_shift_pages(self) -> None:
        """翻到第二页后顶部插入新消息：游标仍从原位置向后，不重复不丢。"""
        source = _source()
        base = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        for i in range(4):
            _msg(source, f"m{i}", received_at=base.replace(minute=i))

        page1 = _page(2)
        _msg(source, "new", received_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
        page2 = _page(2, _cursor_of(page1[-1]))
        assert len(page2) == 2
        assert {r["id"] for r in page1} & {r["id"] for r in page2} == set()

    def test_invalid_cursor_returns_400_not_first_page(self) -> None:
        from apps.core.exceptions import ValidationException

        with pytest.raises(ValidationException) as exc:
            decode_inbox_cursor("not-a-cursor")
        assert exc.value.code == "INBOX_BAD_CURSOR"
        with pytest.raises(ValidationException):
            decode_inbox_cursor("2026-01-01T10:00:00+08:00|0")


@pytest.mark.django_db
class TestInboxCountsEndpoint:
    def test_counts_total_and_unread_with_source_filter(self) -> None:
        source = _source()
        _msg(source, "c1")
        _msg(source, "c2", read=True)
        _msg(source, "c3")

        counts = count_inbox_messages(_AdminRequest(), source_type="imap")
        assert counts == {"total": 3, "unread": 2}


@pytest.mark.django_db
class TestReturnedFilingDedupe:
    def test_one_row_per_message_prefers_filed_then_needs_confirm(self) -> None:
        from apps.message_hub.services.inbox_access import visible_sources_qs
        from apps.message_hub.services.returned_scan_service import list_returned_filings

        source = _source()
        msg = _msg(source, "rf1")
        ReturnedFiling.objects.create(inbox_message=msg, status=ReturnedFiling.Status.FAILED, error="旧失败")
        filed = ReturnedFiling.objects.create(inbox_message=msg, status=ReturnedFiling.Status.FILED, case_name="某案")
        ReturnedFiling.objects.create(
            inbox_message=msg,
            status=ReturnedFiling.Status.NEEDS_CONFIRM,
            review_reason=ReturnedFiling.ReviewReason.TARGET_NOT_FOUND,
        )
        # 管理员视角 = 全部来源可见（与 _AdminRequest 同口径）
        admin = _AdminRequest().user
        rows = list_returned_filings(visible_sources_qs(admin), message_ids=[msg.id], limit=10)
        assert [r.id for r in rows] == [filed.id]

    def test_limit_counts_messages_not_history_rows(self) -> None:
        """单条消息 69 行失败历史不能把第二条消息挤出 limit=1 的结果。"""
        from django.contrib.auth import get_user_model

        from apps.message_hub.services.inbox_access import visible_sources_qs
        from apps.message_hub.services.returned_scan_service import list_returned_filings

        admin = get_user_model().objects.create_superuser(username="inbox_dedupe_admin", password="x")
        source = _source()
        noisy = _msg(source, "noisy")
        for i in range(5):
            ReturnedFiling.objects.create(inbox_message=noisy, status=ReturnedFiling.Status.FAILED, error=f"{i}")
        quiet = _msg(source, "quiet")
        ReturnedFiling.objects.create(inbox_message=quiet, status=ReturnedFiling.Status.FILED)

        rows = list_returned_filings(visible_sources_qs(admin), message_ids=[noisy.id, quiet.id], limit=2)
        assert {r.inbox_message_id for r in rows} == {noisy.id, quiet.id}
        rows1 = list_returned_filings(visible_sources_qs(admin), message_ids=[noisy.id, quiet.id], limit=1)
        assert len(rows1) == 1


@pytest.mark.django_db
class TestInboxCountsHttp:
    def test_counts_endpoint_via_http(self) -> None:
        firm = LawFirm.objects.create(name="分页测试律所")
        user = Lawyer.objects.create_user(
            username="inbox_counts_user",
            password="x",
            is_admin=True,
            is_superuser=True,
            law_firm=firm,
        )
        client = Client()
        client.force_login(user)
        cred = AccountCredential.objects.create(lawyer=user, site_name="邮箱", account="a@example.com", password="enc")  # pragma: allowlist secret
        source = MessageSource.objects.create(
            source_type="imap", display_name="测试邮箱", credential=cred, is_enabled=True, sync_since=timezone.now()
        )
        _msg(source, "h1")
        _msg(source, "h2", read=True)

        resp = client.get("/api/v1/inbox/messages/counts", {"source_type": "imap"})
        assert resp.status_code == 200
        assert resp.json() == {"total": 2, "unread": 1}
