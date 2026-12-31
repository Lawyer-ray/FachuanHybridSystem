"""`POST /court-sms`（用户通道）的两条契约。

1. **P05-05 复核证据**：审计报告断言它是「本 app 唯一无鉴权的写端点」。实际：`automation`
   整个 router 在 `apiSystem/apiSystem/api.py` 里以 `auth=JWTOrSessionAuth()` 挂载，
   端点自身没有 `auth=None`——匿名请求在进入视图前就被 401。
2. **无插件机型必须给后四位**：没有 `backend/plugins` 的机器只能开浏览器进法院送达页，
   而那张页要先过身份核验；缺后四位就提交，用户只会等到一句「核验失败」。所以门禁
   必须在入口就拦（有插件的机型走 HTTP 直连，行为不变）。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import patch

import pytest

from apps.automation.api import court_sms_api
from apps.automation.schemas import CourtSMSSubmitIn
from apps.core.exceptions import ValidationException


@pytest.mark.django_db
def test_submit_sms_rejects_anonymous_request(client: Any) -> None:
    with patch("apps.core.dependencies.automation_sms_entry.build_court_sms_service_ctx") as mock_build:
        response = client.post(
            "/api/v1/automation/court-sms",
            data=json.dumps({"content": "【法院】匿名提交测试"}),
            content_type="application/json",
        )

    assert response.status_code == 401
    assert mock_build.call_count == 0


class _Sms:
    id = 42
    status = "pending"
    created_at = None


class _FakeService:
    """最小服务替身：只记录 submit_sms 收到的参数（不落库、不排队）。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def submit_sms(self, *, content: str, received_at: Any = None, **options: Any) -> _Sms:
        self.calls.append({"content": content, "received_at": received_at, **options})
        return _Sms()


#: 一张网送达短信：链接必须带 sdbh/qdbh/sdsin，参数值是虚构的  # privacy-allow：测试夹具
_ZXFW_SMS = (
    "【某某法院】您的文书已送达，请点击 "
    "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?qdbh=q-1&sdbh=s-1&sdsin=sig-1 查看。"
)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _patch_gate(monkeypatch: pytest.MonkeyPatch, *, plugins: bool) -> _FakeService:
    """装配「本机有没有私有插件」+ 不碰库的服务替身。"""
    service = _FakeService()
    monkeypatch.setattr(court_sms_api, "_get_court_sms_service", lambda: service)
    # 视图在函数内才 import `plugins_available`，所以打在 capability 模块上才生效
    monkeypatch.setattr("apps.automation.services.sms.collect.capability.plugins_available", lambda: plugins)
    return service


class TestZxfwDigitsGate:
    """无插件机型提交一张网链接必须先给后四位；有插件保持旧行为。"""

    def test_requires_digits_without_plugins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service = _patch_gate(monkeypatch, plugins=False)
        with pytest.raises(ValidationException) as exc_info:
            _run(court_sms_api.submit_sms(None, CourtSMSSubmitIn(content=_ZXFW_SMS)))  # type: ignore[call-arg]
        assert exc_info.value.code == "COURT_DIGITS_REQUIRED"
        assert exc_info.value.errors == {"digits": "必填"}
        assert service.calls == []

    def test_digits_forwarded_as_process_options(self, monkeypatch: pytest.MonkeyPatch) -> None:
        service = _patch_gate(monkeypatch, plugins=False)
        out = _run(court_sms_api.submit_sms(None, CourtSMSSubmitIn(content=_ZXFW_SMS, digits=" 0 6 1 5 ")))  # type: ignore[call-arg]
        assert out.success is True
        assert service.calls == [
            {
                "content": _ZXFW_SMS,
                "received_at": None,
                "process_options": {"zxfw_phone_tail4": "0615"},
                "created_by": None,
            }
        ]

    def test_plugins_keep_old_behaviour_without_digits(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """有插件的机型走 HTTP 直连，不填后四位也不该被拦。"""
        service = _patch_gate(monkeypatch, plugins=True)
        _run(court_sms_api.submit_sms(None, CourtSMSSubmitIn(content=_ZXFW_SMS)))  # type: ignore[call-arg]
        assert service.calls == [
            {"content": _ZXFW_SMS, "received_at": None, "process_options": None, "created_by": None}
        ]

    def test_device_forwarder_via_jwt_passes_provenance_and_skips_digits_gate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """原生 Android 经 JWT 通道上报：透传 sender/device/source_channel，且缺后四位不阻断入库。"""
        service = _patch_gate(monkeypatch, plugins=False)
        out = _run(
            court_sms_api.submit_sms(
                None,
                CourtSMSSubmitIn(
                    content=_ZXFW_SMS,
                    sender="12368",
                    device="Redmi-Note-13-Pro+",
                    source_channel="device_forwarder",
                ),
            )  # type: ignore[call-arg]
        )
        assert out.success is True
        assert service.calls == [
            {
                "content": _ZXFW_SMS,
                "received_at": None,
                "process_options": None,
                "created_by": None,
                "source_channel": "device_forwarder",
                "sender": "12368",
                "device_mark": "Redmi-Note-13-Pro+",
            }
        ]

    def test_rejects_unsupported_source_channel(self) -> None:
        """只允许 court_sms / device_forwarder，防止伪造 inbox 等内部通道。"""
        with pytest.raises(ValueError, match="不支持的来源通道"):
            CourtSMSSubmitIn(content=_ZXFW_SMS, source_channel="inbox")
