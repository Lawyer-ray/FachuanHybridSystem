"""测试 apps.core.middleware.http_etag.HttpETagMiddleware（P2A 原型）。

覆盖：ETag 输入（版本戳 / 权限 scope / 路径 / 规范化 query）的确定性与敏感性、
策略表的最长前缀匹配、sync / async 双模、视图前 304 短路、视图后 304 降级、
匿名与各种「不参与」兜底（非安全方法、no-store、非 JSON、流式 SSE、非 200、
版本戳不可得 / 抛错）、以及跨用户不串 ETag 的权限隔离。

全部不建库不查库：get_response 是哑实现，版本戳是测试内联函数，
``aggregate_version_stamp`` 的用例用 locmem 缓存，不碰共享 Redis。
"""

from __future__ import annotations

import inspect
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.core.cache import cache
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse

from apps.core.middleware import http_etag as mw_module
from apps.core.middleware.http_etag import (
    ETagPolicy,
    HttpETagMiddleware,
    aggregate_version_stamp,
    build_etag,
    canonical_query,
    clear_etag_policies,
    etag_policy_for,
    register_etag_policy,
    resolve_caller,
)

_LIST_PATH = "/api/v1/cases/cases"


class _User:
    """认证用户的替身：中间件只读 pk / is_authenticated。"""

    is_authenticated = True

    def __init__(self, pk: int) -> None:
        self.pk = pk


def _request(
    path: str = _LIST_PATH,
    *,
    method: str = "GET",
    query: str = "limit=200",
    user: Any = None,
    if_none_match: str | None = None,
    cache_control: str | None = None,
    authorization: str | None = None,
) -> HttpRequest:
    request = HttpRequest()
    request.method = method
    request.path = path
    request.META["QUERY_STRING"] = query
    if user is not None:
        request.user = user
    if if_none_match is not None:
        request.META["HTTP_IF_NONE_MATCH"] = if_none_match
    if cache_control is not None:
        request.META["HTTP_CACHE_CONTROL"] = cache_control
    if authorization is not None:
        request.META["HTTP_AUTHORIZATION"] = authorization
    return request


def _json_view(payload: str = '[{"id":1}]', status: int = 200, **headers: str) -> Any:
    def view(request: HttpRequest) -> HttpResponse:
        response = HttpResponse(payload, status=status, content_type="application/json")
        for name, value in headers.items():
            response[name.replace("_", "-")] = value
        return response

    return view


@pytest.fixture(autouse=True)
def _clean_policy_registry() -> Any:
    """每个用例从空策略表开始，避免用例之间互相带上对方登记的策略。"""
    clear_etag_policies()
    yield
    clear_etag_policies()


@pytest.fixture
def policy() -> ETagPolicy:
    registered = ETagPolicy(
        path_prefix=_LIST_PATH,
        version=lambda: "v1",
        max_age=30,
        allow_pre_view_short_circuit=True,
    )
    register_etag_policy(registered)
    return registered


class TestBuildEtag:
    def test_same_inputs_yield_same_etag(self) -> None:
        first = build_etag("v1", "u1", _request())
        second = build_etag("v1", "u1", _request())

        assert first == second
        assert first.startswith('W/"')

    def test_query_order_is_normalised(self) -> None:
        """参数顺序不同不是内容变化：否则同一次刷新会被判成未命中。"""
        assert canonical_query(_request(query="limit=200&slim=true")) == canonical_query(
            _request(query="slim=true&limit=200")
        )
        assert build_etag("v1", "u1", _request(query="limit=200&slim=true")) == build_etag(
            "v1", "u1", _request(query="slim=true&limit=200")
        )

    @pytest.mark.parametrize(
        ("version", "scope", "query"),
        [
            ("v2", "u1", "limit=200"),
            ("v1", "u2", "limit=200"),
            ("v1", "u1", "limit=200&page=2"),
            ("v1", "u1", "limit=200&slim=true"),
        ],
    )
    def test_any_input_change_changes_etag(self, version: str, scope: str, query: str) -> None:
        assert build_etag(version, scope, _request(query=query)) != build_etag("v1", "u1", _request())

    def test_path_is_part_of_the_key(self) -> None:
        other = _request(path="/api/v1/cases/cases/7", query="")
        assert build_etag("v1", "u1", other) != build_etag("v1", "u1", _request(query=""))


