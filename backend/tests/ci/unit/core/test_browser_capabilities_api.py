"""浏览器能力探测 + /browser-capabilities 端点。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.core.services.browser.capabilities import detect_display_available, get_browser_capabilities


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("darwin", {}, True),
        ("win32", {}, True),
        ("linux", {"DISPLAY": ":0"}, True),
        ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, True),
        ("linux", {}, False),
    ],
)
def test_detect_display_available(platform: str, env: dict[str, str], expected: bool) -> None:
    assert detect_display_available(platform, env) is expected


def test_get_browser_capabilities_all_injected() -> None:
    caps = get_browser_capabilities(
        platform="linux",
        env={},
        browser_installed=True,
        headed_config="true",
        takeover_enabled=True,
    )
    assert caps == {
        "headed_available": False,
        "headless_only": True,
        "browser_installed": True,
        "playwright_headed_config": "true",
        "takeover_available": True,
        "platform": "linux",
    }


def test_get_browser_capabilities_desktop_and_takeover_off() -> None:
    caps = get_browser_capabilities(
        platform="darwin",
        env={},
        browser_installed=False,
        headed_config="",
        takeover_enabled=False,
    )
    assert caps["headed_available"] is True
    assert caps["headless_only"] is False
    assert caps["browser_installed"] is False
    assert caps["takeover_available"] is False
    assert caps["platform"] == "darwin"


def test_get_browser_capabilities_defaults_call_launcher_and_config() -> None:
    fake_svc = MagicMock()
    fake_svc.get_value.side_effect = lambda key, default="": {
        "PLAYWRIGHT_HEADED": "false",
        "BROWSER_TAKEOVER_ENABLED": "yes",
    }.get(key, default)
    with (
        patch("apps.core.services.browser.capabilities.launcher.browser_binary_available", return_value=True),
        patch("apps.core.services.browser.capabilities.SystemConfigService", return_value=fake_svc),
    ):
        caps = get_browser_capabilities(platform="linux", env={"DISPLAY": ":1"})
    assert caps["headed_available"] is True
    assert caps["browser_installed"] is True
    assert caps["playwright_headed_config"] == "false"
    assert caps["takeover_available"] is True


def test_capabilities_endpoint_returns_schema() -> None:
    from apps.core.api import browser_capabilities_api as api_mod

    fake = {
        "headed_available": True,
        "headless_only": False,
        "browser_installed": True,
        "playwright_headed_config": "true",
        "takeover_available": True,
        "platform": "linux",
    }
    request = SimpleNamespace(user=SimpleNamespace(id=7, is_authenticated=True))
    with patch.object(api_mod, "get_browser_capabilities", return_value=fake):
        out = asyncio.run(api_mod.get_browser_capabilities_endpoint(request))
    assert out.headed_available is True
    assert out.takeover_available is True
    assert out.platform == "linux"
