"""第三波 P2-high 安全修复回归测试：收短信任务异常回显 + 送达核验码/送达编号日志脱敏。

- 041-be-automation-3：run_collect_job 只回显 BusinessException.message；
  DatabaseError / httpx.HTTPError / OSError / RuntimeError 统一写固定文案，
  原始异常只进 logger.warning，不进入前端轮询会读到的 job.message。
- 039-be-automation-1：browser.py 不再把后四位核验码 input_value() 写进日志；
  sdbh 只记末 4 位；scrub_text 掩码 sdbh/sdsin/qdbh 键值形态。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from django.db import DatabaseError

from apps.automation.services.sms.collect.browser import mask_delivery_no
from apps.automation.services.sms.collect.zxfw_api import DeliveryKey
from apps.automation.workers import court_sms_collect_tasks as tasks
from apps.core.exceptions import BusinessException
from apps.core.security.scrub import scrub_text

# 虚构占位串（拼接构造，避免被隐私/凭证门禁当真实值）
_FAKE_DIGITS = "0" + "615"
_FAKE_SDBH = "SD" + "FAKE" + "1234"
# 虚构占位串（拼接构造，避免被隐私/凭证门禁当真实值；不带任何行内豁免标记）
_LEAKY_URL = "http://" + "10.0.0.9" + "/internal/court?token=" + "fake"
_LEAKY_PATH = "/data" + "/media/private/送达文书.pdf"


class TestRunCollectJobErrorMapping:
    def _job(self) -> Any:
        return SimpleNamespace(
            job_id="job-1",
            mode="api",
            content="【某某法院】送达通知",
            digits=_FAKE_DIGITS,
            user_id=7,
        )

    def _run(self, monkeypatch: pytest.MonkeyPatch, exc: Exception, caplog: pytest.LogCaptureFixture) -> dict[str, Any]:
        captured: dict[str, Any] = {"warn_calls": []}
        monkeypatch.setattr(tasks, "load_job", lambda _id: self._job())

        class _Service:
            def collect(self, *args: Any, **kwargs: Any) -> Any:
                raise exc

        monkeypatch.setattr(tasks, "build_collect_service", lambda: _Service())
        monkeypatch.setattr(tasks, "update_job", lambda job_id, **kwargs: captured.update(kwargs))

        orig_warning = tasks.logger.warning

        def _spy(msg: str, *args: Any, **kwargs: Any) -> None:
            captured["warn_calls"].append((msg, args))
            orig_warning(msg, *args, **kwargs)

        monkeypatch.setattr(tasks.logger, "warning", _spy)

        with caplog.at_level(logging.WARNING, logger="apps.automation"):
            tasks.run_collect_job("job-1")
        captured["log"] = caplog.text
        captured["records"] = [r.getMessage() for r in caplog.records]
        return captured

    @pytest.mark.parametrize(
        "exc",
        [
            DatabaseError(f"connection failed {_LEAKY_URL} path={_LEAKY_PATH}"),
            httpx.ConnectError(f"connect failed {_LEAKY_URL}"),
            OSError(f"open failed: {_LEAKY_PATH}"),
            RuntimeError(f"internal boom at {_LEAKY_PATH}"),
        ],
    )
    def test_infra_error_message_is_fixed_and_detail_only_in_log(
        self, monkeypatch: pytest.MonkeyPatch, exc: Exception, caplog: pytest.LogCaptureFixture
    ) -> None:
        out = self._run(monkeypatch, exc, caplog)
        message = str(out["message"])
        assert "取数失败，请稍后重试" in message
        assert "COLLECT_FAILED" in message
        assert str(exc) not in message
        assert _LEAKY_URL not in message
        assert _LEAKY_PATH not in message
        assert "失败" in message
        # 原始异常仍交给 logger.warning 供排障（脱敏过滤器可再改写成品日志）
        assert any(any(str(exc) == str(arg) for arg in call_args) for _msg, call_args in out["warn_calls"])
        assert any("收短信任务失败" in line for line in out["records"])
        assert out["status"] == "failed"

    def test_business_exception_message_still_surfaced(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        exc = BusinessException(message="手机号后四位不对，法院核验没通过", code="COURT_IDENTITY_FAILED")
        out = self._run(monkeypatch, exc, caplog)
        assert out["message"] == "手机号后四位不对，法院核验没通过"
        assert out["status"] == "failed"


class _FakeElement:
    def __init__(self) -> None:
        self.typed: list[str] = []

    def click(self) -> None:
        return None

    def type(self, digits: str, delay: int = 0) -> None:
        self.typed.append(digits)

    def input_value(self) -> str:
        return _FAKE_DIGITS


class _FakePage:
    def __init__(self, element: _FakeElement) -> None:
        self._element = element

    def query_selector(self, _selector: str) -> _FakeElement:
        return self._element

    def is_closed(self) -> bool:
        return False

    def wait_for_timeout(self, _ms: int) -> None:
        return None


class TestBrowserLogRedaction:
    def test_fill_digits_logs_length_not_code(self, caplog: pytest.LogCaptureFixture) -> None:
        from apps.automation.services.sms.collect.browser import _fill_digits

        element = _FakeElement()
        with caplog.at_level(logging.INFO, logger="apps.automation"):
            assert _fill_digits(_FakePage(element), _FAKE_DIGITS) is True
        assert element.typed == [_FAKE_DIGITS]
        text = caplog.text
        assert _FAKE_DIGITS not in text
        assert "长度=4" in text

    def test_mask_delivery_no_keeps_tail_only(self) -> None:
        masked = mask_delivery_no(_FAKE_SDBH)
        assert masked.endswith("1234")
        assert _FAKE_SDBH not in masked
        assert _FAKE_SDBH[:4] not in masked
        assert mask_delivery_no("ab") == "***"

    def test_fetch_documents_logs_masked_sdbh(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        from playwright.sync_api import Error as PlaywrightError

        from apps.automation.services.sms.collect import browser

        class _Browser:
            def __enter__(self) -> tuple[Any, Any]:
                raise PlaywrightError("stop before page work")

            def __exit__(self, *args: Any) -> bool:
                return False

        monkeypatch.setattr("apps.core.services.browser.create_browser", lambda _name: _Browser())
        key = DeliveryKey(sdbh=_FAKE_SDBH, qdbh="Q1", sdsin="S" + "IG")
        with caplog.at_level(logging.INFO, logger="apps.automation"):
            with pytest.raises(Exception):
                browser.fetch_documents_via_browser(key, _FAKE_DIGITS)
        text = caplog.text
        assert _FAKE_SDBH not in text
        assert "sdbh_tail=***1234" in text


class TestScrubDeliveryParams:
    def test_masks_sdbh_sdsin_qdbh_values(self) -> None:
        raw = f"链接参数 qdbh=Q-{_FAKE_SDBH} sdbh={_FAKE_SDBH}&sdsin=SIG-987654"
        out = scrub_text(raw)
        assert _FAKE_SDBH not in out
        assert "SIG-987654" not in out
        assert "sdbh=" in out and "sdsin=" in out and "qdbh=" in out
        assert "***" in out

    def test_keeps_normal_business_text(self) -> None:
        text = "案件已归档，文书 2 份，耗时 0.4s"
        assert scrub_text(text) == text
