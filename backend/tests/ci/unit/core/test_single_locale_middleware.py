"""单语言快捷路径仍保留 Django Admin 翻译、请求语言和响应头。"""

from __future__ import annotations

import asyncio
import inspect

from django.conf import settings
from django.contrib.admin import AdminSite
from django.http import HttpRequest, HttpResponse
from django.middleware.locale import LocaleMiddleware
from django.test import RequestFactory, override_settings
from django.utils import translation

from apps.core.middleware.single_locale import single_locale_middleware


def test_admin_uses_site_language_despite_previous_language_and_client_preference() -> None:
    assert "apps.core.middleware.single_locale.single_locale_middleware" in settings.MIDDLEWARE
    assert "django.middleware.locale.LocaleMiddleware" not in settings.MIDDLEWARE
    request = RequestFactory().get("/admin/", HTTP_ACCEPT_LANGUAGE="en")
    request.COOKIES[settings.LANGUAGE_COOKIE_NAME] = "en"

    def view(request: HttpRequest) -> HttpResponse:
        assert request.LANGUAGE_CODE == "zh-hans"
        return HttpResponse(str(AdminSite.index_title), headers={"Vary": "Origin"})

    with translation.override("en"):
        response = single_locale_middleware(view)(request)

    assert response.content.decode() == "站点管理"
    assert response["Content-Language"] == "zh-hans"
    assert response["Vary"] == "Origin, Accept-Language"


def test_async_response_preserves_explicit_language_and_vary() -> None:
    async def view(request: HttpRequest) -> HttpResponse:
        assert request.LANGUAGE_CODE == translation.get_language() == "zh-hans"
        return HttpResponse(status=404, headers={"Content-Language": "en", "Vary": "Accept-Language"})

    middleware = single_locale_middleware(view)
    assert inspect.iscoroutinefunction(middleware)
    with translation.override("en"):
        response = asyncio.run(middleware(RequestFactory().get("/api/v1/missing")))

    assert response.status_code == 404
    assert response["Content-Language"] == "en"
    assert response["Vary"] == "Accept-Language"


@override_settings(LANGUAGES=[("zh-hans", "简体中文"), ("en", "English")])
def test_multiple_languages_restore_django_negotiation() -> None:
    middleware = single_locale_middleware(lambda request: HttpResponse())
    assert isinstance(middleware, LocaleMiddleware)
