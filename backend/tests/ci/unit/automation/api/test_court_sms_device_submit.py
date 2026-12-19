"""设备通道（手机短信转发器）提交法院短信的鉴权/限流/白名单测试。

覆盖 `POST /api/v1/automation/court-sms/device`（`apps/automation/api/court_sms_api.py`）：
设备端没有用户会话、不能带 2 小时就过期的 JWT，因此这条端点的安全性完全落在
`X-Device-Key` + 发送方白名单 + 分钟级限流上；任何一处 fail-open 都等于把法院短信
入库接口裸奔在公网上。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from apps.automation.api import court_sms_api
from apps.automation.schemas import CourtSMSDeviceSubmitIn
from apps.core.exceptions import PermissionDenied


class _Req:
    """最小请求替身：只提供 headers / META / method。"""

    method = "POST"

    def __init__(self, headers: dict[str, str] | None = None, meta: dict[str, str] | None = None) -> None:
        self.headers = headers or {}
        self.META = meta or {"REMOTE_ADDR": "203.0.113.9"}


class _Sms:
    id = 42
    status = "pending"
    created_at = None


class _FakeService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def submit_sms(self, *, content: str, received_at: Any = None, **provenance: Any) -> _Sms:
        self.calls.append({"content": content, "received_at": received_at, **provenance})
        return _Sms()


@pytest.fixture(autouse=True)
def _clear_device_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """每条用例都从"什么都没配"开始，避免本机 env 串味。"""
    for key in (
        court_sms_api.DEVICE_KEY_ENV,
        court_sms_api.DEVICE_SENDER_ALLOWLIST_ENV,
        court_sms_api.DEVICE_RATE_LIMIT_ENV,
    ):
        monkeypatch.delenv(key, raising=False)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class TestDeviceKey:
    def test_rejects_when_key_configured_and_mismatched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """配了密钥就必须精确匹配（防"配置了却谁都放行"）。"""
        monkeypatch.setenv(court_sms_api.DEVICE_KEY_ENV, "correct-key")
        assert court_sms_api._device_key_ok(_Req({"X-Device-Key": "wrong-key"})) is False
        assert court_sms_api._device_key_ok(_Req({"X-Device-Key": "correct-key"})) is True

    def test_fail_closed_without_key_in_production(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """未配置密钥 + 非 DEBUG：一律拒绝（公网端点不得无鉴权）。"""
        monkeypatch.setattr(court_sms_api, "logger", court_sms_api.logger)
        from django.conf import settings as dj_settings

        monkeypatch.setattr(dj_settings, "DEBUG", False, raising=False)
        assert court_sms_api._device_key_ok(_Req({"X-Device-Key": "anything"})) is False

    def test_dev_mode_allows_without_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DEBUG 开发态放行（便于本地转发器联调）。"""
        from django.conf import settings as dj_settings

        monkeypatch.setattr(dj_settings, "DEBUG", True, raising=False)
        assert court_sms_api._device_key_ok(_Req()) is True


