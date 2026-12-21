"""一张网高速对接（纯 HTTP 登录 / token_refresh 保活 / Keep-Alive 并发 / 增量游标 / 轻量探测）单测。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from django.utils import timezone

try:
    from plugins import has_message_hub_plugin

    _HAS_MH = has_message_hub_plugin()
except ImportError:
    _HAS_MH = False

pytestmark = pytest.mark.skipif(not _HAS_MH, reason="message_hub plugin not installed")

if _HAS_MH:
    from plugins.message_hub.services.court.court_all_fetcher import CourtAllFetcher
    from plugins.message_hub.services.court.court_fetcher import _should_stop_sdfw_paging
    from plugins.message_hub.services.court.court_message_fetcher import _resolve_effective_since_date
    from plugins.message_hub.services.court.court_schedule_fetcher import _find_case_id_prefetched
    from plugins.message_hub.services.court.court_session import (
        acquire_token_for_account,
        aprobe_court_changes,
        get_token_status_for_account,
        is_token_expired_response,
        token_cache_key,
    )


class TestCourtSessionHelpers:
    def test_token_cache_key_uses_stable_court_namespace(self) -> None:
        k1 = token_cache_key("acct_alpha")
        k2 = token_cache_key("acct_beta")
        assert k1.startswith("court_zxfw:token:")
        assert k1 != k2

    @pytest.mark.parametrize(
        ("status", "body", "expected"),
        [
            (401, None, True),
            (200, {"code": 401, "message": "未认证"}, True),
            (200, {"gw_code": 401, "message": "登录信息过期，请重新登录"}, True),
            (200, {"code": 500, "msg": "登录信息过期"}, True),
            (200, {"code": 200, "data": {}}, False),
        ],
    )
    def test_is_token_expired_response(self, status: int, body: dict[str, Any] | None, expected: bool) -> None:
        assert is_token_expired_response(status, body) is expected

    def test_acquire_token_prefers_http_login_without_playwright(self) -> None:
        with (
            patch(
                "plugins.message_hub.services.court.court_session._read_cached_token_with_meta",
                return_value=(None, {}),
            ),
            patch("plugins.message_hub.services.court.court_session.cache") as mock_cache,
            patch(
                "plugins.message_hub.services.court.court_session._http_login_direct",
                return_value="http-fast-token",
            ) as mock_http,
            patch(
                "plugins.message_hub.services.court.court_session._playwright_login_fallback",
            ) as mock_pw,
            patch("plugins.message_hub.services.court.court_session._store_token") as mock_store,
        ):
            mock_cache.add.return_value = True
            token = acquire_token_for_account("acc-1", "pass-1")

        assert token == "http-fast-token"
        mock_http.assert_called_once_with("acc-1", "pass-1")
        mock_pw.assert_not_called()
        mock_store.assert_called_once()
        assert mock_store.call_args.kwargs["method"] == "http_login"

    def test_acquire_token_refreshes_near_expiry_without_relogin(self) -> None:
        soon_exp = (timezone.now() + timedelta(minutes=2)).isoformat()
        with (
            patch(
                "plugins.message_hub.services.court.court_session._read_cached_token_with_meta",
                return_value=("old-tok", {"expires_at": soon_exp, "method": "http_login"}),
            ),
            patch(
                "plugins.message_hub.services.court.court_session._try_refresh_token_sync",
                return_value="refreshed-tok",
            ) as mock_refresh,
            patch("plugins.message_hub.services.court.court_session._http_login_direct") as mock_http,
            patch("plugins.message_hub.services.court.court_session._store_token") as mock_store,
        ):
            token = acquire_token_for_account("acc-2", "pass-2")

        assert token == "refreshed-tok"
        mock_refresh.assert_called_once()
        mock_http.assert_not_called()
        mock_store.assert_called_once()
        assert mock_store.call_args.kwargs["method"] == "token_refresh"

    def test_get_token_status_zero_network(self) -> None:
        future_exp = (timezone.now() + timedelta(minutes=15)).isoformat()
        with patch(
            "plugins.message_hub.services.court.court_session._read_cached_token_with_meta",
            return_value=("live-tok", {"expires_at": future_exp, "method": "token_refresh"}),
        ):
            status = get_token_status_for_account("acc-3")

        assert status["alive"] is True
        assert 800 <= status["remaining_seconds"] <= 910
        assert status["method"] == "token_refresh"

    def test_aprobe_court_changes_detects_delta(self) -> None:
        mock_client = MagicMock()
        resp_count = MagicMock(status_code=200)
        resp_count.json.return_value = {"code": 200, "data": {"messageCount": 5, "dbCount": 1}}
        resp_sdfw = MagicMock(status_code=200)
        resp_sdfw.json.return_value = {
            "code": 200,
            "data": {"total": 103, "data": [{"sdbh": "SD-NEW-1"}]},
        }
        mock_client.post = AsyncMock(side_effect=[resp_count, resp_sdfw])

        with patch(
            "plugins.message_hub.services.court.court_session.acquire_token_for_account",
            return_value="warm-tok",
        ):
            res = asyncio.run(
                aprobe_court_changes(
                    account="acc-probe",
                    password="placeholder",  # pragma: allowlist secret
                    last_probe={"top_sdbh": "SD-OLD-0", "sdfw_total": 102, "message_count": 5, "db_count": 1},
                    client=mock_client,
                )
            )

        assert res["has_changes"] is True
        assert res["snapshot"]["top_sdbh"] == "SD-NEW-1"
        assert res["snapshot"]["sdfw_total"] == 103


class TestIncrementalCursorsAndPrefetch:
    def test_sdfw_stops_on_watermark_even_when_window_days_none(self) -> None:
        now = timezone.now()
        records = [
            {"sdbh": "SD-10", "fssj": "2026-12-20 10:00:00"},
            {"sdbh": "SD-09", "fssj": "2026-12-19 10:00:00"},
        ]
        stop, reason = _should_stop_sdfw_paging(
            records=records,
            since=now - timedelta(days=365),
            window_days=None,
            page_new_count=0,
            watermark_sdbh="SD-10",
            all_existing_on_page=True,
            has_prior_sync=True,
        )
        assert stop is True
        assert "水位" in reason

    def test_znxx_narrows_since_date_from_sync_cursor(self) -> None:
        src = MagicMock()
        src.sync_cursor = {"court_znxx": {"last_date": "2026-12-20"}}
        old_since = timezone.now() - timedelta(days=300)

        effective = _resolve_effective_since_date(src, old_since, window_days=None)
        assert effective == "2026-12-18"

    def test_schedule_prefetched_case_matching(self) -> None:
        case_by_ah = {"TEST-CASE-001": 101}
        party_cases = {"张某": {202, 203}, "李某": {203}}

        assert _find_case_id_prefetched({"ah": "TEST-CASE-001"}, case_by_ah, party_cases) == (101, "exact")
        assert _find_case_id_prefetched(
            {"ah": "", "rcbt": "张某与李某纠纷一案"},
            case_by_ah,
            party_cases,
        ) == (203, "party")
        assert _find_case_id_prefetched({"ah": "", "rcbt": "无匹配标题"}, case_by_ah, party_cases) == (None, "none")


class TestCourtAllFetcherConcurrentPipeline:
    def test_native_pipeline_shares_token_runs_concurrently_and_publishes_sse(self) -> None:
        src = MagicMock()
        src.display_name = "并发测试一张网"
        src.credential.pk = 99
        src.sync_cursor = {}
        src.consecutive_failures = 0

        fetcher = CourtAllFetcher()
        seen_tokens: list[str] = []

        def _fake_inbox(s: Any, **kw: Any) -> int:
            seen_tokens.append(kw["token"])
            kw["cursor_out"]["court_sdfw"] = {"latest_sdbh": "SD-99"}
            return 2

        def _fake_msg(s: Any, **kw: Any) -> int:
            seen_tokens.append(kw["token"])
            kw["cursor_out"]["court_znxx"] = {"last_date": "2026-12-21"}
            return 1

        def _fake_sched(s: Any, **kw: Any) -> int:
            seen_tokens.append(kw["token"])
            kw["cursor_out"]["court_zhrl"] = {"total": 5}
            return 0

        with (
            patch(
                "plugins.message_hub.services.court.court_all_fetcher.acquire_court_token",
                return_value="shared-hot-token",
            ) as mock_tok,
            patch.object(fetcher._inbox, "fetch_new_messages", side_effect=_fake_inbox),
            patch.object(fetcher._message, "fetch_new_messages", side_effect=_fake_msg),
            patch.object(fetcher._schedule, "fetch_new_messages", side_effect=_fake_sched),
            patch("plugins.message_hub.services.court.court_all_fetcher.publish_inbox_event") as mock_pub,
            patch("plugins.message_hub.services.court.court_all_fetcher.close_old_connections"),
        ):
            total = fetcher.fetch_new_messages(src, window_days=7)

        assert total == 3
        mock_tok.assert_called_once()
        assert seen_tokens == ["shared-hot-token", "shared-hot-token", "shared-hot-token"]
        assert src.sync_cursor["court_sdfw"]["latest_sdbh"] == "SD-99"
        assert src.sync_cursor["court_znxx"]["last_date"] == "2026-12-21"
        assert src.sync_cursor["court_zhrl"]["total"] == 5
        assert src.last_sync_new_count == 3
        mock_pub.assert_called_once()
        assert mock_pub.call_args.args[1] == "new_messages"