class TestPolicyRegistry:
    def test_longest_prefix_wins(self) -> None:
        register_etag_policy(ETagPolicy(path_prefix="/api/v1", version=lambda: "a"))
        deep = ETagPolicy(path_prefix="/api/v1/cases", version=lambda: "b")
        register_etag_policy(deep)

        assert etag_policy_for(_LIST_PATH) is deep

    def test_sibling_prefix_is_not_matched(self) -> None:
        """``/api/v1/cases/cases`` 不能连带命中 ``/api/v1/cases/cases-search``。"""
        register_etag_policy(ETagPolicy(path_prefix=_LIST_PATH, version=lambda: "v1"))

        assert etag_policy_for("/api/v1/cases/cases-search") is None

    def test_reregistering_same_prefix_replaces(self) -> None:
        register_etag_policy(ETagPolicy(path_prefix=_LIST_PATH, version=lambda: "v1", max_age=1))
        register_etag_policy(ETagPolicy(path_prefix=_LIST_PATH, version=lambda: "v2", max_age=2))

        found = etag_policy_for(_LIST_PATH)
        assert found is not None
        assert found.max_age == 2

    def test_clear_empties_registry(self, policy: ETagPolicy) -> None:
        clear_etag_policies()

        assert etag_policy_for(_LIST_PATH) is None


