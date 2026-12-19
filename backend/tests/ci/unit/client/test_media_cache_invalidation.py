"""resolve_media_url 的缓存必须随 MEDIA_ROOT/MEDIA_URL 变化失效（override_settings 隔离）。"""

from __future__ import annotations

from django.test import override_settings

from apps.client.utils.media import resolve_media_url


class TestResolveMediaUrlCacheInvalidation:
    def test_override_media_url_invalidates_cached_url(self):
        with override_settings(MEDIA_URL="/first/"):
            assert resolve_media_url("a.pdf") == "/first/a.pdf"
        with override_settings(MEDIA_URL="/second/"):
            assert resolve_media_url("b.pdf") == "/second/b.pdf"

    def test_override_media_root_invalidates_cached_root(self):
        with override_settings(MEDIA_ROOT="/tmp/media-one", MEDIA_URL="/one/"):
            assert resolve_media_url("/tmp/media-one/x.pdf") == "/one/x.pdf"
        with override_settings(MEDIA_ROOT="/tmp/media-two", MEDIA_URL="/two/"):
            assert resolve_media_url("/tmp/media-two/y.pdf") == "/two/y.pdf"
