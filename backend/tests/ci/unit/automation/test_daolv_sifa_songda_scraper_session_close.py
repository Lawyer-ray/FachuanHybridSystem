"""道律账号模式 / 湖北免账号 HTTP 分支必须确定性关闭 httpx 会话。

`_http.court_client()` 只 `return httpx.Client(...)`，既没有会话注册表也没有
atexit 兜底，关闭责任完全在调用方；同族代码（main.py 探针、_zxfw_direct_api_mixin
的 3 处）一律写成 `with court_client(...) as client`。

daolv_sifa_songda_scraper._run_account_mode 与 hbfy_scraper._run_public_mode_http_first
曾把客户端裸存进局部变量——返回、抛异常都不会显式 close，在 Django-Q 常驻 worker
里连接池只能等非确定性的解释器回收。本测试锁死「三条出口都关掉客户端」这条契约。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

_DAOLV_MODULE = "apps.automation.services.scraper.scrapers.court_document.daolv_sifa_songda_scraper"
_HBFY_MODULE = "apps.automation.services.scraper.scrapers.court_document.hbfy_scraper"


def _make_scraper(url: str = "", config: dict | None = None):
    from apps.automation.services.scraper.scrapers.court_document.hbfy_scraper import HbfyCourtScraper

    scraper = HbfyCourtScraper.__new__(HbfyCourtScraper)
    scraper.task = SimpleNamespace(url=url, config=config or {})  # type: ignore[assignment]
    scraper.debug_info = {}
    scraper.captcha_recognizer = MagicMock()
    return scraper


@contextmanager
def _real_court_clients(module: str) -> Iterator[list[httpx.Client]]:
    """把指定模块里的 court_client 换成「返回真实 httpx.Client」并记下每个实例。"""
    created: list[httpx.Client] = []

    def _factory(**kwargs):
        client = httpx.Client(**kwargs)
        created.append(client)
        return client

    with patch(f"{module}.court_client", side_effect=_factory):
        yield created


class TestAccountModeClosesSession:
    def test_success_closes_client(self):
        scraper = _make_scraper("http://dzsd.hbfy.gov.cn/sfsddz", config={"hbfy_account": "u", "hbfy_password": "p"})
        with (
            patch.object(scraper, "_prepare_download_dir", return_value=Path("/tmp")),
            patch.object(scraper, "_login_account_session"),
            patch.object(scraper, "_fetch_record_entries", return_value=[{"id": "D1", "title": "文书"}]),
            patch.object(scraper, "_download_record_document", return_value="/tmp/doc.pdf"),
            _real_court_clients(_DAOLV_MODULE) as created,
        ):
            result = scraper._run_account_mode(source_domain="dzsd.hbfy.gov.cn")

        assert result["downloaded_count"] == 1
        assert len(created) == 1
        assert created[0].is_closed is True

    def test_no_entries_raises_and_closes_client(self):
        scraper = _make_scraper("http://dzsd.hbfy.gov.cn/sfsddz", config={"hbfy_account": "u", "hbfy_password": "p"})
        with (
            patch.object(scraper, "_prepare_download_dir", return_value=Path("/tmp")),
            patch.object(scraper, "_login_account_session"),
            patch.object(scraper, "_fetch_record_entries", return_value=[]),
            _real_court_clients(_DAOLV_MODULE) as created,
        ):
            with pytest.raises(ValueError, match="未发现可查阅文书"):
                scraper._run_account_mode(source_domain="dzsd.hbfy.gov.cn")

        assert len(created) == 1
        assert created[0].is_closed is True

    def test_login_error_closes_client(self):
        scraper = _make_scraper("http://dzsd.hbfy.gov.cn/sfsddz", config={"hbfy_account": "u", "hbfy_password": "p"})
        with (
            patch.object(scraper, "_prepare_download_dir", return_value=Path("/tmp")),
            patch.object(scraper, "_login_account_session", side_effect=httpx.ConnectError("login down")),
            _real_court_clients(_DAOLV_MODULE) as created,
        ):
            with pytest.raises(httpx.ConnectError):
                scraper._run_account_mode(source_domain="dzsd.hbfy.gov.cn")

        assert len(created) == 1
        assert created[0].is_closed is True


class TestPublicModeHttpFirstClosesSession:
    def test_fallback_to_playwright_closes_client(self):
        scraper = _make_scraper("http://dzsd.hbfy.gov.cn/hb/msg=ABC123")
        with (
            patch.object(scraper, "_prepare_download_dir", return_value=Path("/tmp")),
            patch.object(scraper, "_find_public_sms_info", return_value={}),
            patch.object(scraper, "_public_need_captcha", return_value=False),
            patch.object(scraper, "_public_has_downloadable_docs", return_value=False),
            patch.object(scraper, "_find_public_sms_info_with_captcha", return_value={}),
            patch.object(scraper, "_download_public_documents", return_value=[]),
            patch.object(scraper, "_run_public_mode_playwright", return_value={"mode": "public_playwright"}),
            _real_court_clients(_HBFY_MODULE) as created,
        ):
            result = scraper._run_public_mode_http_first()

        assert result["mode"] == "public_playwright"
        assert len(created) == 1
        assert created[0].is_closed is True

    def test_list_error_closes_client(self):
        scraper = _make_scraper("http://dzsd.hbfy.gov.cn/hb/msg=ABC123")
        with (
            patch.object(scraper, "_prepare_download_dir", return_value=Path("/tmp")),
            patch.object(scraper, "_find_public_sms_info", side_effect=httpx.ConnectError("list down")),
            _real_court_clients(_HBFY_MODULE) as created,
        ):
            with pytest.raises(httpx.ConnectError):
                scraper._run_public_mode_http_first()

        assert len(created) == 1
        assert created[0].is_closed is True