class TestSyncChain:
    def test_caches_200_with_weak_etag_and_private_cache_control(self, policy: ETagPolicy) -> None:
        response = HttpETagMiddleware(_json_view())(_request(user=_User(1)))

        assert response.status_code == 200
        assert response["ETag"].startswith('W/"')
        assert response["Cache-Control"] == "private, max-age=30, must-revalidate"
        vary = response["Vary"]
        assert "Authorization" in vary and "Cookie" in vary and "Accept-Encoding" in vary

    def test_pre_view_short_circuit_skips_the_view(self, policy: ETagPolicy) -> None:
        etag = build_etag("v1", "u1", _request())
        view = MagicMock(side_effect=AssertionError("304 短路后视图不应被调用"))

        response = HttpETagMiddleware(view)(_request(user=_User(1), if_none_match=etag))

        assert response.status_code == 304
        assert response["ETag"] == etag
        assert response["Cache-Control"] == "private, max-age=30, must-revalidate"
        view.assert_not_called()

    def test_view_still_runs_when_short_circuit_disabled(self) -> None:
        register_etag_policy(
            ETagPolicy(path_prefix=_LIST_PATH, version=lambda: "v1", max_age=30, allow_pre_view_short_circuit=False)
        )
        etag = build_etag("v1", "u1", _request())
        view = MagicMock(wraps=_json_view())

        response = HttpETagMiddleware(view)(_request(user=_User(1), if_none_match=etag))

        assert response.status_code == 304
        view.assert_called_once()
        assert response["ETag"] == etag
        assert response.content == b""

    def test_mismatched_validator_returns_full_200(self, policy: ETagPolicy) -> None:
        response = HttpETagMiddleware(_json_view())(_request(user=_User(1), if_none_match='W/"deadbeef"'))

        assert response.status_code == 200
        assert response.content == b'[{"id":1}]'

    def test_weak_comparison_accepts_bare_validator_and_star(self, policy: ETagPolicy) -> None:
        """RFC 9110 §13.1.2 的弱比较：客户端去掉 W/ 前缀、或发 ``*`` 都算命中。"""
        etag = build_etag("v1", "u1", _request())
        bare = etag.removeprefix("W/")

        for validator in (bare, "*", f'W/"other", {etag}'):
            response = HttpETagMiddleware(_json_view())(_request(user=_User(1), if_none_match=validator))
            assert response.status_code == 304
            assert response.content == b""
            assert response["ETag"] == etag

    def test_other_user_never_hits_the_first_users_etag(self, policy: ETagPolicy) -> None:
        """权限隔离：拿 A 的校验符来请求，B 必须拿到 200 而不是 304。"""
        etag_of_user_one = build_etag("v1", "u1", _request())

        response = HttpETagMiddleware(_json_view())(_request(user=_User(2), if_none_match=etag_of_user_one))

        assert response.status_code == 200
        assert response["ETag"] == build_etag("v1", "u2", _request())

    def test_version_change_invalidates_previous_validator(self) -> None:
        register_etag_policy(ETagPolicy(path_prefix=_LIST_PATH, version=lambda: "v2", max_age=30))
        stale = build_etag("v1", "u1", _request())

        response = HttpETagMiddleware(_json_view())(_request(user=_User(1), if_none_match=stale))

        assert response.status_code == 200
        assert response["ETag"] == build_etag("v2", "u1", _request())

    def test_anonymous_request_is_untouched(self, policy: ETagPolicy) -> None:
        view = MagicMock(wraps=_json_view())

        response = HttpETagMiddleware(view)(_request())

        assert response.status_code == 200
        assert "ETag" not in response
        assert "Cache-Control" not in response
        view.assert_called_once()

    def test_unregistered_path_is_untouched(self) -> None:
        response = HttpETagMiddleware(_json_view())(_request(path="/api/v1/cases/cases/7", user=_User(1)))

        assert "ETag" not in response

    def test_write_methods_are_untouched(self, policy: ETagPolicy) -> None:
        response = HttpETagMiddleware(_json_view())(_request(method="POST", user=_User(1)))

        assert "ETag" not in response

    def test_head_requests_still_participate(self, policy: ETagPolicy) -> None:
        response = HttpETagMiddleware(_json_view())(_request(method="HEAD", user=_User(1)))

        assert response["ETag"] == build_etag("v1", "u1", _request())

    def test_client_no_store_is_respected(self, policy: ETagPolicy) -> None:
        response = HttpETagMiddleware(_json_view())(_request(user=_User(1), cache_control="no-store"))

        assert "ETag" not in response

    def test_response_no_store_is_respected(self, policy: ETagPolicy) -> None:
        response = HttpETagMiddleware(_json_view(Cache_Control="no-store"))(_request(user=_User(1)))

        assert "ETag" not in response
        assert response["Cache-Control"] == "no-store"

    @pytest.mark.parametrize(("status", "content_type"), [(404, "application/json"), (200, "text/html")])
    def test_non_cacheable_responses_are_untouched(self, policy: ETagPolicy, status: int, content_type: str) -> None:
        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("x", status=status, content_type=content_type)

        response = HttpETagMiddleware(view)(_request(user=_User(1)))

        assert response.status_code == status
        assert "ETag" not in response

    def test_streaming_sse_response_is_untouched(self, policy: ETagPolicy) -> None:
        """SSE / 流式响应不能被 304 短路掐掉，也不能加 ETag。"""

        def view(request: HttpRequest) -> StreamingHttpResponse:
            return StreamingHttpResponse(iter([b"data: ping\n\n"]), content_type="text/event-stream")

        response = HttpETagMiddleware(view)(_request(user=_User(1)))

        assert isinstance(response, StreamingHttpResponse)
        assert response.status_code == 200
        assert "ETag" not in response

    def test_empty_version_stamp_falls_back_to_plain_request(self) -> None:
        register_etag_policy(ETagPolicy(path_prefix=_LIST_PATH, version=lambda: "", allow_pre_view_short_circuit=True))
        view = MagicMock(wraps=_json_view())

        response = HttpETagMiddleware(view)(_request(user=_User(1), if_none_match="*"))

        assert response.status_code == 200
        assert "ETag" not in response
        view.assert_called_once()

    def test_version_stamp_error_falls_back_to_plain_request(self) -> None:
        def broken() -> str:
            raise DatabaseError("boom")

        register_etag_policy(ETagPolicy(path_prefix=_LIST_PATH, version=broken, allow_pre_view_short_circuit=True))
        view = MagicMock(wraps=_json_view())

        response = HttpETagMiddleware(view)(_request(user=_User(1), if_none_match="*"))

        assert response.status_code == 200
        assert "ETag" not in response
        view.assert_called_once()


