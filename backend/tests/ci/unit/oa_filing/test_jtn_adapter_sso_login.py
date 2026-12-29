"""JTNAdapter.sso_login_publish_qr 薄委托单测（无浏览器、无网络、不建库）。

钉住：``SsoLoginAdapter`` 方法只做薄委托——把 ``on_qr`` / ``refresh_event`` /
``abort_event`` 原样透传给 ``self._auth.sso_login_publish_qr``，并把返回值原样返回。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from apps.oa_filing.services.base_firm_adapter import SsoLoginAdapter
from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter


class TestSsoLoginAdapterDelegation:
    @pytest.mark.asyncio
    async def test_delegates_on_qr_events_and_returns_cookies(self) -> None:
        adapter = JTNAdapter("acc", "p")
        cookies: list[dict[str, Any]] = [{"name": "ASP.NET_SessionId", "value": "s1"}]
        fake = AsyncMock(return_value=cookies)
        adapter._auth.sso_login_publish_qr = fake  # type: ignore[method-assign]

        def on_qr(png: bytes, note: str) -> None:
            return None

        refresh_event = object()
        abort_event = object()
        result = await adapter.sso_login_publish_qr(on_qr, refresh_event=refresh_event, abort_event=abort_event)

        fake.assert_awaited_once_with(on_qr, refresh_event=refresh_event, abort_event=abort_event)
        assert result is cookies

    def test_adapter_satisfies_sso_login_protocol(self) -> None:
        adapter = JTNAdapter("acc", "p")
        assert isinstance(adapter, SsoLoginAdapter)
