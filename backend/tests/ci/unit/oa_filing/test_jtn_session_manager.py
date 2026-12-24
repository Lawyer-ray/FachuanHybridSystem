"""JtnSessionManager 单测（离线：httpx.MockTransport，无网络、无真实浏览器）。

覆盖 WP-01 验收四项：
1. 缓存有效直接放行且不重复写盘；
2. 缓存失效 → 网关回调 → 飞连一键登录 → 账密 POST → 校验 save_cookies 落盘且含
   ims.jtn.com 域 cookie；
3. 本机飞连不可用（ConnectError / token=None）返回可读错误，账密错误不被吞；
4. save_cookies 原子写盘（replace 失败不损坏原文件，权限 0600）。
另覆盖：cookie 导出保留 domain/path、按事件循环隔离的账号锁（跨 loop 不复用
asyncio.Lock）、纯 HTTP 刷新失败返回 None 不抛。
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from apps.oa_filing.services.oa_scripts.jtn import session_manager as sm_mod
from apps.oa_filing.services.oa_scripts.jtn.auth.service import JtnAuthService
from apps.oa_filing.services.oa_scripts.jtn.http_session import export_client_cookies, flatten_ims_cookies
from apps.oa_filing.services.oa_scripts.jtn.session_manager import (
    JtnSessionExpiredError,
    JtnSessionManager,
    business_page_is_ready,
    default_session_is_ready,
)

_PROBE_URL = "https://ims.jtn.com/project/index.aspx?FirstModel=PROJECT&SecondModel=PROJECT002"
_SSO_AUTHORIZE_URL = "https://access.jtn.com/api/oidc/authorize?client_id=FakeClient"
_SSO_PORTAL_LOGIN_URL = "https://access.jtn.com/login?next=%2Fapi%2Foidc%2Fauthorize"
_GATEWAY_CALLBACK_URL = "https://ims.jtn.com/corplink/agw/callback?code=fake-code"
_APP_LOGIN_URL = "https://ims.jtn.com/member/login.aspx?rurl=https%3a%2f%2fims.jtn.com%2fproject"
_GOOD_TOKEN = "good-token"
_ACCOUNT = "test-oa-account"
_PASSWORD = "secret-password-value"  # pragma: allowlist secret


def _list_page_html() -> str:
    return (
        "<html><body><form id='aspnetForm'>"
        '<input type="hidden" id="__VIEWSTATE" value="VS-FAKE" />'
        "</form></body></html>"
    )


def _app_login_page_html() -> str:
    return (
        "<html><body><form>"
        '<input type="hidden" name="CSRFToken" value="csrf-1" />'
        '<input name="userid"><input name="password">'
        "</form></body></html>"
    )


class _FakeAuth:
    """真实 JtnAuthService 的最小替身：带 str 类型账密 + 内存 cookie 存储。"""

    def __init__(self, cookies: list[dict[str, Any]] | None = None) -> None:
        self._account = _ACCOUNT
        self._password = _PASSWORD  # pragma: allowlist secret
        self._cookies = list(cookies or [])
        self.saved: list[list[dict[str, Any]]] = []

    def load_cookies(self) -> list[dict[str, Any]] | None:
        return list(self._cookies) if self._cookies else None

    def save_cookies(self, cookies: list[dict[str, Any]]) -> None:
        self.saved.append(list(cookies))
        self._cookies = list(cookies)


class _SelfHealServer:
    """模拟飞连网关 + SSO 门户 + OA 应用层三层会话语义的最小 MockTransport。

    - 门户：`sso=ok`（access.jtn.com 域）；缺失时 authorize 弹门户登录页；
    - 网关：`corplink_at`；回调 302 下发网关 token 后回跳业务页；
    - 应用层：`ASP.NET_SessionId=ok123`；缺失时弹 member/login.aspx 账密表单。
    """

    def __init__(self, *, wrong_password: bool = False, gateway_dead: bool = False) -> None:
        self.wrong_password = wrong_password
        self.gateway_dead = gateway_dead
        self.probe_gets: list[str] = []
        self.quick_login_calls: list[dict[str, Any]] = []
        self.login_posts: list[dict[str, list[str]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        cookie = request.headers.get("cookie", "")
        parsed = urlparse(str(request.url))
        host, path = parsed.netloc, parsed.path

        if "api/quick-login" in path:
            body = request.read()
            payload = json.loads(body) if body else {}
            self.quick_login_calls.append(
                {
                    "payload": payload,
                    "csrf": request.headers.get("csrf-token", ""),
                    "os": parse_qs(parsed.query).get("os"),
                }
            )
            if payload.get("token") != _GOOD_TOKEN or not request.headers.get("csrf-token", ""):
                return httpx.Response(200, json={"code": 194008, "message": "当前登录方式未开启"})
            return httpx.Response(
                200,
                headers=[("Set-Cookie", "sso=ok; Domain=access.jtn.com; Path=/")],
                json={"code": 0, "data": {"result": "success"}},
            )

        if "api/oidc/authorize" in path:
            if "sso=ok" in cookie:
                return httpx.Response(302, headers=[("Location", _GATEWAY_CALLBACK_URL)])
            return httpx.Response(302, headers=[("Location", _SSO_PORTAL_LOGIN_URL)])

        if host == "access.jtn.com":
            return httpx.Response(
                200,
                headers=[
                    ("Set-Cookie", "csrf-token=portalc; Domain=access.jtn.com; Path=/"),
                    ("Set-Cookie", "session=anon; Domain=access.jtn.com; Path=/"),
                ],
                text="<html>portal login SPA</html>",
            )

        if "corplink/agw" in path:
            if self.gateway_dead:
                return httpx.Response(200, text="<html>gateway stuck</html>")
            return httpx.Response(
                302,
                headers=[
                    ("Set-Cookie", "corplink_at=fresh; Path=/"),
                    ("Set-Cookie", "corplink_it=fresh2; Path=/"),
                    ("Location", _PROBE_URL),
                ],
            )

        if "member/login.aspx" in path:
            if request.method == "POST":
                posted = dict(parse_qs(request.content.decode()).items())
                self.login_posts.append(posted)
                if self.wrong_password:
                    return httpx.Response(
                        200,
                        text='<input name="userid"><input name="password">账号或密码错误',
                    )
                return httpx.Response(
                    302,
                    headers=[
                        ("Set-Cookie", "ASP.NET_SessionId=ok123; Path=/"),
                        ("Location", _PROBE_URL),
                    ],
                )
            return httpx.Response(200, text=_app_login_page_html())

        if request.method == "GET" and path.startswith("/project/"):
            self.probe_gets.append(str(request.url))
            if "ASP.NET_SessionId=ok123" in cookie:
                return httpx.Response(200, text=_list_page_html())
            if "corplink_at=" in cookie:
                return httpx.Response(302, headers=[("Location", _APP_LOGIN_URL)])
            return httpx.Response(302, headers=[("Location", _SSO_AUTHORIZE_URL)])

        return httpx.Response(200, text="<html>other page</html>")


class _FakeAsyncClient:
    """替换 httpx.AsyncClient 的最小替身：get 直接抛 ConnectError。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _ = args
        _ = kwargs

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def get(self, url: str) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=httpx.Request("GET", url))


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        follow_redirects=True,
        timeout=5,
        trust_env=False,
        transport=httpx.MockTransport(handler),
    )


