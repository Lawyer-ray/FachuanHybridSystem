"""zxfw 下载链路稳固性修复的单测（2026-10-27 任务 313 事故）。

覆盖五项修复：
1. 直接 API 列表接口运行内重试（法院服务端对新生成送达首次请求可能超 30s）
2. 纯 API 模式直接 API 失败后懒创建浏览器，降级链路不再死路
3. 一张网 getWsListBySdbhNew 响应已不含 dt_cjsj，落库不再强制该字段
4. 任务级自重试与 SMS 级重试并发去重，避免重复创建下载任务
5. 文件 GET 专属头集（OSS V1 预签名把 Content-Type 签进去）+ OSS 403 真因提取与错误码分流
   （2026-12-08 事故，见 docs/analysis/zxfw-oss-403-2026-12-08/SUMMARY.md）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

_ZXFW_MOD = "apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin"
_COURT_DOC_SVC_MOD = "apps.automation.services.scraper.court_document_service"
_SMS_MIXIN_MOD = "apps.automation.services.sms._sms_download_mixin"


# ──────────────────────────────────────────────────────────────────────────────
# 1. 直接 API 列表接口：运行内重试
# ──────────────────────────────────────────────────────────────────────────────


def _api_response_mock(code: int = 200, data: list | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"code": code, "msg": "成功！", "data": data if data is not None else []}
    return resp


def _all_files_failing_mixin(mixin: Any, failure: str) -> Any:
    """把 mixin 摆成“列表拿到了但一个文件都没落盘”的局面（每个文件都返回同一句失败）。"""
    mixin._confirm_receipt_via_direct_api = MagicMock()
    mixin._fetch_documents_via_direct_api = MagicMock(
        return_value=[
            {"c_wsmc": "告知书", "wjlj": "https://oss/a.pdf"},
            {"c_wsmc": "传票", "wjlj": "https://oss/b.pdf"},
        ]
    )
    mixin._download_document_directly = MagicMock(return_value=(False, None, failure))
    mixin._save_documents_batch = MagicMock(return_value={})
    return mixin


class TestFetchDocumentsViaDirectApiRetry:
    def _mixin(self) -> Any:
        from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import ZxfwDirectApiMixin

        return ZxfwDirectApiMixin()

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_retry_then_success(self, mock_client_cls, mock_sleep):
        documents = [{"c_wsmc": "告知书", "wjlj": "https://oss/x.pdf"}]
        ok = _api_response_mock(data=documents)
        mock_client_cls.return_value.__enter__.return_value.post.side_effect = [
            TimeoutError("read timeout"),
            TimeoutError("read timeout"),
            ok,
        ]

        result = self._mixin()._fetch_documents_via_direct_api({"sdbh": "s", "qdbh": "q", "sdsin": "t"})

        assert result == documents
        assert mock_client_cls.return_value.__enter__.return_value.post.call_count == 3

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_all_attempts_exhausted_raises_with_detail(self, mock_client_cls, mock_sleep):
        """3 次传输层重试耗尽 → ZXFW_TRANSPORT_ERROR（可重试、可降级），detail 带原始错误。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_TRANSPORT_ERROR,
            CourtDocumentDownloadError,
        )

        mock_client_cls.return_value.__enter__.return_value.post.side_effect = TimeoutError("read timeout")

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            self._mixin()._fetch_documents_via_direct_api({"sdbh": "s", "qdbh": "q", "sdsin": "t"})

        exc = exc_info.value
        assert exc.code == ZXFW_TRANSPORT_ERROR
        assert exc.retriable is True
        assert exc.degradable is True, "网络层失败换浏览器可能换得通，值得降级"
        assert "连续 3 次" in str(exc) and "read timeout" in str(exc)
        assert mock_client_cls.return_value.__enter__.return_value.post.call_count == 3

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_business_code_error_retriable_but_not_degradable(self, mock_client_cls, mock_sleep):
        """非 401 的业务码：不消耗传输层重试，但可排队重跑、**不**降级（浏览器只会拿到同一个业务答复）。

        旧用例名 ``test_business_code_error_not_retried`` 与现语义相反（当时一刀切「不重试」），
        改名以免误导：现在的判据是 `retriable=True` + `degradable=False`。
        """
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_API_ERROR,
            CourtDocumentDownloadError,
        )

        mock_client_cls.return_value.__enter__.return_value.post.return_value = _api_response_mock(code=500, data=[])

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            self._mixin()._fetch_documents_via_direct_api({"sdbh": "s", "qdbh": "q", "sdsin": "t"})

        exc = exc_info.value
        assert exc.code == ZXFW_API_ERROR
        assert exc.retriable is True
        assert exc.degradable is False
        assert "code=500" in str(exc)
        assert mock_client_cls.return_value.__enter__.return_value.post.call_count == 1
        mock_sleep.assert_not_called()


