"""PLAYWRIGHT_HEADED 在无显示 Linux 主机上自动降级为 headless。

覆盖: apps/core/services/browser/profiles.py::_apply_headless_override。
"""

from __future__ import annotations

from unittest.mock import patch

from apps.core.services.browser import profiles


def test_headed_profile_falls_back_to_headless_on_linux_without_display(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(profiles.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    profile = profiles.BrowserProfile(name="jtn", headless=False)
    with patch("apps.core.services.system_config_service.SystemConfigService") as svc_cls:
        svc_cls.return_value.get_value.return_value = "true"
        result = profiles._apply_headless_override(profile)
    assert result.headless is True


def test_headed_profile_kept_when_linux_desktop_display_exists(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(profiles.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    profile = profiles.BrowserProfile(name="jtn", headless=False)
    with patch("apps.core.services.system_config_service.SystemConfigService") as svc_cls:
        svc_cls.return_value.get_value.return_value = "true"
        result = profiles._apply_headless_override(profile)
    assert result.headless is False