def _stale_cookies() -> list[dict[str, Any]]:
    return [
        {"name": "ASP.NET_SessionId", "value": "stale", "domain": "ims.jtn.com", "path": "/", "expires": -1},
        {"name": "corplink_at", "value": "stale-gw", "domain": ".ims.jtn.com", "path": "/", "expires": -1},
        {"name": "corplink_it", "value": "stale-gw2", "domain": ".ims.jtn.com", "path": "/", "expires": -1},
        {"name": "session", "value": "stale-flat", "domain": "", "path": "/", "expires": -1},
        {"name": "csrf-token", "value": "stale-flat", "domain": "", "path": "/", "expires": -1},
    ]


class TestValidCachedSession:
    @pytest.mark.asyncio
    async def test_valid_cached_session_passes_without_saving(self) -> None:
        """①缓存有效直接放行，不触发飞连/账密，也不重复写盘。"""
        server = _SelfHealServer()
        auth = _FakeAuth(
            [{"name": "ASP.NET_SessionId", "value": "ok123", "domain": "ims.jtn.com", "path": "/", "expires": -1}]
        )
        manager = JtnSessionManager(auth)

        async with _client(server.handler) as client:
            resp = await manager.ensure_client_session(
                client, probe_url=_PROBE_URL, is_ready=default_session_is_ready
            )

        assert resp.status_code == 200
        assert "__VIEWSTATE" in resp.text
        assert server.probe_gets == [_PROBE_URL]
        assert server.quick_login_calls == []
        assert server.login_posts == []
        assert auth.saved == []

    @pytest.mark.asyncio
    async def test_cached_scoped_cookies_are_injected_before_first_request(self) -> None:
        """缓存注入必须保留 domain，否则同名 cookie 会互相覆盖。"""
        server = _SelfHealServer()
        auth = _FakeAuth(
            [
                {"name": "ASP.NET_SessionId", "value": "ok123", "domain": "ims.jtn.com", "path": "/"},
                {"name": "unused", "value": "x", "domain": "example.com", "path": "/"},
            ]
        )
        manager = JtnSessionManager(auth)

        async with _client(server.handler) as client:
            await manager.ensure_client_session(client, probe_url=_PROBE_URL, is_ready=default_session_is_ready)
            exported = export_client_cookies(client)

        session_cookie = next(c for c in exported if c["name"] == "ASP.NET_SessionId")
        assert session_cookie["domain"] == "ims.jtn.com"
        assert session_cookie["path"] == "/"
        unused_cookie = next(c for c in exported if c["name"] == "unused")
        assert unused_cookie["domain"] == "example.com"


