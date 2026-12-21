"""CourtMessageFetcher 单元测试 — 一张网站内消息（立案审核等通知）同步。"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

try:
    from plugins import has_message_hub_plugin

    _HAS_MH = has_message_hub_plugin()
except ImportError:
    _HAS_MH = False

pytestmark = pytest.mark.skipif(not _HAS_MH, reason="message_hub plugin not installed")

from django.utils import timezone

from apps.message_hub.models import InboxMessage, MessageSource, SourceType, SyncStatus

if _HAS_MH:
    from plugins.message_hub.services.court.court_message_fetcher import (
        CourtMessageFetcher,
        _all_before,
        _build_body,
        _build_subject,
        _is_excluded,
        _parse_publish_datetime,
        _record_date,
    )


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


class TestRecordDate:
    def test_uses_fbsj_s(self) -> None:
        assert _record_date({"fbsjS": "2026-12-21", "fbsj": None}) == "2026-12-21"

    def test_falls_back_to_fbsj(self) -> None:
        assert _record_date({"fbsjS": "", "fbsj": "2026-12-01"}) == "2026-12-01"

    def test_empty(self) -> None:
        assert _record_date({}) == ""


class TestParsePublishDatetime:
    def test_valid_date(self) -> None:
        dt = _parse_publish_datetime("2026-12-21")
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.day == 21
        assert timezone.is_aware(dt)

    @pytest.mark.parametrize("raw", ["", "not-a-date", "2026/12/21"])
    def test_invalid_falls_back_to_now(self, raw: str) -> None:
        dt = _parse_publish_datetime(raw)
        assert dt is not None
        assert timezone.is_aware(dt)


class TestBuildSubject:
    def test_type_and_text(self) -> None:
        subject = _build_subject({"xxlxmc": "立案审核", "xxxq": "某案审查通过"})
        assert subject == "立案审核：某案审查通过"

    def test_missing_type_falls_back_to_text(self) -> None:
        assert _build_subject({"xxxq": "只有内容"}) == "只有内容"

    def test_empty(self) -> None:
        assert _build_subject({}) == "(无主题)"

    def test_truncated_to_column_limit(self) -> None:
        subject = _build_subject({"xxlxmc": "立案审核", "xxxq": "x" * 600})
        assert len(subject) == 512


class TestBuildBody:
    def test_contains_all_fields(self) -> None:
        body = _build_body(
            {
                "xxlxmc": "立案审核",
                "fsfy": "测试人民法院",
                "fbsjS": "2026-12-21",
                "xxxq": "审查通过",
                "ywbh": "biz-1",
            }
        )
        assert "立案审核" in body
        assert "测试人民法院" in body
        assert "2026-12-21" in body
        assert "审查通过" in body
        assert "biz-1" in body

    def test_empty_ywbh_omitted(self) -> None:
        body = _build_body({"xxlxmc": "立案审核", "xxxq": "内容"})
        assert "业务ID" not in body


class TestIsExcluded:
    def test_delivery_is_excluded(self) -> None:
        assert _is_excluded({"xxlxdm": "13"}) is True

    @pytest.mark.parametrize("code", ["9", "14", "18", "19", "20", ""])
    def test_other_types_not_excluded(self, code: str) -> None:
        assert _is_excluded({"xxlxdm": code}) is False


class TestAllBefore:
    def test_all_earlier(self) -> None:
        records = [{"fbsjS": "2026-01-01"}, {"fbsjS": "2026-01-02"}]
        assert _all_before(records, "2026-02-01") is True

    def test_any_in_window(self) -> None:
        records = [{"fbsjS": "2026-01-01"}, {"fbsjS": "2026-02-05"}]
        assert _all_before(records, "2026-02-01") is False

    def test_missing_date_is_conservative(self) -> None:
        assert _all_before([{"fbsjS": ""}], "2026-02-01") is False

    def test_empty_records(self) -> None:
        assert _all_before([], "2026-02-01") is False


# ---------------------------------------------------------------------------
# Fetcher 全流程
# ---------------------------------------------------------------------------


def _msg_record(
    bh: str,
    *,
    xxlxdm: str = "9",
    xxlxmc: str = "立案审核",
    xxxq: str = "某案审查通过",
    fbsjS: str = "2026-12-21",
    xxlb: str = "2",
    **extra: Any,
) -> dict[str, Any]:
    record = {
        "bh": bh,
        "yhbs": "user-1",
        "ywbh": f"yw-{bh}",
        "xxlb": xxlb,
        "xxlxdm": xxlxdm,
        "xxlxmc": xxlxmc,
        "xxxq": xxxq,
        "fsfy": "测试人民法院",
        "fsfymc": None,
        "fbsj": None,
        "sfyx": 1,
        "dqsj": None,
        "xxmbkey": "xxfw.xxmb.lash.sh",
        "pcTzcs": None,
        "appTzcs": None,
        "fbsjS": fbsjS,
        "pcUrl": None,
        "pcTzlx": None,
        "appUrl": None,
        "appTzlx": None,
    }
    record.update(extra)
    return record


@pytest.mark.django_db
class TestCourtMessageFetcher:
    def setup_method(self) -> None:
        from apps.organization.models import AccountCredential, Lawyer

        lawyer, _ = Lawyer.objects.get_or_create(
            username="test_court_message_lawyer",
            defaults={"real_name": "测试律师"},
        )
        self.credential = AccountCredential.objects.create(
            lawyer=lawyer,
            site_name="court_zxfw",
            account="test_court_message_account",
            password="placeholder",  # pragma: allowlist secret
            url="https://zxfw.court.gov.cn",
        )
        self.source = MessageSource.objects.create(
            credential=self.credential,
            source_type=SourceType.COURT_MESSAGE,
            display_name="测试一张网通知",
            is_enabled=True,
            poll_interval_minutes=30,
            sync_since=timezone.now() - timedelta(days=30),
        )
        self.fetcher = CourtMessageFetcher()

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_empty_returns_zero_and_marks_success(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        mock_token.return_value = "fake-token"
        mock_api.return_value = {"data": [], "totalRows": 0}

        assert self.fetcher.fetch_new_messages(self.source) == 0
        self.source.refresh_from_db()
        assert self.source.last_sync_status == SyncStatus.SUCCESS

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_creates_message_and_excludes_delivery(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        mock_token.return_value = "fake-token"

        def _side_effect(url: str, token: str, data: dict[str, Any]) -> dict[str, Any]:
            if data["xxlb"] == 1:
                # 待办目前只有送达，应被排除
                return {"data": [_msg_record("todo-delivery", xxlxdm="13", xxlxmc="送达", xxlb="1")], "totalRows": 1}
            return {
                "data": [
                    _msg_record("notif-1"),
                    _msg_record("delivery-1", xxlxdm="13", xxlxmc="送达"),
                    _msg_record("notif-2", xxlxdm="14", xxlxmc="事项申请", xxxq="材料审核结果：接收"),
                ],
                "totalRows": 3,
            }

        mock_api.side_effect = _side_effect

        count = self.fetcher.fetch_new_messages(self.source)
        assert count == 2

        msg = InboxMessage.objects.get(source=self.source, message_id="notif-1")
        assert msg.subject == "立案审核：某案审查通过"
        assert msg.sender == "测试人民法院"
        assert msg.has_attachments is False
        assert "立案审核" in msg.body_text
        assert msg.received_at.year == 2026

        assert not InboxMessage.objects.filter(source=self.source, message_id="delivery-1").exists()
        assert not InboxMessage.objects.filter(source=self.source, message_id="todo-delivery").exists()

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_dedup_same_bh(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        mock_token.return_value = "fake-token"
        mock_api.return_value = {"data": [_msg_record("dup-1")], "totalRows": 1}

        assert self.fetcher.fetch_new_messages(self.source) == 1
        assert self.fetcher.fetch_new_messages(self.source) == 0
        assert InboxMessage.objects.filter(source=self.source, message_id="dup-1").count() == 1

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_pagination(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        mock_token.return_value = "fake-token"
        page1 = [_msg_record(f"p1-{i}") for i in range(100)]
        page2 = [_msg_record(f"p2-{i}") for i in range(5)]

        def _side_effect(url: str, token: str, data: dict[str, Any]) -> dict[str, Any]:
            if data["xxlb"] == 1:
                return {"data": [], "totalRows": 0}
            if data["pageNo"] == 1:
                return {"data": page1, "totalRows": 105}
            return {"data": page2, "totalRows": 105}

        mock_api.side_effect = _side_effect

        count = self.fetcher.fetch_new_messages(self.source)
        assert count == 105
        # 待办 1 次 + 消息 2 页 = 3 次
        assert mock_api.call_count == 3

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_window_days_passes_since_date(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        mock_token.return_value = "fake-token"
        mock_api.return_value = {"data": [], "totalRows": 0}

        self.fetcher.fetch_new_messages(self.source, window_days=7)
        _url, _token, payload = mock_api.call_args.args
        assert payload["fbsjKsrq"] != ""
        expected = timezone.localtime(timezone.now() - timedelta(days=7)).strftime("%Y-%m-%d")
        assert payload["fbsjKsrq"] == expected

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_skips_records_before_since(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        mock_token.return_value = "fake-token"
        mock_api.return_value = {
            "data": [_msg_record("old-1", fbsjS="2000-01-01")],
            "totalRows": 1,
        }

        # sync_since 是 30 天前，2000 年的记录应被过滤
        assert self.fetcher.fetch_new_messages(self.source) == 0

    @patch("plugins.message_hub.services.court.court_message_fetcher._invalidate_token")
    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_token_expired_retry(self, mock_token: MagicMock, mock_api: MagicMock, mock_invalidate: MagicMock) -> None:
        mock_token.return_value = "new-token"
        calls = {"n": 0}

        def _side_effect(url: str, token: str, data: dict[str, Any]) -> dict[str, Any]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise PermissionError("Token expired")
            return {"data": [], "totalRows": 0}

        mock_api.side_effect = _side_effect

        assert self.fetcher.fetch_new_messages(self.source) == 0
        assert mock_token.call_count == 2
        mock_invalidate.assert_called_once()

    @patch("plugins.message_hub.services.court.court_message_fetcher._invalidate_token")
    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_server_error_retry_with_token_refresh(
        self, mock_token: MagicMock, mock_api: MagicMock, mock_invalidate: MagicMock
    ) -> None:
        mock_token.side_effect = ["old-token", "new-token"]
        request = httpx.Request("POST", "https://zxfw.court.gov.cn/yzw/yzw-zxfw-xxfw/api/v1/znxx/list")
        response = httpx.Response(500, request=request)
        server_error = httpx.HTTPStatusError("Server error", request=request, response=response)
        calls = {"n": 0}

        def _side_effect(url: str, token: str, data: dict[str, Any]) -> dict[str, Any]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise server_error
            return {"data": [], "totalRows": 0}

        mock_api.side_effect = _side_effect

        assert self.fetcher.fetch_new_messages(self.source) == 0
        assert mock_token.call_count == 2
        mock_invalidate.assert_called_once()

    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_token_error_marks_failed(self, mock_token: MagicMock) -> None:
        mock_token.side_effect = RuntimeError("凭证不存在")

        with pytest.raises(RuntimeError, match="凭证不存在"):
            self.fetcher.fetch_new_messages(self.source)

        self.source.refresh_from_db()
        assert self.source.last_sync_status == SyncStatus.FAILED
        assert "凭证不存在" in self.source.last_sync_error

    def test_download_attachment_raises(self) -> None:
        with pytest.raises(ValueError, match="没有附件"):
            self.fetcher.download_attachment(self.source, "any-id", 0)

    @patch("plugins.message_hub.services.court.court_message_fetcher._api_post")
    @patch("plugins.message_hub.services.court.court_message_fetcher._acquire_token")
    def test_bulk_create_ignores_concurrent_conflict(self, mock_token: MagicMock, mock_api: MagicMock) -> None:
        """并发同步（手动 + 定时同秒触发）撞唯一键时不整批失败。"""
        mock_token.return_value = "fake-token"
        mock_api.return_value = {
            "data": [_msg_record("conc-1"), _msg_record("conc-2")],
            "totalRows": 2,
        }
        # 另一进程已插入 conc-1：pre-check 看见它，只提交 conc-2
        InboxMessage.objects.create(
            source=self.source,
            message_id="conc-1",
            subject="已存在",
            sender="法院",
            received_at=timezone.now(),
        )

        count = self.fetcher.fetch_new_messages(self.source)
        assert count == 1
        assert InboxMessage.objects.filter(source=self.source, message_id="conc-1").count() == 1
        assert InboxMessage.objects.filter(source=self.source, message_id="conc-2").count() == 1


class TestGetFetcherDispatch:
    def test_court_message_returns_new_fetcher(self) -> None:
        from apps.message_hub.services import get_fetcher

        fetcher = get_fetcher(SourceType.COURT_MESSAGE)
        if _HAS_MH:
            from plugins.message_hub.services.court.court_message_fetcher import CourtMessageFetcher

            assert isinstance(fetcher, CourtMessageFetcher)
