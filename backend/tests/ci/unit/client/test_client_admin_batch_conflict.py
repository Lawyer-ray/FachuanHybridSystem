"""Client Admin 批量 HTTP 利冲预检 Action 单测（离线，不联网、不调 OA）。"""

from __future__ import annotations

import json
import re
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.contrib import messages
from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory

from apps.client.admin.client_admin import BATCH_CONFLICT_MAX_NAMES, ClientAdmin
from apps.client.models import Client


def _make_admin() -> ClientAdmin:
    return ClientAdmin(Client, AdminSite())


def _make_request() -> Any:
    request = RequestFactory().post("/admin/client/client/")
    request.user = MagicMock(is_superuser=True, is_staff=True, is_active=True)
    return request


def _extract_names_json(content: str) -> list[str]:
    match = re.search(
        r'<script id="batch-conflict-names" type="application/json">(.*?)</script>',
        content,
        re.DOTALL,
    )
    assert match is not None, "内联页缺少选中名称 JSON"
    return list(json.loads(match.group(1)))


@pytest.mark.django_db
class TestBatchConflictHttpCheckAction:
    def test_action_registered(self) -> None:
        admin_obj = _make_admin()
        assert "batch_conflict_http_check" in admin_obj.actions
        assert admin_obj.batch_conflict_http_check.short_description == "批量 HTTP 利冲预检（最多 20 名当事人）"  # type: ignore[attr-defined]

    def test_over_limit_warns_without_truncating(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clients = [Client(name=f"批量利冲测试当事人{i}", client_type="natural") for i in range(BATCH_CONFLICT_MAX_NAMES + 1)]
        Client.objects.bulk_create(clients)
        admin_obj = _make_admin()
        message_user = MagicMock()
        monkeypatch.setattr(admin_obj, "message_user", message_user)

        result = admin_obj.batch_conflict_http_check(_make_request(), Client.objects.all())

        assert result is None
        message_user.assert_called_once()
        args = message_user.call_args.args
        assert args[2] == messages.ERROR
        assert str(BATCH_CONFLICT_MAX_NAMES + 1) in args[1]
        assert str(BATCH_CONFLICT_MAX_NAMES) in args[1]

    def test_returns_inline_html_with_names_json_and_modal_script(self) -> None:
        names = ["批量利冲测试当事人甲", "批量利冲测试当事人乙"]
        Client.objects.bulk_create([Client(name=name, client_type="natural") for name in names])
        admin_obj = _make_admin()
        queryset = Client.objects.order_by("pk")

        response = admin_obj.batch_conflict_http_check(_make_request(), queryset)

        assert response is not None
        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/html")
        content = response.content.decode("utf-8")
        assert _extract_names_json(content) == names
        assert "client/client_conflict_modal.js" in content
        assert "client/admin.css" in content
        assert "mountBatchFromPage" in content
        assert "/admin/client/client/" in content
        assert 'id="batch-conflict-side"' in content
        assert 'value="OPPOSING"' in content
        assert "批量利益冲突预检" in content
        assert "🚨" not in content

    def test_blank_names_warns_and_does_not_call_api(self, monkeypatch: pytest.MonkeyPatch) -> None:
        Client.objects.create(name="   ", client_type="natural")
        admin_obj = _make_admin()
        message_user = MagicMock()
        monkeypatch.setattr(admin_obj, "message_user", message_user)

        result = admin_obj.batch_conflict_http_check(_make_request(), Client.objects.all())

        assert result is None
        message_user.assert_called_once()
        assert message_user.call_args.args[2] == messages.WARNING
