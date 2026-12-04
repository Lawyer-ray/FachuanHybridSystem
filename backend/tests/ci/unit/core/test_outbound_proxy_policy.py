"""apps/core/config/outbound_proxy.py：出站代理健康闸门的单元测试。

不起网络：活代理用 127.0.0.1:0 上真实 bind 的监听 socket 模拟，死代理用一个刚被
释放的本地端口（连过去必然 ConnectionRefused）。
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator

import pytest

from apps.core.config.outbound_proxy import (
    MODE_ENV_KEY,
    PROXY_ENV_KEYS,
    ProxyPolicyReport,
    apply_outbound_proxy_policy,
    proxy_policy_summary,
)


@pytest.fixture(autouse=True)
def _restore_proxy_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """每个用例开始清空全部代理变量与开关，结束时整体还原 os.environ。"""
    snapshot = dict(os.environ)
    for key in (*PROXY_ENV_KEYS, MODE_ENV_KEY):
        monkeypatch.delenv(key, raising=False)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(snapshot)


@pytest.fixture
def live_proxy_port() -> Iterator[int]:
    """127.0.0.1 上真实监听的端口，模拟「Clash 开着」。"""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    try:
        yield server.getsockname()[1]
    finally:
        server.close()


def _closed_port() -> int:
    """拿一个刚释放的本地端口，代表「声明的代理没人监听」。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _set_proxy_env(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """六个别名全指向同一个代理地址（模拟 backend/.env 的写法）。"""
    for key in PROXY_ENV_KEYS:
        monkeypatch.setenv(key, value)


def _remaining_proxy_keys() -> set[str]:
    return {key for key in PROXY_ENV_KEYS if key in os.environ}


class TestForcedModes:
    def test_off_drops_every_configured_proxy_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(MODE_ENV_KEY, "off")
        _set_proxy_env(monkeypatch, "http://127.0.0.1:7897")

        report = apply_outbound_proxy_policy()

        assert report.mode == "off"
        assert report.reason == "forced_off"
        assert report.applied is True
        assert report.dropped_keys == PROXY_ENV_KEYS
        assert _remaining_proxy_keys() == set()

    def test_off_without_proxy_keys_is_a_noop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(MODE_ENV_KEY, "off")

        report = apply_outbound_proxy_policy()

        assert report.reason == "forced_off"
        assert report.applied is False
        assert report.dropped_keys == ()

    def test_on_keeps_dead_loopback_proxy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(MODE_ENV_KEY, "on")
        _set_proxy_env(monkeypatch, f"http://127.0.0.1:{_closed_port()}")

        report = apply_outbound_proxy_policy()

        assert report.mode == "on"
        assert report.reason == "forced_on"
        assert report.applied is False
        assert _remaining_proxy_keys() == set(PROXY_ENV_KEYS)

    def test_mode_value_is_case_and_space_insensitive(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(MODE_ENV_KEY, " OFF ")
        _set_proxy_env(monkeypatch, "http://127.0.0.1:7897")

        report = apply_outbound_proxy_policy()

        assert report.mode == "off"
        assert report.applied is True


class TestAutoMode:
    def test_dead_loopback_proxy_is_dropped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        dead_port = _closed_port()
        _set_proxy_env(monkeypatch, f"http://127.0.0.1:{dead_port}")

        report = apply_outbound_proxy_policy()

        assert report.mode == "auto"
        assert report.reason == "loopback_unreachable"
        assert report.applied is True
        assert report.dropped_keys == PROXY_ENV_KEYS
        assert f"127.0.0.1:{dead_port}" in report.detail
        assert _remaining_proxy_keys() == set()

    def test_alive_loopback_proxy_is_kept(self, monkeypatch: pytest.MonkeyPatch, live_proxy_port: int) -> None:
        _set_proxy_env(monkeypatch, f"http://127.0.0.1:{live_proxy_port}")

        report = apply_outbound_proxy_policy()

        assert report.reason == "loopback_alive"
        assert report.applied is False
        assert report.dropped_keys == ()
        assert _remaining_proxy_keys() == set(PROXY_ENV_KEYS)

    def test_localhost_alias_is_probed_like_loopback(
        self, monkeypatch: pytest.MonkeyPatch, live_proxy_port: int
    ) -> None:
        _set_proxy_env(monkeypatch, f"http://localhost:{live_proxy_port}")

        report = apply_outbound_proxy_policy()

        assert report.reason == "loopback_alive"
        assert report.applied is False

    def test_non_loopback_proxy_is_never_dropped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HTTPS_PROXY", "http://10.20.30.40:3128")

        report = apply_outbound_proxy_policy()

        assert report.reason == "non_loopback"
        assert report.applied is False
        assert "10.20.30.40:3128" in report.detail
        assert os.environ["HTTPS_PROXY"] == "http://10.20.30.40:3128"

    def test_mixed_loopback_dead_and_lan_proxy_is_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{_closed_port()}")
        monkeypatch.setenv("HTTPS_PROXY", "http://proxy.corp.example:8080")

        report = apply_outbound_proxy_policy()

        assert report.reason == "non_loopback"
        assert report.applied is False
        assert _remaining_proxy_keys() == {"HTTP_PROXY", "HTTPS_PROXY"}

    def test_no_proxy_configured(self) -> None:
        report = apply_outbound_proxy_policy()

        assert report.reason == "no_proxy_configured"
        assert report.applied is False
        assert report.dropped_keys == ()

    def test_unparsable_proxy_value_fails_safe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:not-a-port")

        report = apply_outbound_proxy_policy()

        assert report.reason == "probe_failed"
        assert report.applied is False
        assert os.environ["HTTPS_PROXY"] == "http://127.0.0.1:not-a-port"

    def test_unknown_mode_falls_back_to_auto(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(MODE_ENV_KEY, "sometimes")
        _set_proxy_env(monkeypatch, f"http://127.0.0.1:{_closed_port()}")

        report = apply_outbound_proxy_policy()

        assert report.mode == "auto"
        assert MODE_ENV_KEY in report.detail
        assert report.reason == "loopback_unreachable"
        assert report.applied is True

    def test_apply_is_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_proxy_env(monkeypatch, f"http://127.0.0.1:{_closed_port()}")

        first = apply_outbound_proxy_policy()
        second = apply_outbound_proxy_policy()

        assert first.reason == "loopback_unreachable"
        assert second.reason == "no_proxy_configured"
        assert second.applied is False
        assert _remaining_proxy_keys() == set()


class TestSummary:
    def test_summary_names_dropped_keys_and_detail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        dead_port = _closed_port()
        _set_proxy_env(monkeypatch, f"http://127.0.0.1:{dead_port}")

        summary = proxy_policy_summary(apply_outbound_proxy_policy())

        assert "\n" not in summary
        assert "mode=auto" in summary
        assert "reason=loopback_unreachable" in summary
        assert "HTTP_PROXY" in summary

    def test_summary_of_untouched_report_has_no_dropped_section(self) -> None:
        report = ProxyPolicyReport(mode="auto", applied=False, dropped_keys=(), reason="non_loopback", detail="x")

        summary = proxy_policy_summary(report)

        assert summary == "出站代理闸门 mode=auto reason=non_loopback；x"
