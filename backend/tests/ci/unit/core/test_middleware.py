"""测试 core.middleware 子模块

覆盖: security.py (SecurityHeadersMiddleware, PermissionsPolicyMiddleware, ServiceLocatorScopeMiddleware)
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

# ============================================================
# SecurityHeadersMiddleware
# ============================================================


class TestSecurityHeadersMiddleware:
    """测试 SecurityHeadersMiddleware"""

    def _make_middleware(self, **settings_attrs: object):
        from apps.core.middleware.security import SecurityHeadersMiddleware

        mock_settings = SimpleNamespace(**settings_attrs)

        def get_response(request):  # type: ignore[no-untyped-def]
            from django.http import HttpResponse

            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            return SecurityHeadersMiddleware(get_response), mock_settings

    def test_api_path_sets_csp(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import SecurityHeadersMiddleware

        settings_attrs = {
            "CONTENT_SECURITY_POLICY_API": "default-src 'self'",
            "CONTENT_SECURITY_POLICY_API_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY": "",
            "CONTENT_SECURITY_POLICY_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_ADMIN": "",
            "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY": "",
        }
        mock_settings = SimpleNamespace(**settings_attrs)

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            request = HttpRequest()
            request.path = "/api/v1/cases"
            response = mw(request)
            assert response.get("Content-Security-Policy") == "default-src 'self'"

    def test_admin_path_sets_admin_csp(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import SecurityHeadersMiddleware

        settings_attrs = {
            "CONTENT_SECURITY_POLICY_API": "",
            "CONTENT_SECURITY_POLICY_API_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY": "",
            "CONTENT_SECURITY_POLICY_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_ADMIN": "admin-csp-value",
            "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY": "",
        }
        mock_settings = SimpleNamespace(**settings_attrs)

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            request = HttpRequest()
            request.path = "/admin/dashboard"
            response = mw(request)
            assert response.get("Content-Security-Policy") == "admin-csp-value"

    def test_docs_path_uses_default_csp(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import SecurityHeadersMiddleware

        settings_attrs = {
            "CONTENT_SECURITY_POLICY_API": "api-csp",
            "CONTENT_SECURITY_POLICY_API_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY": "default-csp",
            "CONTENT_SECURITY_POLICY_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_ADMIN": "",
            "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY": "",
        }
        mock_settings = SimpleNamespace(**settings_attrs)

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            request = HttpRequest()
            request.path = "/api/v1/docs"
            response = mw(request)
            # /docs 路径使用默认策略而不是 API 策略
            assert response.get("Content-Security-Policy") == "default-csp"

    def test_csp_nonce_placeholder_is_replaced_with_request_nonce(self) -> None:
        """每请求生成 nonce 并替换策略占位符；视图渲染时能读到同一个 request.csp_nonce。"""
        from django.http import HttpRequest, HttpResponse

        from apps.core.config.django_runtime import CSP_NONCE_PLACEHOLDER
        from apps.core.middleware.security import SecurityHeadersMiddleware

        settings_attrs = {
            "CONTENT_SECURITY_POLICY_API": "",
            "CONTENT_SECURITY_POLICY_API_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY": f"script-src 'self' 'nonce-{CSP_NONCE_PLACEHOLDER}'",
            "CONTENT_SECURITY_POLICY_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_ADMIN": "",
            "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY": "",
        }
        mock_settings = SimpleNamespace(**settings_attrs)
        seen_nonces: list[str] = []

        def get_response(request):  # type: ignore[no-untyped-def]
            seen_nonces.append(request.csp_nonce)
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            request = HttpRequest()
            request.path = "/index/"
            response = mw(request)

        assert len(seen_nonces) == 1
        assert seen_nonces[0]
        header = response.get("Content-Security-Policy", "")
        assert CSP_NONCE_PLACEHOLDER not in header
        assert f"'nonce-{seen_nonces[0]}'" in header
        assert header == f"script-src 'self' 'nonce-{seen_nonces[0]}'"

    def test_csp_nonce_is_per_request(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.config.django_runtime import CSP_NONCE_PLACEHOLDER
        from apps.core.middleware.security import SecurityHeadersMiddleware

        mock_settings = SimpleNamespace(
            CONTENT_SECURITY_POLICY_API="",
            CONTENT_SECURITY_POLICY_API_REPORT_ONLY="",
            CONTENT_SECURITY_POLICY=f"script-src 'nonce-{CSP_NONCE_PLACEHOLDER}'",
            CONTENT_SECURITY_POLICY_REPORT_ONLY="",
            CONTENT_SECURITY_POLICY_ADMIN="",
            CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY="",
        )

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            first = HttpRequest()
            first.path = "/index/"
            second = HttpRequest()
            second.path = "/index/"
            first_resp = mw(first)
            second_resp = mw(second)

        assert first.csp_nonce != second.csp_nonce
        assert first_resp.get("Content-Security-Policy") != second_resp.get("Content-Security-Policy")

    def test_view_set_csp_is_preserved(self) -> None:
        """视图自设的 CSP（如 story_viz 预览 sandbox）不被中间件默认策略覆盖。"""
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import SecurityHeadersMiddleware

        mock_settings = SimpleNamespace(
            CONTENT_SECURITY_POLICY_API="default-src 'none'",
            CONTENT_SECURITY_POLICY_API_REPORT_ONLY="",
            CONTENT_SECURITY_POLICY="",
            CONTENT_SECURITY_POLICY_REPORT_ONLY="",
            CONTENT_SECURITY_POLICY_ADMIN="",
            CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY="",
        )

        def get_response(request):  # type: ignore[no-untyped-def]
            response = HttpResponse("ok")
            response["Content-Security-Policy"] = "sandbox"
            return response

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            request = HttpRequest()
            request.path = "/api/v1/story-viz/animations/abc/preview"
            response = mw(request)

        assert response.get("Content-Security-Policy") == "sandbox"

    def test_no_csp_when_empty(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import SecurityHeadersMiddleware

        settings_attrs = {
            "CONTENT_SECURITY_POLICY_API": "",
            "CONTENT_SECURITY_POLICY_API_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY": "",
            "CONTENT_SECURITY_POLICY_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_ADMIN": "",
            "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY": "",
        }
        mock_settings = SimpleNamespace(**settings_attrs)

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = SecurityHeadersMiddleware(get_response)
            request = HttpRequest()
            request.path = "/api/v1/test"
            response = mw(request)
            assert "Content-Security-Policy" not in response


# ============================================================
# PermissionsPolicyMiddleware
# ============================================================


class TestPermissionsPolicyMiddleware:
    """测试 PermissionsPolicyMiddleware"""

    def test_string_policy(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mock_settings = SimpleNamespace(PERMISSIONS_POLICY="geolocation=(), camera=()")

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = PermissionsPolicyMiddleware(get_response)
            request = HttpRequest()
            request.path = "/"
            response = mw(request)
            assert response.get("Permissions-Policy") == "geolocation=(), camera=()"

    def test_dict_policy(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mock_settings = SimpleNamespace(PERMISSIONS_POLICY={"geolocation": [], "camera": "*"})

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = PermissionsPolicyMiddleware(get_response)
            request = HttpRequest()
            request.path = "/"
            response = mw(request)
            policy = response.get("Permissions-Policy", "")
            assert "geolocation=()" in policy
            assert "camera=*" in policy

    def test_no_policy(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mock_settings = SimpleNamespace(PERMISSIONS_POLICY="")

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = PermissionsPolicyMiddleware(get_response)
            request = HttpRequest()
            request.path = "/"
            response = mw(request)
            assert "Permissions-Policy" not in response

    def test_serialize_allowlist_empty(self) -> None:
        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mw = PermissionsPolicyMiddleware(lambda r: None)  # type: ignore[arg-type]
        assert mw._serialize_allowlist(None) == "()"
        assert mw._serialize_allowlist([]) == "()"
        assert mw._serialize_allowlist(()) == "()"

    def test_serialize_allowlist_wildcard(self) -> None:
        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mw = PermissionsPolicyMiddleware(lambda r: None)  # type: ignore[arg-type]
        assert mw._serialize_allowlist("*") == "*"

    def test_serialize_allowlist_self(self) -> None:
        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mw = PermissionsPolicyMiddleware(lambda r: None)  # type: ignore[arg-type]
        result = mw._serialize_allowlist(["self"])
        assert "self" in result

    def test_serialize_source_values(self) -> None:
        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mw = PermissionsPolicyMiddleware(lambda r: None)  # type: ignore[arg-type]
        assert mw._serialize_source("self") == "self"
        assert mw._serialize_source("src") == "src"
        assert mw._serialize_source("*") == "*"
        assert mw._serialize_source("https://example.com") == '"https://example.com"'

    def test_dict_policy_with_strings(self) -> None:
        from django.http import HttpRequest, HttpResponse

        from apps.core.middleware.security import PermissionsPolicyMiddleware

        mock_settings = SimpleNamespace(PERMISSIONS_POLICY={"geolocation": "self"})

        def get_response(request):  # type: ignore[no-untyped-def]
            return HttpResponse("ok")

        with patch("apps.core.middleware.security.settings", mock_settings):
            mw = PermissionsPolicyMiddleware(get_response)
            request = HttpRequest()
            request.path = "/"
            response = mw(request)
            policy = response.get("Permissions-Policy", "")
            assert "geolocation=" in policy
            assert "self" in policy