class TestSenderAllowlist:
    def test_empty_allowlist_allows_everything(self) -> None:
        assert court_sms_api._device_sender_allowed("") is True
        assert court_sms_api._device_sender_allowed("95588") is True

    def test_prefix_match_and_normalization(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`12368` 前缀要能命中 `+86 123 68` 这类格式化号码。"""
        monkeypatch.setenv(court_sms_api.DEVICE_SENDER_ALLOWLIST_ENV, "12368,1069")
        assert court_sms_api._device_sender_allowed("12368") is True
        assert court_sms_api._device_sender_allowed("+86 123 68") is True
        assert court_sms_api._device_sender_allowed("8612368") is True
        assert court_sms_api._device_sender_allowed("12368-1069") is True
        assert court_sms_api._device_sender_allowed("10690333") is True
        assert court_sms_api._device_sender_allowed("95588") is False
        assert court_sms_api._device_sender_allowed("") is False


class TestRateLimit:
    def test_zero_limit_disables_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(court_sms_api.DEVICE_RATE_LIMIT_ENV, "0")
        for _ in range(5):
            assert court_sms_api._device_rate_limit_ok(_Req()) is True

    def test_limit_blocks_after_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同一 IP 超过阈值后拒绝；换 IP 不受影响（限流按来源分桶）。"""
        from django.core.cache import cache

        cache.clear()
        monkeypatch.setenv(court_sms_api.DEVICE_RATE_LIMIT_ENV, "3")
        req = _Req(meta={"REMOTE_ADDR": "198.51.100.7"})
        assert [court_sms_api._device_rate_limit_ok(req) for _ in range(3)] == [True, True, True]
        assert court_sms_api._device_rate_limit_ok(req) is False
        assert court_sms_api._device_rate_limit_ok(_Req(meta={"REMOTE_ADDR": "198.51.100.8"})) is True

    def test_untrusted_peer_cannot_forge_cloudflare_header_into_new_buckets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """对端不在受信代理内时，伪造 CF-Connecting-IP 不得换桶绕过限制。"""
        from django.core.cache import cache

        cache.clear()
        monkeypatch.delenv("DJANGO_TRUSTED_PROXY_IPS", raising=False)
        monkeypatch.setenv(court_sms_api.DEVICE_RATE_LIMIT_ENV, "1")
        req_a = _Req(meta={"REMOTE_ADDR": "203.0.113.9", "HTTP_CF_CONNECTING_IP": "10.0.0.1"})
        req_b = _Req(meta={"REMOTE_ADDR": "203.0.113.9", "HTTP_CF_CONNECTING_IP": "10.0.0.2"})
        assert court_sms_api._device_rate_limit_ok(req_a) is True
        # 桶键必须落在真实对端 REMOTE_ADDR 上，伪造第二个头值不该拿到新桶
        assert court_sms_api._device_rate_limit_ok(req_b) is False

    def test_prefers_cloudflare_client_ip(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """受信隧道回环 + 显式配置头名时才按 CF-Connecting-IP 分桶（REMOTE_ADDR 恒为 127.0.0.1）。"""
        from django.core.cache import cache
        from django.test import override_settings

        cache.clear()
        monkeypatch.setenv("DJANGO_TRUSTED_PROXY_IPS", "127.0.0.1")
        monkeypatch.setenv(court_sms_api.DEVICE_RATE_LIMIT_ENV, "1")
        req_a = _Req(meta={"REMOTE_ADDR": "127.0.0.1", "HTTP_CF_CONNECTING_IP": "1.1.1.1"})
        req_b = _Req(meta={"REMOTE_ADDR": "127.0.0.1", "HTTP_CF_CONNECTING_IP": "2.2.2.2"})
        with override_settings(DJANGO_CLIENT_IP_HEADER="CF-Connecting-IP"):
            assert court_sms_api._device_rate_limit_ok(req_a) is True
            assert court_sms_api._device_rate_limit_ok(req_a) is False
            assert court_sms_api._device_rate_limit_ok(req_b) is True


class TestDeviceSubmitRoute:
    def _patch_service(self, monkeypatch: pytest.MonkeyPatch) -> _FakeService:
        service = _FakeService()
        monkeypatch.setattr(court_sms_api, "_get_court_sms_service", lambda: service)
        return service

    def test_submits_when_authorized(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(court_sms_api.DEVICE_KEY_ENV, "k")
        service = self._patch_service(monkeypatch)
        out = _run(
            court_sms_api.submit_sms_from_device(
                _Req({"X-Device-Key": "k"}),
                CourtSMSDeviceSubmitIn(content="  【人民法院】文书待签收  ", sender="12368"),
            )
        )
        assert out.success is True
        assert out.data.id == 42
        # 正文被 strip、received_at 交给服务层取当前时间；
        # 来源/号码/设备必须一起落库（历史弹窗靠它们区分法院/仲裁/测试短信）
        assert service.calls == [
            {
                "content": "【人民法院】文书待签收",
                "received_at": None,
                "source_channel": "device_forwarder",
                "sender": "12368",
                "device_mark": "",
            }
        ]

    def test_rejects_bad_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(court_sms_api.DEVICE_KEY_ENV, "k")
        service = self._patch_service(monkeypatch)
        with pytest.raises(PermissionDenied):
            _run(
                court_sms_api.submit_sms_from_device(_Req({"X-Device-Key": "bad"}), CourtSMSDeviceSubmitIn(content="x"))
            )
        assert service.calls == []

    def test_rejects_non_allowlisted_sender(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(court_sms_api.DEVICE_KEY_ENV, "k")
        monkeypatch.setenv(court_sms_api.DEVICE_SENDER_ALLOWLIST_ENV, "12368")
        service = self._patch_service(monkeypatch)
        with pytest.raises(PermissionDenied):
            _run(
                court_sms_api.submit_sms_from_device(
                    _Req({"X-Device-Key": "k"}), CourtSMSDeviceSubmitIn(content="验证码 1234", sender="95588")
                )
            )
        assert service.calls == []


class TestDeviceSchema:
    def test_rejects_blank_and_overlong_content(self) -> None:
        with pytest.raises(ValueError):
            CourtSMSDeviceSubmitIn(content="   ")
        with pytest.raises(ValueError):
            CourtSMSDeviceSubmitIn(content="x" * 4001)

    def test_parses_iso_received_at(self) -> None:
        payload = CourtSMSDeviceSubmitIn(content="x", received_at="2026-12-01T10:30:00+08:00")
        assert payload.received_at is not None and payload.received_at.tzinfo is not None
