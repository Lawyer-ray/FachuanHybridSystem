"""第三波 P2-high 安全回归：URL 送达凭据/姓名/Token 日志脱敏（p2h-01-automation）。"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.core.infrastructure.logging import SensitiveDataFilter
from apps.core.security.scrub import mask_url_for_log, scrub_text

_MOD = "apps.automation.services.sms._sms_download_mixin"


# ── scrub：URL 查询凭据 + 统一 URL 日志掩码 ─────────────────────────────


class TestUrlCredentialScrub:
    @pytest.mark.parametrize(
        "param,value",
        [
            ("sdbh", "FAKE-SDBH-VALUE"),
            ("qdbh", "FAKE-QDBH-VALUE"),
            ("sdsin", "FAKE-SDSIN-VALUE"),
            ("key", "FAKE-JYSD-KEY"),
            ("msg", "FAKE-HBFY-MSG"),
            ("Signature", "FAKE-OSS-SIGNATURE"),
            ("OSSAccessKeyId", "FAKE-OSS-ACCESS-KEY"),
            ("X-Amz-Signature", "FAKE-AMZ-SIGNATURE"),
        ],
    )
    def test_scrub_text_masks_url_query_credential(self, param: str, value: str) -> None:
        url = f"https://court.example.com/path?a=1&{param}={value}&b=2"
        out = scrub_text(url)
        assert value not in out
        assert f"{param}=***" in out

    def test_oa01_delivery_query_secret_is_masked(self) -> None:
        url = "https://zxfw.court.gov.cn/zxfw/#/pagesajkj/app/wssd/index?qdbh=FAKE-Q&sdbh=FAKE-S&sdsin=FAKE-SIGN"
        out = scrub_text(url)
        assert "FAKE-Q" not in out and "FAKE-S" not in out and "FAKE-SIGN" not in out

    def test_normal_query_not_masked(self) -> None:
        url = "https://example.com/page?page=2&size=10"
        assert scrub_text(url) == url

    def test_mask_url_for_log_drops_query_fragment_and_last_segment(self) -> None:
        url = "https://jysd.10102368.com/sd?key=FAKE-JYSD-KEY#top"
        assert mask_url_for_log(url) == "https://jysd.10102368.com/"
        assert "FAKE-JYSD-KEY" not in mask_url_for_log(url)

    def test_mask_url_for_log_keeps_directory_prefix(self) -> None:
        url = "https://zxfw.court.gov.cn/zxfw/yzw/api/v1/doc?qdbh=FAKE-Q&sdbh=FAKE-S&sdsin=FAKE-SIGN"
        out = mask_url_for_log(url)
        assert out.startswith("https://zxfw.court.gov.cn/zxfw/yzw/api/v1/")
        assert "FAKE-" not in out
        assert "?" not in out

    def test_mask_url_for_log_invalid_url(self) -> None:
        assert mask_url_for_log("") == "<invalid-url>"
        assert mask_url_for_log("not-a-url") == "<invalid-url>"
        # 非法端口不让 urlparse 的 .port 抛 ValueError 打断日志脱敏
        assert mask_url_for_log("https://example.com:notaport/dir/x?key=FAKE") == "https://example.com/dir/"


# ── SensitiveDataFilter：token_preview / URL query ──────────────────────


class TestLogFilterTokenPreviewAndUrl:
    def test_token_preview_key_is_scrubbed(self) -> None:
        f = SensitiveDataFilter()
        rec = logging.LogRecord("test", logging.INFO, "", 0, "x", (), None)
        rec.token_preview = "FAKE-TOKEN-PREFIX-1234567890"
        assert f.filter(rec) is True
        assert rec.token_preview == "***"

    def test_token_preview_suffix_in_extra_dict(self) -> None:
        f = SensitiveDataFilter()
        rec = logging.LogRecord("test", logging.INFO, "", 0, "x", (), None)
        rec.history = {"token_preview": "FAKE-TOKEN-PREFIX-1234567890"}
        assert f.filter(rec) is True
        assert rec.history["token_preview"] == "***"

    def test_rendered_message_url_query_credential_masked(self) -> None:
        f = SensitiveDataFilter()
        rec = logging.LogRecord(
            "test",
            logging.INFO,
            "",
            0,
            "URL=%s",
            ("https://jysd.10102368.com/sd?key=FAKE-JYSD-KEY",),
            None,
        )
        assert f.filter(rec) is True
        assert "FAKE-JYSD-KEY" not in rec.getMessage()
        assert "key=***" in rec.getMessage()


# ── automation 日志点：不再输出姓名 / 完整 URL ───────────────────────────


class TestSmsParserLogRedaction:
    def test_extract_download_links_logs_masked_url(self, caplog: pytest.LogCaptureFixture) -> None:
        from apps.automation.services.sms.sms_parser_service import SMSParserService

        content = "请查收 https://court.example.com/sd?key=FAKE-SMS-KEY"
        service = SMSParserService()
        with caplog.at_level(logging.INFO, logger="apps.automation"):
            links = service.extract_download_links(content)
        assert len(links) == 1
        assert "FAKE-SMS-KEY" not in caplog.text
        assert "https://court.example.com/" in caplog.text

    def test_find_existing_clients_logs_no_names(self, caplog: pytest.LogCaptureFixture) -> None:
        from apps.automation.services.sms.sms_parser_service import SMSParserService

        client = SimpleNamespace(id=7, name="占位客户甲")
        client_service = MagicMock()
        client_service.get_all_clients_internal.return_value = [client]
        service = SMSParserService(
            llm_service=MagicMock(),
            client_service=client_service,
            party_matching_service=MagicMock(),
        )
        with caplog.at_level(logging.INFO, logger="apps.automation"):
            names = service._find_existing_clients_in_sms("占位客户甲的材料")
        assert names == ["占位客户甲"]
        assert "占位客户甲" not in caplog.text
        assert "client_id=7" in caplog.text


class TestPartyMatchingLogRedaction:
    def test_lawyer_names_and_client_names_not_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        from apps.automation.services.sms.matching.party_matching_service import PartyMatchingService

        client = SimpleNamespace(id=3, name="占位客户乙")
        client_service = MagicMock()
        client_service.get_all_clients_internal.return_value = [client]
        client_service.search_clients_by_name_internal.return_value = [client]
        lawyer_service = MagicMock()
        lawyer_service.get_all_lawyer_names.return_value = ["占位律师丙"]
        service = PartyMatchingService(client_service=client_service, lawyer_service=lawyer_service)

        with caplog.at_level(logging.INFO, logger="apps.automation"):
            service.find_existing_clients_in_sms(["占位客户乙"])
            service.extract_and_match_parties_from_sms(["占位客户乙"])
            service.debug_client_database(["占位客户乙"])

        for name in ("占位律师丙", "占位客户乙"):
            assert name not in caplog.text
        assert "获取到 1 个律师姓名" in caplog.text


class TestSmsDownloadMixinLogRedaction:
    @patch(f"{_MOD}.submit_task")
    @patch(f"{_MOD}.ScraperTask.objects.create")
    @patch(f"{_MOD}.ScraperTask.objects.filter")
    def test_create_download_task_logs_masked_url(
        self, mock_filter: MagicMock, mock_create: MagicMock, mock_submit: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        from apps.automation.services.sms._sms_download_mixin import SMSDownloadMixin

        mock_filter.return_value.order_by.return_value.first.return_value = None
        task = MagicMock()
        task.id = 9
        mock_create.return_value = task
        sms = MagicMock()
        sms.id = 1
        sms.case = None
        sms.content = "test"
        sms.download_links = ["https://zxfw.court.gov.cn/zxfw/#/index?qdbh=FAKE-Q&sdbh=FAKE-S&sdsin=FAKE-SIGN"]
        with (
            patch.object(SMSDownloadMixin, "_is_playwright_available", return_value=True),
            caplog.at_level(logging.INFO, logger="apps.automation"),
        ):
            SMSDownloadMixin()._create_download_task(sms)
        assert "FAKE-Q" not in caplog.text
        assert "FAKE-S" not in caplog.text
        assert "创建下载任务成功" in caplog.text


class TestAutomationAdapterLogRedaction:
    @patch("apps.automation.services.automation_service_adapter.TokenAcquisitionHistory")
    def test_exception_log_excludes_token_preview_and_error_details(self, mock_model: MagicMock) -> None:
        from apps.automation.services.automation_service_adapter import AutomationServiceAdapter
        from apps.core.exceptions import ValidationException

        mock_model.objects.create.side_effect = RuntimeError("db detail FAKE-INTERNAL-DSN")
        data = {
            "site_name": "court_zxfw",
            "account": "tester@example.com",
            "credential_id": 5,
            "status": "SUCCESS",
            "trigger_reason": "manual",
            "token_preview": "FAKE-TOKEN-PREFIX-1234567890",
        }
        adapter = AutomationServiceAdapter()
        with patch("apps.automation.services.automation_service_adapter.logger") as mock_logger:
            with pytest.raises(ValidationException) as exc_info:
                adapter.create_token_acquisition_history_internal(data)
        exc = exc_info.value
        assert exc.code == "CREATE_HISTORY_FAILED"
        extra = mock_logger.exception.call_args.kwargs["extra"]
        assert "history_data" not in extra
        assert "FAKE-TOKEN-PREFIX-1234567890" not in str(extra)
        assert "FAKE-TOKEN-PREFIX-1234567890" not in str(exc.errors)
        assert "FAKE-INTERNAL-DSN" not in str(exc.errors)
        assert "FAKE-INTERNAL-DSN" not in str(exc.message)


class TestBaseCourtScraperLogRedaction:
    def test_save_error_log_excludes_document_data_and_presigned_url(self) -> None:
        from apps.automation.services.scraper.scrapers.court_document.base_court_scraper import BaseCourtDocumentScraper

        scraper = BaseCourtDocumentScraper.__new__(BaseCourtDocumentScraper)
        scraper.task = SimpleNamespace(id=42, case=None, case_id=None)
        scraper.site_name = "court_document"
        scraper.debug_info = {}
        svc = MagicMock()
        svc.create_document_from_api_data.side_effect = RuntimeError("save failed")
        scraper._document_service = svc
        document_data = {
            "c_wsmc": "占位文书标题",
            "wjlj": "https://oss.example.com/doc.pdf?OSSAccessKeyId=FAKE-AK&Expires=1&Signature=FAKE-SIG",
        }
        with patch("apps.automation.services.scraper.scrapers.court_document.base_court_scraper.logger") as mock_logger:
            assert scraper._save_document_to_db(document_data, (True, "/x.pdf", None)) is None
        extra = mock_logger.exception.call_args.kwargs["extra"]
        assert "document_data" not in extra
        assert "download_result" not in extra
        assert extra["error_type"] == "RuntimeError"
        assert "FAKE-SIG" not in str(extra)
        assert "占位文书标题" not in str(extra)
