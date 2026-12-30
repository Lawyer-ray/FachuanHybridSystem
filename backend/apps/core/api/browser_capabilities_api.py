"""浏览器能力探测端点。"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema

from apps.core.services.browser.capabilities import get_browser_capabilities

router = Router()


class BrowserCapabilitiesOut(Schema):
    headed_available: bool
    headless_only: bool
    browser_installed: bool
    playwright_headed_config: str
    takeover_available: bool
    platform: str


@router.get("", response=BrowserCapabilitiesOut)
async def get_browser_capabilities_endpoint(request: HttpRequest) -> Any:
    """探测本机是否支持有头浏览器、Chromium 是否安装、远程接管是否开启。"""
    caps = await sync_to_async(get_browser_capabilities, thread_sensitive=False)()
    return BrowserCapabilitiesOut(**caps)
