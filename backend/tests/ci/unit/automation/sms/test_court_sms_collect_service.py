"""手机号后四位代收（短信 + 后四位 → 核验 → 取文书 → CourtSMS）测试。

为什么一条条钉住：
1. **后四位是唯一的人工输入**：格式不对要在调法院接口之前就拒掉（4 位数字/字母），
   否则白跑一趟法院、还把「格式问题」伪装成「核验失败」；
2. **核验失败必须原样报出来**：IdentityVerificationError 要冒到任务层，让前端能说
   「后四位不对」，而不是被包成一句「系统错误」；
3. **链接参数缺一个就取不到文书**：短信被截断（长短信拆两条）是常态，要报得清楚；
4. **幂等靠 sdbh**：同一条短信点两次、或收件箱通道已导过同一条送达，都不能重复归档；
5. 取回文书后要按**材料**落库（跳过下载阶段），来源记 court_collect。
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

import pytest
from django.utils import timezone

from apps.automation.models import CourtSMS, CourtSMSSource, CourtSMSStatus
from apps.automation.services.sms.collect.capability import CollectMode
from apps.automation.services.sms.collect.service import (
    CourtSmsCollectService,
    _delivery_key,
    _extract_court,
    _first_zxfw_link,
)
from apps.automation.services.sms.collect.zxfw_api import DocumentRef, IdentityVerificationError
from apps.core.exceptions import ValidationException

SMS = (
    "【某某区人民法院】张三你好，请查收（2026）粤0000民初1号案件中你的送达文书。点击链接查阅："  # privacy-allow：测试夹具（虚构案号）
    "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index"
    "?qdbh=q-1&sdbh=s-1&sdsin=sig-1 。您也可以登录https://zxfw.court.gov.cn/ 查看详情。"  # privacy-allow：测试夹具
)

DIGITS = "0615"


# ── 夹具 ────────────────────────────────────────────────────────────────


class _FakeParser:
    def __init__(self, links: list[str]) -> None:
        self._links = links

    def parse(self, _content: str) -> Any:
        return SimpleNamespace(download_links=self._links)


class _FakeSmsService:
    """只落一条最小 CourtSMS 行：幂等靠 delivery_event_id，必须有真行才验得出来。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def submit_sms(self, **kwargs: Any) -> CourtSMS:
        self.calls.append(kwargs)
        return CourtSMS.objects.create(
            content=kwargs["content"],
            received_at=timezone.now(),
            status=CourtSMSStatus.PENDING,
        )


def _service(*, links: list[str] | None = None, sms_service: Any = None) -> CourtSmsCollectService:
    return CourtSmsCollectService(
        sms_service=sms_service or _FakeSmsService(),
        parser=_FakeParser(links if links is not None else _links_in(SMS)),
    )


def _links_in(content: str) -> list[str]:
    """取正文里的链接（短信里 URL 常常黏在中文后面，按空白切是取不到的）。"""
    return [link.rstrip("，。") for link in re.findall(r"https?://\S+", content)]


def _patch_api(monkeypatch: pytest.MonkeyPatch, *, needs: bool = True, documents: Any = None) -> dict[str, Any]:
    """把三步接口换成桩，返回调用记录（谁被调了、传了什么）。"""
    calls: dict[str, Any] = {"identity": [], "documents": 0, "download": []}

    def _needs_identity(_key: Any) -> bool:
        calls["needs"] = True
        return needs

    def _check_identity(_key: Any, digits: str) -> None:
        calls["identity"].append(digits)

    def _fetch_documents(_key: Any) -> list[DocumentRef]:
        calls["documents"] += 1
        if documents is not None:
            return documents
        return [
            DocumentRef(filename="传票.pdf", url="https://example.invalid/a.pdf", content_type="application/pdf"),
            DocumentRef(filename="举证通知书.pdf", url="https://example.invalid/b.pdf", content_type="application/pdf"),
        ]

    def _download(url: str) -> bytes:
        calls["download"].append(url)
        return b"%PDF-1.4"

    monkeypatch.setattr("apps.automation.services.sms.collect.service.needs_identity", _needs_identity)
    monkeypatch.setattr("apps.automation.services.sms.collect.service.check_identity", _check_identity)
    monkeypatch.setattr("apps.automation.services.sms.collect.service.fetch_documents", _fetch_documents)
    monkeypatch.setattr("apps.automation.services.sms.collect.service.download_document", _download)
    return calls


# ── 纯函数 ──────────────────────────────────────────────────────────────


class TestPureHelpers:
    def test_extract_court_takes_bracket_head(self) -> None:
        assert _extract_court(SMS) == "某某区人民法院"

    def test_extract_court_empty_when_missing(self) -> None:
        assert _extract_court("没有抬头的短信") == ""

    def test_first_zxfw_link_ignores_other_platforms(self) -> None:
        links = ["https://jysd.10102368.com/sd?key=abc", "https://example.com/x"]
        assert _first_zxfw_link(links) is None

    def test_delivery_key_requires_three_params(self) -> None:
        """长短信被拆成两条的常见后果：sdsin 丢了，要报清楚缺哪个。"""
        with pytest.raises(ValidationException) as exc:
            _delivery_key("https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?qdbh=q-1&sdbh=s-1")
        assert "sdsin" in str(exc.value)

    def test_delivery_key_parses_fragment_query(self) -> None:
        key = _delivery_key(_links_in(SMS)[0])
        assert (key.sdbh, key.qdbh, key.sdsin) == ("s-1", "q-1", "sig-1")