class TestDirectApiErrorClassification:
    """直接 API 的失败形态必须一一对应到固定错误码（``errors.py`` 的码位表）。

    2026-12-03 事故：``code=401``「校验失败,对路径进行了修改」被当成可降级的传输错误，
    于是去开浏览器；浏览器没装，BrowserInstallError 把真因顶掉。这里把每种形态锁死。
    """

    def _mixin(self) -> Any:
        from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import ZxfwDirectApiMixin

        return ZxfwDirectApiMixin()

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_link_invalid_401_is_not_retriable_and_not_degradable(self, mock_client_cls, mock_sleep):
        """code=401：链接参数被服务端判死——换浏览器、排队重跑都不会好。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_LINK_INVALID,
            CourtDocumentDownloadError,
        )

        resp = _api_response_mock(code=401, data=[])
        resp.json.return_value = {"code": 401, "msg": "校验失败,对路径进行了修改", "data": None}
        mock_client_cls.return_value.__enter__.return_value.post.return_value = resp

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            self._mixin()._fetch_documents_via_direct_api({"sdbh": "s", "qdbh": "q", "sdsin": "t"})

        exc = exc_info.value
        assert exc.code == ZXFW_LINK_INVALID
        assert exc.retriable is False
        assert exc.degradable is False
        assert "链接参数可能已失效" in str(exc)
        mock_sleep.assert_not_called()

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_empty_document_list_is_retriable_not_degradable(self, mock_client_cls, mock_sleep):
        """列表为空：可能尚未生成，可稍后重试；浏览器拿的是同一个列表，降级无意义。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_NO_DOCUMENTS,
            CourtDocumentDownloadError,
        )

        mock_client_cls.return_value.__enter__.return_value.post.return_value = _api_response_mock(data=[])
        mixin = self._mixin()
        mixin._confirm_receipt_via_direct_api = MagicMock()

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            mixin._download_via_direct_api(
                "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?sdbh=s&qdbh=q&sdsin=t", MagicMock()
            )

        exc = exc_info.value
        assert exc.code == ZXFW_NO_DOCUMENTS
        assert exc.retriable is True
        assert exc.degradable is False

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_non_dict_payload_raises_api_error_not_attribute_error(self, mock_client_cls, mock_sleep):
        """响应是 list 时不得抛 AttributeError（旧实现 ``api_data.get()`` 会）。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_API_ERROR,
            CourtDocumentDownloadError,
        )

        resp = _api_response_mock()
        resp.json.return_value = [1, 2, 3]
        mock_client_cls.return_value.__enter__.return_value.post.return_value = resp

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            self._mixin()._fetch_documents_via_direct_api({"sdbh": "s", "qdbh": "q", "sdsin": "t"})

        assert exc_info.value.code == ZXFW_API_ERROR
        assert "list" in str(exc_info.value)

    @patch(f"{_ZXFW_MOD}.time.sleep")
    @patch("httpx.Client")
    def test_non_json_body_raises_api_error(self, mock_client_cls, mock_sleep):
        """网关错误页（非 JSON）：属 API 层答复，重试无益、降级无益。"""
        import json

        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_API_ERROR,
            CourtDocumentDownloadError,
        )

        resp = _api_response_mock()
        resp.json.side_effect = json.JSONDecodeError("Expecting value", "<html>", 0)
        mock_client_cls.return_value.__enter__.return_value.post.return_value = resp

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            self._mixin()._fetch_documents_via_direct_api({"sdbh": "s", "qdbh": "q", "sdsin": "t"})

        assert exc_info.value.code == ZXFW_API_ERROR
        assert exc_info.value.degradable is False

    @patch(f"{_ZXFW_MOD}.time.sleep")
    def test_all_files_failed_network_layer_is_retriable_and_degradable(self, mock_sleep):
        """网络层失败（超时/断连/5xx）：浏览器可能换得到文件，可排队重跑也可降级。"""
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_FILE_DOWNLOAD_FAILED,
            CourtDocumentDownloadError,
        )

        mixin = _all_files_failing_mixin(self._mixin(), "下载失败: ConnectTimeout")

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            mixin._download_via_direct_api(
                "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?sdbh=s&qdbh=q&sdsin=t", MagicMock()
            )

        exc = exc_info.value
        assert exc.code == ZXFW_FILE_DOWNLOAD_FAILED
        assert exc.retriable is True
        assert exc.degradable is True, "网络层失败换浏览器可能换得通，值得降级"
        assert "ConnectTimeout" in str(exc)

    @patch(f"{_ZXFW_MOD}.time.sleep")
    def test_all_files_failed_oss_access_denied_is_neither_retriable_nor_degradable(self, mock_sleep):
        """403 + SignatureDoesNotMatch：文件直链的签名/权限被服务端判死叫换浏览器、重跑都不会好。

        ``_last_file_failure_code`` 真实由 ``_download_document_directly`` 从 OSS 403 响应体里
        抽出来（谁负责抽见 ``TestDownloadDocumentDirectlyOssError``）。
        """
        from apps.automation.services.scraper.scrapers.court_document.errors import (
            ZXFW_FILE_ACCESS_DENIED,
            CourtDocumentDownloadError,
        )

        mixin = _all_files_failing_mixin(self._mixin(), "下载失败: HTTP 403 SignatureDoesNotMatch（签名不匹配）")
        mixin._last_file_failure_code = "SignatureDoesNotMatch"

        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            mixin._download_via_direct_api(
                "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?sdbh=s&qdbh=q&sdsin=t", MagicMock()
            )

        exc = exc_info.value
        assert exc.code == ZXFW_FILE_ACCESS_DENIED
        assert exc.retriable is False
        assert exc.degradable is False, "签名被拒是确定性的，换浏览器只会拿到同一个 403"
        assert "SignatureDoesNotMatch" in str(exc)
        assert exc.context["file_failure_code"] == "SignatureDoesNotMatch"

    @patch(f"{_ZXFW_MOD}.time.sleep")
    def test_partial_success_keeps_result_and_reports_failed_details(self, mock_sleep):
        """部分成功：不抛错（有文件落盘就是成功），失败摘要进 ``failed_details``。"""
        mixin = self._mixin()
        documents = [
            {"c_wsmc": "告知书", "wjlj": "https://oss/a.pdf"},
            {"c_wsmc": "传票", "wjlj": "https://oss/b.pdf"},
        ]
        mixin._confirm_receipt_via_direct_api = MagicMock()
        mixin._fetch_documents_via_direct_api = MagicMock(return_value=documents)
        mixin._download_document_directly = MagicMock(
            side_effect=[(True, "/tmp/a.pdf", None), (False, None, "timeout")]
        )
        mixin._save_documents_batch = MagicMock(return_value={})

        result = mixin._download_via_direct_api(
            "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?sdbh=s&qdbh=q&sdsin=t", MagicMock()
        )

        assert result["downloaded_count"] == 1
        assert result["failed_count"] == 1
        assert result["failed_details"] == [{"name": "传票", "error": "timeout"}]


class TestZxfwFileGetHeaders:
    """文件 GET 不能带 Content-Type：OSS V1 预签名把它签进待签串了。

    2026-12-08 实测（同一真实预签名 URL）：裸 GET 200、只加 ``Content-Type: application/json``
    就 403 ``SignatureDoesNotMatch``、带完整浏览器头但删掉 Content-Type 又回到 200。
    """

    def test_file_get_headers_have_no_content_type(self):
        from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import (
            _ZXFW_BROWSER_HEADERS,
            _ZXFW_FILE_HEADERS,
        )

        lowered = {name.lower(): value for name, value in _ZXFW_FILE_HEADERS.items()}

        assert "content-type" not in lowered, "文件 GET 带 Content-Type 会把 OSS 预签名算坏 → 403"
        # 其余浏览器头不进签名（实测带它们仍回 200），不能连坐删掉
        assert lowered["user-agent"] and lowered["referer"]
        assert set(lowered) == {name.lower() for name in _ZXFW_BROWSER_HEADERS} - {"content-type"}

    def test_list_api_headers_keep_content_type(self):
        from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import (
            _ZXFW_BROWSER_HEADERS,
        )

        lowered = {name.lower(): value for name, value in _ZXFW_BROWSER_HEADERS.items()}

        assert lowered["content-type"] == "application/json", "列表接口/签收确认是 POST JSON，必须带"


class TestDownloadDocumentDirectlyOssError:
    """403 的真因写在 OSS 响应体里（``<Code>``），只 ``raise_for_status()`` 就只剩 '403 Forbidden'。"""

    _OSS_403_BODY = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Error><Code>SignatureDoesNotMatch</Code>"
        "<Message>The request signature we calculated does not match the signature you provided.</Message>"
        "<StringToSign>GET\n\napplication/json\n1796720312\n/zxfy2-oss/wssdclxz/0000_1.pdf</StringToSign>"
        "<RequestId>0000-0000-0000-0000</RequestId>"
        "<HostId>zxfy2-oss.oss-cn-north-2-gov-1.aliyuncs.com</HostId>"
        "</Error>"
    )

    def _mixin(self) -> Any:
        from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import ZxfwDirectApiMixin

        return ZxfwDirectApiMixin()

    @patch("httpx.Client")
    def test_oss_code_surfaces_in_error_message(self, mock_client_cls, tmp_path):
        import httpx

        url = "https://oss.example.invalid/wssdclxz/0000_1.pdf"
        mock_client_cls.return_value.__enter__.return_value.get.return_value = httpx.Response(
            403, request=httpx.Request("GET", url), text=self._OSS_403_BODY
        )
        mixin = self._mixin()

        success, file_path, error = mixin._download_document_directly(
            {"c_wsmc": "告知书", "c_wjgs": "pdf", "wjlj": url}, tmp_path
        )

        assert success is False
        assert file_path is None
        assert error is not None
        assert "403" in error
        assert "SignatureDoesNotMatch" in error, "日志里必须能直接搜到 OSS 的 Code"
        assert "does not match the signature" in error, "Message 也要带上，不然只知道签名错不知错在哪"
        assert "StringToSign" not in error, "回显的待签串含签名原文，不许进错误文案"
        assert mixin._last_file_failure_code == "SignatureDoesNotMatch"


# ──────────────────────────────────────────────────────────────────────────────
# 2. 纯 API 模式懒创建浏览器（run 级集成见 test_zxfw_scraper_round8.py）
# ──────────────────────────────────────────────────────────────────────────────


class TestEnsureBrowserContext:
    def _scraper(self) -> Any:
        from apps.automation.services.scraper.scrapers.court_document.zxfw_scraper import ZxfwCourtScraper

        scraper = ZxfwCourtScraper.__new__(ZxfwCourtScraper)
        scraper.browser_service = MagicMock()
        scraper.page = None  # type: ignore[assignment]
        scraper.context = None
        return scraper

    def test_lazy_create_sets_page_and_context(self):
        scraper = self._scraper()

        created = scraper._ensure_browser_context()

        assert created is True
        scraper.browser_service.create_context.assert_called_once_with(use_anti_detection=True)
        assert scraper.page is scraper.browser_service.create_context.return_value.new_page.return_value
        assert scraper.context is scraper.browser_service.create_context.return_value

    def test_existing_page_is_noop(self):
        scraper = self._scraper()
        shared = MagicMock()
        scraper.page = shared

        created = scraper._ensure_browser_context()

        assert created is False
        scraper.browser_service.create_context.assert_not_called()
        assert scraper.page is shared

    def test_close_resets_references(self):
        scraper = self._scraper()
        scraper._ensure_browser_context()
        page, context = scraper.page, scraper.context

        scraper._close_browser_context()

        page.close.assert_called_once()
        context.close.assert_called_once()
        assert scraper.page is None
        assert scraper.context is None


# ──────────────────────────────────────────────────────────────────────────────
# 3. dt_cjsj 不再是落库必填字段
# ──────────────────────────────────────────────────────────────────────────────


def _valid_api_data(**overrides: Any) -> dict[str, Any]:
    base = {
        "c_sdbh": "sdbh-1",
        "c_stbh": "stbh-1",
        "wjlj": "https://oss/x.pdf",
        "c_wsbh": "wsbh-1",
        "c_wsmc": "告知书",
        "c_fybh": "2602",
        "c_fymc": "佛山市顺德区人民法院",
        "c_wjgs": "pdf",
    }
    base.update(overrides)
    return base


@pytest.mark.django_db
class TestCreateDocumentFromApiDataDtCjsj:
    def _service(self):
        from apps.automation.services.scraper.court_document_service import CourtDocumentService

        return CourtDocumentService()

    @patch(f"{_COURT_DOC_SVC_MOD}.CourtDocument.objects.get_or_create")
    @patch(f"{_COURT_DOC_SVC_MOD}.ScraperTask.objects.get")
    def test_missing_dt_cjsj_falls_back_to_now(self, mock_task_get, mock_goc):
        """一张网 API 响应已无 dt_cjsj（实测仅 8 字段），缺失时应回落当前时间而非拒收。"""
        mock_task_get.return_value = MagicMock()
        document = MagicMock(id=1)
        mock_goc.return_value = (document, True)

        created = self._service().create_document_from_api_data(1, _valid_api_data())

        assert created is document
        defaults = mock_goc.call_args.kwargs["defaults"]
        assert isinstance(defaults["dt_cjsj"], datetime)

    @patch(f"{_COURT_DOC_SVC_MOD}.CourtDocument.objects.get_or_create")
    @patch(f"{_COURT_DOC_SVC_MOD}.ScraperTask.objects.get")
    def test_empty_string_dt_cjsj_falls_back_to_now(self, mock_task_get, mock_goc):
        mock_task_get.return_value = MagicMock()
        mock_goc.return_value = (MagicMock(id=2), True)

        self._service().create_document_from_api_data(1, _valid_api_data(dt_cjsj=""))

        defaults = mock_goc.call_args.kwargs["defaults"]
        assert isinstance(defaults["dt_cjsj"], datetime)

    @patch(f"{_COURT_DOC_SVC_MOD}.CourtDocument.objects.get_or_create")
    @patch(f"{_COURT_DOC_SVC_MOD}.ScraperTask.objects.get")
    def test_iso_dt_cjsj_parsed(self, mock_task_get, mock_goc):
        mock_task_get.return_value = MagicMock()
        mock_goc.return_value = (MagicMock(id=3), True)

        self._service().create_document_from_api_data(1, _valid_api_data(dt_cjsj="2026-10-27T15:00:00+08:00"))

        defaults = mock_goc.call_args.kwargs["defaults"]
        assert isinstance(defaults["dt_cjsj"], datetime)
        assert defaults["dt_cjsj"].year == 2026

    @patch(f"{_COURT_DOC_SVC_MOD}.CourtDocument.objects.get_or_create")
    @patch(f"{_COURT_DOC_SVC_MOD}.ScraperTask.objects.get")
    def test_structural_field_still_required(self, mock_task_get, mock_goc):
        """结构性字段（下载链接、唯一键等）缺失仍然拒收。"""
        from apps.core.exceptions import ValidationException

        mock_task_get.return_value = MagicMock()
        data = _valid_api_data()
        del data["wjlj"]

        with pytest.raises(ValidationException, match="wjlj"):
            self._service().create_document_from_api_data(1, data)
        mock_goc.assert_not_called()


# ──────────────────────────────────────────────────────────────────────────────
# 4. 双层重试去重
# ──────────────────────────────────────────────────────────────────────────────


def _make_sms(*, status: str = "downloading", retry_count: int = 0) -> MagicMock:
    sms = MagicMock()
    sms.id = 284
    sms.status = status
    sms.retry_count = retry_count
    sms.error_message = ""
    return sms


def _make_task(*, status: str = "failed") -> MagicMock:
    task = MagicMock()
    task.id = 313
    task.pk = 313
    task.status = status
    task.error_message = "[ZXFW_ALL_METHODS_FAILED] 三条下载路径全部失败（直连 / Playwright 拦截 / 页面点击）"
    return task


class TestHandleSmsDownloadFailedRetryDedup:
    def _mixin(self) -> Any:
        from apps.automation.services.sms._sms_download_mixin import SMSDownloadMixin

        return SMSDownloadMixin()

    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.filter")
    def test_skips_when_task_back_to_pending(self, mock_filter):
        """任务级自重试已把任务翻回 PENDING 时，SMS 级不再排重试、不动短信状态。"""
        fresh = _make_task(status="pending")
        mock_filter.return_value.first.return_value = fresh
        sms = _make_sms()

        result = self._mixin()._handle_sms_download_failed(sms, _make_task())

        assert result is False
        assert sms.status == "downloading"
        sms.save.assert_not_called()

    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.filter")
    def test_skips_when_task_running(self, mock_filter):
        fresh = _make_task(status="running")
        mock_filter.return_value.first.return_value = fresh
        sms = _make_sms()

        assert self._mixin()._handle_sms_download_failed(sms, _make_task()) is False
        sms.save.assert_not_called()

    @patch("apps.core.tasking.ScheduleQueryService.create_once_schedule")
    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.filter")
    def test_terminal_failure_marks_sms_failed_with_real_reason(self, mock_filter, mock_schedule):
        """任务终态失败 → SMS 直接 FAILED，并**原样保留真因**，不再排 SMS 级重试。

        旧用例 ``test_schedules_sms_retry_on_terminal_failure`` 断言的行为已被取消：
        任务级已有 3 次指数退避，SMS 级再排 3 次 = 同一条送达最多 16 次执行；且
        ``sms.retry_count`` 与匹配熔断共用，下载重试会把匹配误判成反复失败。
        旧用例 ``test_marks_sms_failed_when_retry_exhausted`` 同时删除——它断言的
        「retry_count 用尽」分支已不存在，终态唯一，被本用例取代。
        """
        task = _make_task(status="failed")
        mock_filter.return_value.first.return_value = _make_task(status="failed")
        sms = _make_sms(retry_count=0)

        result = self._mixin()._handle_sms_download_failed(sms, task)

        assert result is False
        assert sms.status == "failed", "终态必须是 FAILED，不再经过 download_failed"
        sms.save.assert_called()
        mock_schedule.assert_not_called()
        assert sms.error_message.startswith("下载失败：")
        assert "[ZXFW_ALL_METHODS_FAILED]" in sms.error_message, "真因（含错误码）必须原样保留"
        assert str(sms.retry_count) not in sms.error_message, "不许再把真因换成重试计数文案"


class TestCreateDownloadTaskDedup:
    def _mixin(self) -> Any:
        from apps.automation.services.sms._sms_download_mixin import SMSDownloadMixin

        return SMSDownloadMixin()

    def _sms(self) -> MagicMock:
        sms = _make_sms()
        sms.download_links = ["https://zxfw.court.gov.cn/zxfw/#/index?sdbh=x&qdbh=y&sdsin=z"]
        return sms

    @patch(f"{_SMS_MIXIN_MOD}.submit_task")
    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.create")
    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.filter")
    def test_reuses_active_task_for_same_sms_and_url(self, mock_filter, mock_create, mock_submit):
        """同短信同 URL 已有活跃任务（含任务级自重试翻回 PENDING 的）时复用不新建。"""
        existing = _make_task(status="pending")
        mock_filter.return_value.order_by.return_value.first.return_value = existing

        result = self._mixin()._create_download_task(self._sms())

        assert result is existing
        mock_create.assert_not_called()
        mock_submit.assert_not_called()

    @patch(f"{_SMS_MIXIN_MOD}.submit_task", return_value="qid")
    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.create")
    @patch(f"{_SMS_MIXIN_MOD}.ScraperTask.objects.filter")
    def test_creates_new_task_when_none_active(self, mock_filter, mock_create, mock_submit):
        mock_filter.return_value.order_by.return_value.first.return_value = None
        created = _make_task(status="pending")
        mock_create.return_value = created

        result = self._mixin()._create_download_task(self._sms())

        assert result is created
        mock_create.assert_called_once()
        mock_submit.assert_called_once()
