"""OA 扫码登录注册表路径单测（P5b：不连库、不开浏览器）。

钉住三件事：
- ``OaLoginManager._run`` 经 ``create_adapter(site, account, password)`` 拿 ``SsoLoginAdapter``，
  并把 ``refresh_event`` / ``abort_event`` 透传给 ``sso_login_publish_qr``；
- ``start_oa_login_for_lawyer(..., site_name=...)`` 按站点查凭证并把站点传给会话；
- 无凭证抛 ``ValidationException(code="OA_CREDENTIAL_MISSING")``。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.contracts.services.contract.conflict import oa_login as oa_login_mod
from apps.contracts.services.contract.conflict.oa_login import OaLoginManager, start_oa_login_for_lawyer
from apps.core.exceptions import ValidationException
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME

_CREATE_ADAPTER_PATH = "apps.contracts.services.contract.conflict.oa_login.create_adapter"


class _RecordingQuery:
    """``AccountCredential.objects.filter(...).order_by(...).first()`` 的替身。"""

    def __init__(self, credential: SimpleNamespace | None) -> None:
        self._credential = credential
        self.filters: list[dict[str, object]] = []
        self.order_by_args: tuple[str, ...] = ()

    def filter(self, **kwargs: object) -> _RecordingQuery:
        self.filters.append(kwargs)
        return self

    def order_by(self, *args: str) -> _RecordingQuery:
        self.order_by_args = args
        return self

    def first(self) -> SimpleNamespace | None:
        return self._credential


def test_run_uses_create_adapter_and_forwards_events() -> None:
    manager = OaLoginManager()
    captured: dict[str, Any] = {}

    async def fake_sso(on_qr: Any, refresh_event: Any = None, abort_event: Any = None) -> list[dict[str, str]]:
        captured["on_qr"] = on_qr
        captured["refresh_event"] = refresh_event
        captured["abort_event"] = abort_event
        return [{"name": "ASP.NET_SessionId", "value": "s1"}]

    adapter = SimpleNamespace(sso_login_publish_qr=AsyncMock(side_effect=fake_sso))
    create_adapter = MagicMock(return_value=adapter)
    manager._site_name = "金诚同达OA"

    with patch(_CREATE_ADAPTER_PATH, create_adapter):
        manager._run("user@example.test", "dummy")  # pragma: allowlist secret

    create_adapter.assert_called_once_with("金诚同达OA", "user@example.test", "dummy")
    assert captured["on_qr"] == manager._publish_qr
    assert captured["refresh_event"] is manager._refresh
    assert captured["abort_event"] is manager._abort
    assert manager.status()["state"] == "success"


def test_start_oa_login_filters_by_explicit_site_name() -> None:
    query = _RecordingQuery(SimpleNamespace(account="a@example.test", password="p", site_name="某律所OA"))
    manager = MagicMock()
    manager.start.return_value = {"state": "running", "message": "", "updated_at": 0.0, "qr_png": None}

    with (
        patch("apps.organization.models.credential.AccountCredential.objects", query),
        patch.object(oa_login_mod.OaLoginManager, "for_lawyer", return_value=manager),
    ):
        start_oa_login_for_lawyer(7, site_name="某律所OA")

    assert query.filters == [{"lawyer_id": 7, "site_name": "某律所OA"}]
    assert query.order_by_args == ("-last_login_success_at", "-id")
    manager.start.assert_called_once_with(
        account="a@example.test",
        password="p",
        site_name="某律所OA",
        refresh=False,
        restart=False,
    )


def test_start_oa_login_defaults_to_supported_sites_when_site_name_missing() -> None:
    query = _RecordingQuery(SimpleNamespace(account="a@example.test", password="p", site_name=DEFAULT_SITE_NAME))
    manager = MagicMock()
    manager.start.return_value = {}

    with (
        patch("apps.organization.models.credential.AccountCredential.objects", query),
        patch.object(oa_login_mod.OaLoginManager, "for_lawyer", return_value=manager),
    ):
        start_oa_login_for_lawyer(7)

    assert query.filters == [{"lawyer_id": 7, "site_name__in": [DEFAULT_SITE_NAME]}]
    assert query.order_by_args == ("-last_login_success_at", "-id")
    manager.start.assert_called_once_with(
        account="a@example.test",
        password="p",
        site_name=DEFAULT_SITE_NAME,
        refresh=False,
        restart=False,
    )


def test_missing_credential_raises_validation_exception() -> None:
    query = _RecordingQuery(None)

    with (
        patch("apps.organization.models.credential.AccountCredential.objects", query),
        pytest.raises(ValidationException) as excinfo,
    ):
        start_oa_login_for_lawyer(7, site_name="金诚同达OA")

    assert excinfo.value.code == "OA_CREDENTIAL_MISSING"
