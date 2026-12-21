"""CourtAllFetcher 单元测试 — 一张网统一三通道（送达 + 通知 + 日程）。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

try:
    from plugins import has_message_hub_plugin

    _HAS_MH = has_message_hub_plugin()
except ImportError:
    _HAS_MH = False

pytestmark = pytest.mark.skipif(not _HAS_MH, reason="message_hub plugin not installed")

from apps.message_hub.models import SourceType, SyncStatus

if _HAS_MH:
    from plugins.message_hub.services.court.court_all_fetcher import CourtAllFetcher


def _source() -> MagicMock:
    src = MagicMock()
    src.display_name = "测试一张网"
    return src


class TestCourtAllFetcher:
    def test_runs_three_channels_and_sums(self) -> None:
        fetcher = CourtAllFetcher()
        fetcher._inbox = MagicMock(fetch_new_messages=MagicMock(return_value=2))
        fetcher._message = MagicMock(fetch_new_messages=MagicMock(return_value=3))
        fetcher._schedule = MagicMock(fetch_new_messages=MagicMock(return_value=1))
        src = _source()

        total = fetcher.fetch_new_messages(src, window_days=7)
        assert total == 6
        fetcher._inbox.fetch_new_messages.assert_called_once_with(src, window_days=7)
        fetcher._message.fetch_new_messages.assert_called_once_with(src, window_days=7)
        fetcher._schedule.fetch_new_messages.assert_called_once_with(src, window_days=7)
        assert src.last_sync_status == SyncStatus.SUCCESS
        assert src.last_sync_error == ""

    def test_one_channel_failure_keeps_going(self) -> None:
        fetcher = CourtAllFetcher()
        fetcher._inbox = MagicMock(fetch_new_messages=MagicMock(side_effect=RuntimeError("送达挂了")))
        fetcher._message = MagicMock(fetch_new_messages=MagicMock(return_value=3))
        fetcher._schedule = MagicMock(fetch_new_messages=MagicMock(return_value=1))
        src = _source()

        total = fetcher.fetch_new_messages(src)
        assert total == 4
        assert src.last_sync_status == SyncStatus.SUCCESS
        assert "送达" in src.last_sync_error
        assert "RuntimeError" in src.last_sync_error
        # 另两条照常被调用
        fetcher._message.fetch_new_messages.assert_called_once()
        fetcher._schedule.fetch_new_messages.assert_called_once()

    def test_all_channels_fail_marks_failed_and_raises(self) -> None:
        fetcher = CourtAllFetcher()
        for ch in ("_inbox", "_message", "_schedule"):
            setattr(fetcher, ch, MagicMock(fetch_new_messages=MagicMock(side_effect=RuntimeError(f"{ch} 挂了"))))
        src = _source()

        with pytest.raises(RuntimeError, match="全部子通道失败"):
            fetcher.fetch_new_messages(src)
        assert src.last_sync_status == SyncStatus.FAILED
        assert "送达" in src.last_sync_error and "通知" in src.last_sync_error and "日程" in src.last_sync_error

    def test_download_attachment_delegates_to_inbox(self) -> None:
        fetcher = CourtAllFetcher()
        fetcher._inbox = MagicMock(download_attachment=MagicMock(return_value=(b"x", "a.pdf", "application/pdf")))
        src = _source()

        result = fetcher.download_attachment(src, "sdbh-1", 0)
        assert result == (b"x", "a.pdf", "application/pdf")
        fetcher._inbox.download_attachment.assert_called_once_with(src, "sdbh-1", 0)


class TestGetFetcherDispatchCourt:
    @pytest.mark.skipif(not _HAS_MH, reason="message_hub plugin not installed")
    def test_court_returns_all_fetcher(self) -> None:
        from apps.message_hub.services import get_fetcher

        if _HAS_MH:
            fetcher = get_fetcher(SourceType.COURT)
            from plugins.message_hub.services.court.court_all_fetcher import CourtAllFetcher

            assert isinstance(fetcher, CourtAllFetcher)
