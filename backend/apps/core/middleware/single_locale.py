"""站点只有一种语言且 URL 不带语言前缀：跳过语言协商和 ASGI 下两次线程切换。"""

from __future__ import annotations

from collections.abc import Callable
from inspect import iscoroutinefunction
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponseBase
from django.middleware.locale import LocaleMiddleware
from django.utils import translation
from django.utils.cache import patch_vary_headers
from django.utils.decorators import sync_and_async_middleware


@sync_and_async_middleware
def single_locale_middleware(get_response: Callable[[HttpRequest], Any]) -> Callable[[HttpRequest], Any]:
    language = settings.LANGUAGE_CODE
    if [code for code, _ in settings.LANGUAGES] != [language]:
        return LocaleMiddleware(get_response)

    def activate(request: HttpRequest) -> None:
        translation.activate(language)
        request.LANGUAGE_CODE = translation.get_language()

    def set_headers(response: HttpResponseBase) -> HttpResponseBase:
        patch_vary_headers(response, ("Accept-Language",))
        response.headers.setdefault("Content-Language", translation.get_language())
        return response

    if iscoroutinefunction(get_response):

        async def async_middleware(request: HttpRequest) -> HttpResponseBase:
            activate(request)
            return set_headers(await get_response(request))

        return async_middleware

    def middleware(request: HttpRequest) -> HttpResponseBase:
        activate(request)
        return set_headers(get_response(request))

    return middleware