class TestCallerResolution:
    def test_session_user_is_used_without_touching_jwt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        authenticator = MagicMock(side_effect=AssertionError("已认证的 request.user 不应再走 JWT"))
        monkeypatch.setattr(mw_module, "_authenticator", lambda: authenticator)

        assert resolve_caller(_request(user=_User(5))) is not None
        authenticator.assert_not_called()

    def test_bearer_request_reuses_the_project_authenticator(self, monkeypatch: pytest.MonkeyPatch) -> None:
        authenticator = MagicMock(return_value=_User(9))
        monkeypatch.setattr(mw_module, "_authenticator", lambda: authenticator)

        caller = resolve_caller(_request(authorization="Bearer tok-1"))

        assert caller is not None
        assert caller.pk == 9
        authenticator.assert_called_once()

    def test_bearer_request_without_token_is_not_authenticated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        authenticator = MagicMock(return_value=None)
        monkeypatch.setattr(mw_module, "_authenticator", lambda: authenticator)

        assert resolve_caller(_request(authorization="Bearer stale")) is None

    def test_scope_override_is_used_by_the_middleware(self) -> None:
        register_etag_policy(
            ETagPolicy(
                path_prefix=_LIST_PATH,
                version=lambda: "v1",
                scope=lambda request, caller: f"u{caller.pk}:org=limited",
                allow_pre_view_short_circuit=True,
            )
        )
        etag = build_etag("v1", "u1:org=limited", _request())
        default_scope_etag = build_etag("v1", "u1", _request())

        response = HttpETagMiddleware(_json_view())(_request(user=_User(1), if_none_match=etag))
        stale = HttpETagMiddleware(_json_view())(_request(user=_User(1), if_none_match=default_scope_etag))

        assert response.status_code == 304
        assert response.content == b""
        assert response["ETag"] == etag
        assert stale.status_code == 200
        assert stale.content == b'[{"id":1}]'


class TestAsyncChain:
    def test_instance_is_marked_coroutine_on_async_chain(self) -> None:
        async def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok", content_type="application/json")

        assert inspect.iscoroutinefunction(HttpETagMiddleware(view)) is True
        assert inspect.iscoroutinefunction(HttpETagMiddleware(_json_view())) is False

    @pytest.mark.asyncio
    async def test_async_chain_short_circuits_before_the_view(self, policy: ETagPolicy) -> None:
        called: list[HttpRequest] = []

        async def view(request: HttpRequest) -> HttpResponse:
            called.append(request)
            return HttpResponse("[]", content_type="application/json")

        etag = build_etag("v1", "u1", _request())
        response = await HttpETagMiddleware(view)(_request(user=_User(1), if_none_match=etag))

        assert response.status_code == 304
        assert called == []

    @pytest.mark.asyncio
    async def test_async_chain_attaches_headers_on_200(self, policy: ETagPolicy) -> None:
        async def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse('[{"id":1}]', content_type="application/json")

        response = await HttpETagMiddleware(view)(_request(user=_User(1)))

        assert response.status_code == 200
        assert response["ETag"] == build_etag("v1", "u1", _request())
        assert inspect.iscoroutinefunction(HttpETagMiddleware(view)) is True


@pytest.fixture
def locmem_cache(settings: Any) -> Any:
    """把缓存换成进程内 locmem：版本戳用例不碰共享 Redis。"""
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "etag-version-stamp-test",
        }
    }
    cache.clear()
    yield
    cache.clear()


class TestAggregateVersionStamp:
    def test_loader_runs_once_per_ttl(self, locmem_cache: None) -> None:
        loader = MagicMock(return_value="stamp-1")

        assert aggregate_version_stamp("etag:test:cases", loader, ttl=30) == "stamp-1"
        assert aggregate_version_stamp("etag:test:cases", loader, ttl=30) == "stamp-1"
        loader.assert_called_once()

    def test_empty_cache_key_always_reads(self, locmem_cache: None) -> None:
        loader = MagicMock(return_value="stamp-1")

        aggregate_version_stamp("", loader)
        aggregate_version_stamp("", loader)

        assert loader.call_count == 2

    def test_empty_stamp_is_not_cached(self, locmem_cache: None) -> None:
        loader = MagicMock(side_effect=["", "stamp-2"])

        assert aggregate_version_stamp("etag:test:courts", loader, ttl=30) == ""
        assert aggregate_version_stamp("etag:test:courts", loader, ttl=30) == "stamp-2"

    def test_cache_failure_falls_back_to_loader(self, locmem_cache: None, monkeypatch: pytest.MonkeyPatch) -> None:
        """缓存层抖动时直接查 loader：宁可多一条 SQL，也不能拿旧版本戳报 304。"""

        class _BrokenCache:
            def get(self, key: str, default: Any = None, version: Any = None) -> Any:
                raise OSError("redis down")

            def set(self, key: str, value: Any, timeout: Any = None, version: Any = None) -> None:
                raise OSError("redis down")

        monkeypatch.setattr("django.core.cache.cache", _BrokenCache())
        loader = MagicMock(return_value="stamp-3")

        assert aggregate_version_stamp("etag:test:cases", loader, ttl=30) == "stamp-3"
        loader.assert_called_once()
