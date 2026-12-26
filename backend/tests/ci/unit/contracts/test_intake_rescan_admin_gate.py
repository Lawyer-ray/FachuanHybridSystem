"""发票 / 到账待认领全所扫描端点管理员门禁测试（安全审计 A-08）。

``POST /finance/invoice-intake/rescan`` 与 ``POST /finance/intake/sync-pending`` 都会
遍历全所收件箱消息并提交外部 IMAP 同步任务；与同文件已有 ``_require_admin`` 一致，
两个端点都应只允许管理员调用。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.test import RequestFactory

from apps.contracts.api import invoice_intake_api, payment_intake_api
from apps.core.exceptions import PermissionDenied

pytestmark = pytest.mark.unit


def _user(*, admin: bool) -> Any:
    return SimpleNamespace(pk=1, is_authenticated=True, is_admin=admin, is_superuser=False)


def _request(user: Any, path: str) -> Any:
    request = RequestFactory().post(path)
    request.user = user
    return request


def test_invoice_rescan_non_admin_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.contracts.services.payment import invoice_intake_scanner

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("非管理员不应触达发票补扫")

    monkeypatch.setattr(invoice_intake_scanner, "scan_since", _boom)
    request = _request(_user(admin=False), "/api/v1/contracts/finance/invoice-intake/rescan")

    with pytest.raises(PermissionDenied) as excinfo:
        invoice_intake_api.rescan(request, days=30)

    assert excinfo.value.code == "PERMISSION_DENIED"


def test_invoice_rescan_admin_success(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.contracts.services.payment import invoice_intake_scanner

    calls: list[int] = []

    def _fake_scan(*, days: int) -> dict[str, int]:
        calls.append(days)
        return {"scanned": 3, "created": 1, "days": days}

    monkeypatch.setattr(invoice_intake_scanner, "scan_since", _fake_scan)
    request = _request(_user(admin=True), "/api/v1/contracts/finance/invoice-intake/rescan")

    result = invoice_intake_api.rescan(request, days=30)

    assert result["created"] == 1
    assert calls == [30]


def test_payment_sync_pending_non_admin_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.contracts.services.payment import pending_sync_service

    def _boom(**_kwargs: Any) -> Any:
        raise AssertionError("非管理员不应触达待认领同步")

    monkeypatch.setattr(pending_sync_service, "sync_pending_intakes", _boom)
    request = _request(_user(admin=False), "/api/v1/contracts/finance/intake/sync-pending")

    with pytest.raises(PermissionDenied) as excinfo:
        payment_intake_api.sync_pending(request, days=3)

    assert excinfo.value.code == "PERMISSION_DENIED"


def test_payment_sync_pending_admin_success(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.contracts.services.payment import pending_sync_service

    captured: dict[str, Any] = {}

    def _fake_sync(*, days: int, user: Any = None) -> dict[str, Any]:
        captured["days"] = days
        captured["user"] = user
        return {"days": days, "payment_created": 1, "invoice_created": 2, "sources_submitted": 1}

    monkeypatch.setattr(pending_sync_service, "sync_pending_intakes", _fake_sync)
    admin = _user(admin=True)
    request = _request(admin, "/api/v1/contracts/finance/intake/sync-pending")

    result = payment_intake_api.sync_pending(request, days=3)

    assert result["invoice_created"] == 2
    assert captured == {"days": 3, "user": admin}