# ── 入参校验 ────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestInputValidation:
    def test_empty_content_is_rejected(self) -> None:
        with pytest.raises(ValidationException):
            _service().collect("   ", DIGITS)

    def test_digits_must_be_four(self) -> None:
        with pytest.raises(ValidationException) as exc:
            _service().collect(SMS, "061")
        assert "后四位" in str(exc.value)

    def test_link_without_zxfw_is_rejected_with_hint(self) -> None:
        """只需要提交、不需要核验的短信（jysd/广西）不该走这条路。"""
        service = _service(links=["https://jysd.10102368.com/sd?key=abc"])
        with pytest.raises(ValidationException) as exc:
            service.collect("【某某法院】https://jysd.10102368.com/sd?key=abc", DIGITS)
        assert "没有一张网送达链接" in str(exc.value)


# ── 主流程（API 直连） ──────────────────────────────────────────────────


@pytest.mark.django_db
class TestCollectViaApi:
    def test_happy_path_checks_then_stores_documents(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sms_service = _FakeSmsService()
        service = _service(sms_service=sms_service)
        calls = _patch_api(monkeypatch)

        outcome = service.collect(SMS, DIGITS, mode=CollectMode.API)

        assert calls["identity"] == [DIGITS]
        assert calls["documents"] == 1
        assert len(calls["download"]) == 2
        assert len(outcome.imported) == 1
        call = sms_service.calls[0]
        assert call["content"] == SMS
        assert call["source_channel"] == CourtSMSSource.COURT_COLLECT
        assert call["materials_label"] == "送达文书"
        assert call["sender"] == "某某区人民法院"
        assert [upload.name for upload in call["materials"]] == ["传票.pdf", "举证通知书.pdf"]
        # 去重键写回记录（下次据此跳过；收件箱通道用同一个 sdbh）
        assert CourtSMS.objects.get(pk=outcome.imported[0].sms_id).delivery_event_id == "s-1"

    def test_skips_identity_check_when_switch_is_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """法院那边关了核验开关时不要硬核验（会拿到「核验失败」把自己堵死）。"""
        service = _service()
        calls = _patch_api(monkeypatch, needs=False)

        service.collect(SMS, DIGITS, mode=CollectMode.API)

        assert calls["identity"] == []
        assert calls["documents"] == 1

    def test_wrong_digits_surface_as_identity_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service = _service()
        _patch_api(monkeypatch)

        def _reject(_key: Any, _digits: str) -> None:
            raise IdentityVerificationError()

        monkeypatch.setattr("apps.automation.services.sms.collect.service.check_identity", _reject)

        with pytest.raises(IdentityVerificationError) as exc:
            service.collect(SMS, "9999", mode=CollectMode.API)
        assert "后四位" in str(exc.value)

    def test_second_run_is_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sms_service = _FakeSmsService()
        service = _service(sms_service=sms_service)
        _patch_api(monkeypatch)

        service.collect(SMS, DIGITS, mode=CollectMode.API)
        second = service.collect(SMS, DIGITS, mode=CollectMode.API)

        assert second.imported == []
        assert second.skipped and "已经收过" in second.skipped[0]
        assert len(sms_service.calls) == 1

    def test_already_imported_by_inbox_channel_is_skipped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """收件箱通道把同一条送达导入过（同一个 sdbh）时不能再收一遍。"""
        CourtSMS.objects.create(
            content="[来自收件箱] 同一份送达",
            received_at=timezone.now(),
            status=CourtSMSStatus.COMPLETED,
            delivery_event_id="s-1",
            source_channel=CourtSMSSource.INBOX,
        )
        sms_service = _FakeSmsService()
        service = _service(sms_service=sms_service)
        calls = _patch_api(monkeypatch)

        outcome = service.collect(SMS, DIGITS, mode=CollectMode.API)

        assert outcome.imported == []
        assert sms_service.calls == []
        assert calls["documents"] == 0

    def test_delivery_without_documents_is_skipped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sms_service = _FakeSmsService()
        service = _service(sms_service=sms_service)
        _patch_api(monkeypatch, documents=[])

        outcome = service.collect(SMS, DIGITS, mode=CollectMode.API)

        assert outcome.imported == []
        assert outcome.skipped and "没有可取的文书" in outcome.skipped[0]
        assert sms_service.calls == []


# ── 主流程（浏览器兜底） ────────────────────────────────────────────────


@pytest.mark.django_db
class TestCollectViaBrowser:
    def test_browser_mode_does_not_touch_direct_api(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """没插件的机型只能起浏览器：直连接口的两个函数一个都不该被调到。"""
        sms_service = _FakeSmsService()
        service = _service(sms_service=sms_service)
        calls = _patch_api(monkeypatch)
        browser_calls: list[tuple[str, str]] = []

        def _browser_fetch(key: Any, digits: str) -> list[DocumentRef]:
            browser_calls.append((key.sdbh, digits))
            return [
                DocumentRef(filename="裁定书.pdf", url="https://example.invalid/c.pdf", content_type="application/pdf")
            ]

        monkeypatch.setattr("apps.automation.services.sms.collect.browser.fetch_documents_via_browser", _browser_fetch)

        outcome = service.collect(SMS, DIGITS, mode=CollectMode.BROWSER)

        assert browser_calls == [("s-1", DIGITS)]
        assert calls["identity"] == []
        assert calls["documents"] == 0
        assert [upload.name for upload in sms_service.calls[0]["materials"]] == ["裁定书.pdf"]
        assert len(outcome.imported) == 1
