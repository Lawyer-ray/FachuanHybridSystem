"""第三波安全修复（sec3-p2h-07-documents）回归测试。

覆盖三条 P2/high：
- 140-be-documents-1：documents 下载工厂必须下发 Cache-Control: private, no-store；
- 138-be-documents-1：诉讼文书 LLM 生成端点挂 LLM 限流 + 字段 max_length；
- 137-be-documents-2：ProxyMatterRuleAdmin initialize-defaults 仅 POST + change 权限。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.contrib import admin as django_admin
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory

from apps.core.exceptions import RateLimitError

# ---------------------------------------------------------------------------
# 140-be-documents-1：下载响应私有缓存头
# ---------------------------------------------------------------------------


def test_documents_download_response_sets_private_no_store_headers() -> None:
    from apps.documents.api.download_response_factory import build_download_response

    response = build_download_response(
        content=b"docx-bytes",
        filename="起诉状.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

    assert response["Cache-Control"] == "private, no-store"
    assert response["Referrer-Policy"] == "no-referrer"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "attachment;" in response["Content-Disposition"]


# ---------------------------------------------------------------------------
# 138-be-documents-1：诉讼文书 LLM 生成限流 + 长度上限
# ---------------------------------------------------------------------------


def test_litigation_generation_endpoints_are_llm_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    import apps.documents.api.litigation_generation_api as api
    from apps.core.infrastructure.throttling import RateLimiter

    consulted: list[tuple[str, str]] = []

    async def denied_ais_allowed(self: object, request: object, key_func: object = None) -> tuple[bool, dict[str, int]]:
        consulted.append(("async", getattr(self, "key_prefix", "")))
        return False, {"limit": 1, "remaining": 0, "reset": 0, "window": 60}

    monkeypatch.setattr(RateLimiter, "ais_allowed", denied_ais_allowed)

    request = SimpleNamespace(
        user=SimpleNamespace(id=1, is_authenticated=True),
        META={"REMOTE_ADDR": "10.0.0.1"},
        path="/api/v1/documents/litigation/complaint/generate",
    )
    payload = api.ComplaintRequest(
        cause_of_action="民间借贷",
        plaintiff="甲",
        defendant="乙",
        litigation_request="请求判令被告还款",
        facts_and_reasons="事实与理由",
    )

    with pytest.raises(RateLimitError):
        asyncio.run(api.generate_complaint(request, payload))

    defense_payload = api.DefenseRequest(
        cause_of_action="民间借贷",
        plaintiff="甲",
        defendant="乙",
        defense_opinion="不同意",
        defense_reasons="理由",
    )
    with pytest.raises(RateLimitError):
        asyncio.run(api.generate_defense(request, defense_payload))

    assert consulted == [("async", "ratelimit:llm"), ("async", "ratelimit:llm")]


def test_litigation_generation_request_rejects_oversized_fields() -> None:
    import apps.documents.api.litigation_generation_api as api

    with pytest.raises(Exception):
        api.ComplaintRequest(
            cause_of_action="民间借贷",
            plaintiff="甲",
            defendant="乙",
            litigation_request="请" * 1,
            facts_and_reasons="事实" * 30000,
        )


# ---------------------------------------------------------------------------
# 137-be-documents-2：ProxyMatterRuleAdmin initialize-defaults
# ---------------------------------------------------------------------------


def _admin_instance() -> object:
    from apps.documents.admin.proxy_matter_rule_admin import ProxyMatterRuleAdmin
    from apps.documents.models import ProxyMatterRule

    return ProxyMatterRuleAdmin(ProxyMatterRule, django_admin.site)


def test_proxy_matter_rule_initialize_defaults_rejects_get() -> None:
    view = _admin_instance().initialize_defaults_view  # type: ignore[attr-defined]
    request = RequestFactory().get("/admin/documents/proxymatterrule/initialize-defaults/")
    service = MagicMock()

    with patch(
        "apps.documents.admin.proxy_matter_rule_admin._get_proxy_matter_rule_init_service",
        return_value=service,
    ):
        response = view(request)

    assert response.status_code == 405
    assert response["Allow"] == "POST"
    service.initialize_defaults.assert_not_called()


def test_proxy_matter_rule_changelist_button_is_csrf_post_form() -> None:
    from pathlib import Path

    template = (
        Path(__file__).resolve().parents[4]
        / "apps"
        / "documents"
        / "templates"
        / "admin"
        / "documents"
        / "proxymatterrule"
        / "change_list.html"
    ).read_text(encoding="utf-8")

    assert 'method="post"' in template
    assert "{% csrf_token %}" in template
    assert "initialize_url" in template


def test_proxy_matter_rule_initialize_defaults_requires_change_permission() -> None:
    admin_instance = _admin_instance()
    request = RequestFactory().post("/admin/documents/proxymatterrule/initialize-defaults/")

    with patch.object(type(admin_instance), "has_change_permission", return_value=False):
        with pytest.raises(PermissionDenied):
            admin_instance.initialize_defaults_view(request)  # type: ignore[attr-defined]


def test_proxy_matter_rule_initialize_defaults_runs_on_post_with_permission() -> None:
    admin_instance = _admin_instance()
    request = RequestFactory().post("/admin/documents/proxymatterrule/initialize-defaults/")

    service = MagicMock()
    service.initialize_defaults.return_value = {"created": 0, "updated": 0}

    with (
        patch.object(type(admin_instance), "has_change_permission", return_value=True),
        patch(
            "apps.documents.admin.proxy_matter_rule_admin._get_proxy_matter_rule_init_service",
            return_value=service,
        ),
        patch("django.contrib.messages.info"),
    ):
        response = admin_instance.initialize_defaults_view(request)  # type: ignore[attr-defined]

    service.initialize_defaults.assert_called_once()
    assert response.status_code == 302