class TestSelfHealAndPersist:
    @pytest.mark.asyncio
    async def test_gateway_callback_quick_login_form_login_and_save_cookies(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """②缓存失效 → 网关回调 → 飞连一键登录 → 账密 POST → 成功落盘 ims.jtn.com cookie。"""
        server = _SelfHealServer()
        auth = _FakeAuth(_stale_cookies())
        manager = JtnSessionManager(auth)
        token_fetcher = AsyncMock(return_value=_GOOD_TOKEN)

        caplog.set_level("DEBUG")
        async with _client(server.handler) as client:
            resp = await manager.ensure_client_session(
                client,
                probe_url=_PROBE_URL,
                is_ready=default_session_is_ready,
                quick_login_token_fetcher=token_fetcher,
            )

        assert resp.status_code == 200
        assert "__VIEWSTATE" in resp.text
        # 飞连门户一键登录：os=web + csrf 头 + 一次性 token
        assert len(server.quick_login_calls) == 1
        quick_call = server.quick_login_calls[0]
        assert quick_call["os"] == ["web"]
        assert quick_call["payload"] == {"token": _GOOD_TOKEN, "login_scene": "feilian"}
        assert quick_call["csrf"]
        # 应用层账密 POST：CSRFToken 来自登录页表单
        assert len(server.login_posts) == 1
        login = server.login_posts[0]
        assert login["userid"] == [_ACCOUNT]
        assert login["password"] == [_PASSWORD]
        assert login["CSRFToken"] == ["csrf-1"]
        # 自愈成功立即落盘：含 ims.jtn.com 域应用会话 cookie
        assert len(auth.saved) == 1
        saved = auth.saved[0]
        app_cookie = next(c for c in saved if c["name"] == "ASP.NET_SessionId")
        assert app_cookie["value"] == "ok123"
        assert app_cookie["domain"] == "ims.jtn.com"
        assert app_cookie["path"] == "/"
        # 门户与网关域 cookie 一并持久化（下次请求免再跑多轮自愈）
        assert any(c["name"] == "sso" and c["value"] == "ok" for c in saved)
        assert any(c["name"] == "corplink_at" and c["value"] == "fresh" for c in saved)
        # 日志不得泄露密码或 token
        assert _PASSWORD not in caplog.text
        assert _GOOD_TOKEN not in caplog.text

    @pytest.mark.asyncio
    async def test_self_heal_saves_even_when_jar_changed_without_healed_flag(self) -> None:
        """服务端在首轮响应就下发新 cookie（如会话轮换）时也要落盘。"""
        auth = _FakeAuth(
            [{"name": "ASP.NET_SessionId", "value": "ok123", "domain": "ims.jtn.com", "path": "/", "expires": -1}]
        )
        manager = JtnSessionManager(auth)

        def handler(request: httpx.Request) -> httpx.Response:
            if "project/index.aspx" in str(request.url):
                return httpx.Response(
                    200,
                    headers=[("Set-Cookie", "ASP.NET_SessionId=rotated; Path=/; Max-Age=3600")],
                    text=_list_page_html(),
                )
            return httpx.Response(200, text="ok")

        async with _client(handler) as client:
            await manager.ensure_client_session(client, probe_url=_PROBE_URL, is_ready=default_session_is_ready)

        assert len(auth.saved) == 1
        saved = auth.saved[0]
        assert any(
            c["name"] == "ASP.NET_SessionId" and c["domain"] == "ims.jtn.com" for c in saved
        )
        assert any(c["value"] == "rotated" for c in saved)


class TestFailuresNotSwallowed:
    @pytest.mark.asyncio
    async def test_fetch_local_token_returns_none_on_connect_error(self) -> None:
        """本机飞连客户端不可达（ConnectError）→ 返回 None，不抛异常。"""
        with patch.object(sm_mod.httpx, "AsyncClient", _FakeAsyncClient):
            assert await sm_mod._fetch_local_quick_login_token() is None

    @pytest.mark.asyncio
    async def test_portal_login_without_local_client_raises_readable_error(self) -> None:
        """③飞连客户端不可用：可读的错误提示，且不吞掉『飞连客户端不可用』语义。"""
        server = _SelfHealServer()
        auth = _FakeAuth(_stale_cookies())
        manager = JtnSessionManager(auth)

        with patch.object(sm_mod, "_fetch_local_quick_login_token", AsyncMock(return_value=None)):
            async with _client(server.handler) as client:
                with pytest.raises(RuntimeError) as excinfo:
                    await manager.ensure_client_session(
                        client, probe_url=_PROBE_URL, is_ready=default_session_is_ready
                    )

        message = str(excinfo.value)
        assert "飞连客户端不可用" in message
        assert "一键登录" in message
        assert auth.saved == []

    @pytest.mark.asyncio
    async def test_wrong_password_raises_account_error(self) -> None:
        """账密错误必须原样抛出，不能被飞连/会话循环错误盖住。"""
        server = _SelfHealServer(wrong_password=True)
        auth = _FakeAuth(_stale_cookies())
        manager = JtnSessionManager(auth)
        token_fetcher = AsyncMock(return_value=_GOOD_TOKEN)

        async with _client(server.handler) as client:
            with pytest.raises(RuntimeError, match="账号或密码错误"):
                await manager.ensure_client_session(
                    client,
                    probe_url=_PROBE_URL,
                    is_ready=default_session_is_ready,
                    quick_login_token_fetcher=token_fetcher,
                )

        assert len(server.login_posts) == 1
        assert auth.saved == []

    @pytest.mark.asyncio
    async def test_gateway_dead_loop_raises_session_expired(self) -> None:
        """网关死拦多轮后抛 JtnSessionExpiredError（供 case_guid 转 _SessionExpiredError）。"""
        server = _SelfHealServer(gateway_dead=True)
        auth = _FakeAuth(_stale_cookies())
        manager = JtnSessionManager(auth)
        token_fetcher = AsyncMock(return_value=_GOOD_TOKEN)

        with patch.object(sm_mod, "_SESSION_ROUND_GAP_SECONDS", 0):
            async with _client(server.handler) as client:
                with pytest.raises(JtnSessionExpiredError, match="会话无法建立"):
                    await manager.ensure_client_session(
                        client,
                        probe_url=_PROBE_URL,
                        is_ready=default_session_is_ready,
                        quick_login_token_fetcher=token_fetcher,
                    )

    @pytest.mark.asyncio
    async def test_refresh_cookies_headless_returns_none_on_failure(self) -> None:
        """纯 HTTP 刷新失败返回 None（不弹浏览器、不向外抛），供 Playwright 回落扫码。"""
        server = _SelfHealServer(wrong_password=True)
        auth = _FakeAuth(_stale_cookies())
        manager = JtnSessionManager(auth)

        def build_client(*, cookies: dict[str, str] | None = None) -> httpx.AsyncClient:
            assert cookies is None
            return _client(server.handler)

        with (
            patch.object(manager, "_build_client", side_effect=build_client),
            patch.object(sm_mod, "_fetch_local_quick_login_token", AsyncMock(return_value=_GOOD_TOKEN)),
            patch.object(sm_mod, "_SESSION_ROUND_GAP_SECONDS", 0),
        ):
            result = await manager.refresh_cookies_headless()

        assert result is None

    @pytest.mark.asyncio
    async def test_refresh_cookies_headless_returns_cookies_on_success(self) -> None:
        """纯 HTTP 刷新成功返回新 cookies（含 ims.jtn.com 域）。"""
        server = _SelfHealServer()
        auth = _FakeAuth(_stale_cookies())
        manager = JtnSessionManager(auth)

        def build_client(*, cookies: dict[str, str] | None = None) -> httpx.AsyncClient:
            assert cookies is None
            return _client(server.handler)

        with (
            patch.object(manager, "_build_client", side_effect=build_client),
            patch.object(sm_mod, "_fetch_local_quick_login_token", AsyncMock(return_value=_GOOD_TOKEN)),
            patch.object(sm_mod, "_SESSION_ROUND_GAP_SECONDS", 0),
        ):
            cookies = await manager.refresh_cookies_headless(probe_url=_PROBE_URL, is_ready=default_session_is_ready)

        assert cookies is not None
        assert any(c["name"] == "ASP.NET_SessionId" and c["domain"] == "ims.jtn.com" for c in cookies)
        assert len(auth.saved) >= 1


class TestAtomicCookieSave:
    def _auth(self, tmp_path: Path) -> JtnAuthService:
        auth = JtnAuthService(_ACCOUNT, _PASSWORD)
        auth._cookie_path = tmp_path / "jtn_cookies_test.json"
        return auth

    def test_atomic_save_keeps_original_when_replace_fails(self, tmp_path: Path) -> None:
        """④replace 失败时原文件不被损坏，临时文件被清理。"""
        auth = self._auth(tmp_path)
        original = [
            {"name": "ASP.NET_SessionId", "value": "old", "domain": "ims.jtn.com", "path": "/", "expires": -1}
        ]
        auth.save_cookies(original)
        raw_before = auth._cookie_path.read_text(encoding="utf-8")

        with patch("apps.oa_filing.services.oa_scripts.jtn.auth.service.os.replace", side_effect=OSError("disk full")):
            with pytest.raises(OSError, match="disk full"):
                auth.save_cookies(
                    [
                        {
                            "name": "ASP.NET_SessionId",
                            "value": "new",
                            "domain": "ims.jtn.com",
                            "path": "/",
                            "expires": -1,
                        }
                    ]
                )

        assert auth._cookie_path.read_text(encoding="utf-8") == raw_before
        assert json.loads(raw_before)[0]["value"] == "old"
        leftovers = [p.name for p in tmp_path.iterdir() if p != auth._cookie_path]
        assert leftovers == []

    def test_save_uses_0600_and_valid_json(self, tmp_path: Path) -> None:
        auth = self._auth(tmp_path)
        cookies = [
            {"name": "ASP.NET_SessionId", "value": "ok123", "domain": "ims.jtn.com", "path": "/", "expires": -1}
        ]

        auth.save_cookies(cookies)

        assert json.loads(auth._cookie_path.read_text(encoding="utf-8")) == cookies
        assert (auth._cookie_path.stat().st_mode & 0o777) == 0o600

    def test_load_cookies_reads_atomic_file_and_filters_expired(self, tmp_path: Path) -> None:
        auth = self._auth(tmp_path)
        auth.save_cookies(
            [
                {"name": "valid", "value": "v", "domain": "ims.jtn.com", "path": "/", "expires": -1},
                {"name": "expired", "value": "e", "domain": "ims.jtn.com", "path": "/", "expires": 1},
            ]
        )

        loaded = auth.load_cookies()

        assert loaded is not None
        assert [c["name"] for c in loaded] == ["valid"]


class TestCookieExportHelpers:
    def test_export_preserves_domain_and_path_and_dedupes(self) -> None:
        client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        )
        try:
            client.cookies.set("ASP.NET_SessionId", "a", domain="ims.jtn.com", path="/")
            client.cookies.set("sso", "ok", domain=".access.jtn.com", path="/portal")
            exported = export_client_cookies(client)  # type: ignore[arg-type]
        finally:
            client.close()

        assert {(c["name"], c["domain"], c["path"]) for c in exported} == {
            ("ASP.NET_SessionId", "ims.jtn.com", "/"),
            ("sso", ".access.jtn.com", "/portal"),
        }
        assert all(c["expires"] == -1 for c in exported)

    def test_export_restores_domain_for_unscoped_flat_cookies(self) -> None:
        """扁平 dict 注入的 httpx cookie 没有 domain：落盘前按名还原，否则 Playwright 拒收。"""
        client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
            cookies={"session": "flat", "ASP.NET_SessionId": "flat2"},
        )
        try:
            client.cookies.set("corplink_at", "gw", domain=".ims.jtn.com", path="/")
            exported = export_client_cookies(client)  # type: ignore[arg-type]
        finally:
            client.close()

        by_name = {c["name"]: c for c in exported}
        assert by_name["session"]["domain"] == "access.jtn.com"
        assert by_name["ASP.NET_SessionId"]["domain"] == "ims.jtn.com"
        assert by_name["corplink_at"]["domain"] == ".ims.jtn.com"
        assert all(c["domain"] for c in exported)

    def test_export_prefers_scoped_cookie_over_inferred(self) -> None:
        """同名域 scoped cookie 优先：推断值不得覆盖响应 Set-Cookie 下发的真实域值。"""
        client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
            cookies={"session": "stale-flat"},
        )
        try:
            client.cookies.set("session", "fresh", domain="access.jtn.com", path="/")
            exported = export_client_cookies(client)  # type: ignore[arg-type]
        finally:
            client.close()

        assert [(c["name"], c["domain"], c["value"]) for c in exported] == [
            ("session", "access.jtn.com", "fresh")
        ]

    def test_export_dedupes_dotted_and_inferred_domain(self) -> None:
        """httpx 存 `.access.jtn.com`、推断值是 `access.jtn.com`：同名同路径应去重。"""
        client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
            cookies={"session": "stale-flat"},
        )
        try:
            client.cookies.set("session", "fresh", domain=".access.jtn.com", path="/")
            exported = export_client_cookies(client)  # type: ignore[arg-type]
        finally:
            client.close()

        assert [(c["name"], c["value"]) for c in exported] == [("session", "fresh")]
        assert exported[0]["domain"] == ".access.jtn.com"

    def test_flatten_ims_cookies_filters_other_domains(self) -> None:
        flat = flatten_ims_cookies(
            [
                {"name": "ASP.NET_SessionId", "value": "s1", "domain": "ims.jtn.com", "path": "/"},
                {"name": "sso", "value": "ok", "domain": ".access.jtn.com", "path": "/"},
                {"name": "sub", "value": "v", "domain": ".ims.jtn.com", "path": "/"},
                {"name": "", "value": "ignored", "domain": "ims.jtn.com", "path": "/"},
            ]
        )
        assert flat == {"ASP.NET_SessionId": "s1", "sub": "v"}

    def test_business_page_is_ready_rejects_login_and_gateway(self) -> None:
        ok = httpx.Response(200, text="<html>resource</html>", request=httpx.Request("GET", "https://ims.jtn.com/a.js"))
        portal = httpx.Response(
            200, text="<html>sso</html>", request=httpx.Request("GET", "https://access.jtn.com/login")
        )
        assert business_page_is_ready(ok) is True
        assert business_page_is_ready(portal) is False


class TestPerLoopLock:
    def test_same_manager_usable_across_independent_event_loops(self) -> None:
        """ScriptExecutorService 每次 run_coro_sync 新建 loop：账号锁不能跨 loop 复用。"""
        server = _SelfHealServer()
        auth = _FakeAuth(
            [{"name": "ASP.NET_SessionId", "value": "ok123", "domain": "ims.jtn.com", "path": "/", "expires": -1}]
        )
        manager = JtnSessionManager(auth)

        async def _once() -> int:
            async with _client(server.handler) as client:
                resp = await manager.ensure_client_session(
                    client, probe_url=_PROBE_URL, is_ready=default_session_is_ready
                )
                return resp.status_code

        assert asyncio.run(_once()) == 200
        assert asyncio.run(_once()) == 200
        assert len(server.probe_gets) == 2

    def test_lock_keyed_by_loop_and_account(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            lock_a = sm_mod._get_account_lock(loop, "account-a")
            lock_a_again = sm_mod._get_account_lock(loop, "account-a")
            lock_b = sm_mod._get_account_lock(loop, "account-b")
            assert lock_a is lock_a_again
            assert lock_a is not lock_b
        finally:
            loop.close()
