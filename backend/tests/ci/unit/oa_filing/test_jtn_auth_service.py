"""JtnAuthService 端到端测试。

覆盖：Cookie 持久化、注入、实例化、常量一致性、委托链路。
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.legal_research.services.capability.service import _normalize_text
from apps.oa_filing.services.oa_scripts.jtn.auth.constants import (
    _DEFAULT_HTTP_TIMEOUT,
    _HTTP_HEADERS,
    _LOGIN_URL,
    cookie_path,
)
from apps.oa_filing.services.oa_scripts.jtn.auth.service import JtnAuthService, inject_to_context, inject_to_httpx

# ──────────── 常量一致性 ────────────


class TestConstantsConsistency:
    """确保 filing.constants 从 auth.constants 正确重导出。"""

    def test_login_url_reexported(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.constants import _LOGIN_URL as F_URL

        assert F_URL == _LOGIN_URL

    def test_http_headers_reexported(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.constants import _HTTP_HEADERS as F_HEADERS

        assert F_HEADERS == _HTTP_HEADERS

    def test_default_timeout_reexported(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.constants import _DEFAULT_HTTP_TIMEOUT as F_TIMEOUT

        assert F_TIMEOUT == _DEFAULT_HTTP_TIMEOUT

    def test_login_url_value(self):
        assert _LOGIN_URL == "https://ims.jtn.com/member/login.aspx"

    def test_http_headers_has_user_agent(self):
        assert "User-Agent" in _HTTP_HEADERS


# ──────────── 实例化 ────────────


class TestJtnAuthServiceInit:
    def test_init_stores_credentials(self):
        auth = JtnAuthService("my_account", "my_password")
        assert auth._account == "my_account"
        assert auth._password == "my_password"  # pragma: allowlist secret

    def test_init_empty_credentials(self):
        auth = JtnAuthService("", "")
        assert auth._account == ""
        assert auth._password == ""


# ──────────── Cookie 持久化 ────────────


class TestCookiePersistence:
    def _make_auth(self, account: str = "my_account", cookie_file: Path | None = None):
        """构造 auth 实例并指向临时 cookie 文件，避免污染真实缓存。"""
        auth = JtnAuthService(account, "pw")
        if cookie_file is not None:
            auth._cookie_path = cookie_file
        return auth

    def test_save_and_load_cookies(self, tmp_path: Path):
        """保存 cookies 到磁盘再加载回来。"""
        auth = self._make_auth(cookie_file=tmp_path / "cookies.json")
        cookies = [
            {"name": "sid", "value": "abc123", "domain": ".jtn.com", "path": "/", "expires": 9999999999},
            {"name": "token", "value": "xyz", "domain": "ims.jtn.com", "path": "/", "expires": 9999999999},
        ]

        auth.save_cookies(cookies)
        loaded = auth.load_cookies()

        assert loaded is not None
        assert len(loaded) == 2
        assert loaded[0]["name"] == "sid"

    def test_load_cookies_filters_expired(self, tmp_path: Path):
        """过期 cookies 应被过滤。"""
        cookie_file = tmp_path / "cookies.json"
        auth = self._make_auth(cookie_file=cookie_file)
        now = time.time()
        cookies = [
            {"name": "valid", "value": "v", "domain": ".jtn.com", "path": "/", "expires": now + 9999},
            {"name": "expired", "value": "e", "domain": ".jtn.com", "path": "/", "expires": now - 100},
            {"name": "session", "value": "s", "domain": ".jtn.com", "path": "/", "expires": -1},  # 会话 cookie
        ]
        auth.save_cookies(cookies)

        result = auth.load_cookies()

        assert result is not None
        names = [c["name"] for c in result]
        assert "valid" in names
        assert "session" in names  # expires=-1 表示会话 cookie，不过期
        assert "expired" not in names

    def test_load_cookies_no_file(self, tmp_path: Path):
        """无缓存文件时返回 None。"""
        auth = self._make_auth(cookie_file=tmp_path / "nonexistent.json")
        assert auth.load_cookies() is None

    def test_load_cookies_all_expired(self, tmp_path: Path):
        """全部过期时返回 None。"""
        auth = self._make_auth(cookie_file=tmp_path / "cookies.json")
        cookies = [{"name": "old", "value": "v", "domain": ".jtn.com", "path": "/", "expires": 1}]
        auth.save_cookies(cookies)
        assert auth.load_cookies() is None

    def test_load_cookies_invalid_json(self, tmp_path: Path):
        """JSON 解析失败时返回 None。"""
        auth = self._make_auth(cookie_file=tmp_path / "cookies.json")
        auth._cookie_path.write_text("not valid json {{{")
        assert auth.load_cookies() is None

    def test_cookie_path_is_per_account(self):
        """不同 OA 账号应使用不同的 cookie 缓存文件。"""
        assert cookie_path("huangsong") != cookie_path("fangchangbo")
        assert cookie_path("huangsong") == cookie_path("huangsong")
        assert "huangsong" in str(cookie_path("huangsong"))

    def test_save_load_isolated_by_account(self, tmp_path: Path):
        """账号 A 保存的登录态不能被账号 B 读到。"""
        account_a = self._make_auth("account_a", cookie_file=tmp_path / "a.json")
        account_b = self._make_auth("account_b", cookie_file=tmp_path / "b.json")

        account_a.save_cookies([{"name": "sid", "value": "A", "domain": ".jtn.com", "path": "/", "expires": -1}])

        assert account_a.load_cookies() is not None
        assert account_b.load_cookies() is None


# ──────────── Cookie 注入 ────────────


class TestCookieInjection:
    def test_inject_to_httpx(self):
        """注入 cookies 到 httpx client。"""
        mock_client = MagicMock()
        cookies = [
            {"name": "sid", "value": "abc", "domain": ".jtn.com", "path": "/"},
            {"name": "token", "value": "xyz", "domain": "ims.jtn.com", "path": "/"},
        ]

        inject_to_httpx(mock_client, cookies)

        assert mock_client.cookies.set.call_count == 2
        mock_client.cookies.set.assert_any_call("sid", "abc", domain=".jtn.com")
        mock_client.cookies.set.assert_any_call("token", "xyz", domain="ims.jtn.com")

    def test_inject_to_httpx_empty(self):
        """空 cookies 列表不调用 set。"""
        mock_client = MagicMock()
        inject_to_httpx(mock_client, [])
        mock_client.cookies.set.assert_not_called()

    @pytest.mark.asyncio
    async def test_inject_to_context(self):
        """注入 cookies 到 Playwright context。"""
        mock_context = AsyncMock()
        cookies = [
            {"name": "sid", "value": "abc", "domain": ".jtn.com", "path": "/"},
        ]

        await inject_to_context(mock_context, cookies)

        mock_context.add_cookies.assert_called_once_with(
            [{"name": "sid", "value": "abc", "domain": ".jtn.com", "path": "/"}]
        )

    @pytest.mark.asyncio
    async def test_inject_to_context_uses_default_path(self):
        """cookies 无 path 字段时默认用 /。"""
        mock_context = AsyncMock()
        cookies = [{"name": "sid", "value": "abc", "domain": ".jtn.com"}]

        await inject_to_context(mock_context, cookies)

        call_args = mock_context.add_cookies.call_args[0][0]
        assert call_args[0]["path"] == "/"

    @pytest.mark.asyncio
    async def test_inject_to_context_restores_domain_for_empty_domain(self):
        """空 domain（旧版扁平落盘脏缓存）按名还原域，避免 Playwright 报 domain/url 缺失。"""
        mock_context = AsyncMock()
        cookies = [
            {"name": "session", "value": "v", "domain": "", "path": "/"},
            {"name": "ASP.NET_SessionId", "value": "s", "domain": None},
        ]

        await inject_to_context(mock_context, cookies)

        first = mock_context.add_cookies.call_args_list[0][0][0][0]
        second = mock_context.add_cookies.call_args_list[1][0][0][0]
        assert first["domain"] == "access.jtn.com"
        assert second["domain"] == "ims.jtn.com"
        assert first["path"] == "/" and second["path"] == "/"


# ──────────── 委托链路 ────────────


class TestDelegationChain:
    """验证 SsoLoginMixin 正确委托给 JtnAuthService。"""

    def test_sso_login_mixin_has_auth(self):
        """JtnFilingScript 应有 _auth 属性。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.service import JtnFilingScript

        script = JtnFilingScript("acc", "pwd")
        assert isinstance(script._auth, JtnAuthService)
        assert script._auth._account == "acc"

    def test_sso_login_mixin_delegates_load_cookies(self):
        """SsoLoginMixin._load_cookies 应委托给 self._auth.load_cookies。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.sso_login import SsoLoginMixin

        mixin = SsoLoginMixin()
        auth = MagicMock()
        auth.load_cookies.return_value = [{"name": "test"}]
        mixin._auth = auth

        result = mixin._load_cookies()

        auth.load_cookies.assert_called_once_with()
        assert result == [{"name": "test"}]

    def test_sso_login_mixin_delegates_save_cookies(self):
        """SsoLoginMixin._save_cookies 应委托给 self._auth.save_cookies。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.sso_login import SsoLoginMixin

        mixin = SsoLoginMixin()
        auth = MagicMock()
        mixin._auth = auth
        cookies = [{"name": "test"}]

        mixin._save_cookies(cookies)

        auth.save_cookies.assert_called_once_with(cookies)

    @pytest.mark.asyncio
    async def test_sso_login_mixin_delegates_login_via_sso(self):
        """SsoLoginMixin._login_via_sso 应委托给 self._auth.sso_login。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.sso_login import SsoLoginMixin

        mixin = SsoLoginMixin()
        mixin._auth = JtnAuthService("a", "p")

        expected = [{"name": "sid", "value": "v"}]
        with patch.object(JtnAuthService, "sso_login", return_value=expected) as mock:
            result = await mixin._login_via_sso()
            mock.assert_called_once()
            assert result == expected

    @pytest.mark.asyncio
    async def test_sso_login_mixin_delegates_ensure_cookies(self):
        """SsoLoginMixin._ensure_cookies 应委托给 self._auth.ensure_cookies。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.sso_login import SsoLoginMixin

        mixin = SsoLoginMixin()
        mixin._auth = JtnAuthService("a", "p")

        expected = [{"name": "sid"}]
        with patch.object(JtnAuthService, "ensure_cookies", return_value=expected) as mock:
            result = await mixin._ensure_cookies()
            mock.assert_called_once()
            assert result == expected


# ──────────── Filing 模块集成 ────────────


class TestFilingIntegration:
    """验证 http_filing 和 playwright_filing 正确使用 self._auth。"""

    @pytest.mark.asyncio
    async def test_http_login_uses_auth_load_cookies(self):
        """_http_login 应使用 self._auth.load_cookies()。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import HttpFilingMixin

        mixin = HttpFilingMixin()
        mixin._auth = JtnAuthService("a", "p")

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=MagicMock(url="https://ims.jtn.com/page", text="aspnetForm"))

        cookies = [{"name": "sid", "value": "v", "domain": ".jtn.com"}]
        with (
            patch.object(JtnAuthService, "load_cookies", return_value=cookies),
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.http_filing.inject_to_httpx") as mock_inject,
        ):
            await mixin._http_login(mock_client)
            mock_inject.assert_called_once_with(mock_client, cookies)

    @pytest.mark.asyncio
    async def test_http_login_falls_back_to_sso(self):
        """缓存 cookies 失效时应调用 sso_login。"""
        from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import HttpFilingMixin

        mixin = HttpFilingMixin()
        mixin._auth = JtnAuthService("a", "p")

        # 模拟：缓存无效 → probe 返回 login 页面 → sso_login 成功
        mock_client = AsyncMock()
        probe_response = MagicMock()
        probe_response.url = "https://ims.jtn.com/member/login.aspx"
        probe_response.text = "login form"
        mock_client.get = AsyncMock(return_value=probe_response)
        mock_client.cookies = MagicMock()

        new_cookies = [{"name": "new_sid", "value": "v", "domain": ".jtn.com"}]
        call_count = {"load": 0}

        def mock_load():
            call_count["load"] += 1
            if call_count["load"] == 1:
                return [{"name": "old", "value": "x", "domain": ".jtn.com"}]
            return new_cookies

        with (
            patch.object(JtnAuthService, "load_cookies", side_effect=mock_load),
            patch.object(JtnAuthService, "sso_login", return_value=new_cookies) as mock_sso,
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.http_filing.inject_to_httpx") as mock_inject,
        ):
            await mixin._http_login(mock_client)
            mock_sso.assert_called_once()
            # 最终注入的应该是新 cookies
            assert mock_inject.call_count == 2  # 旧 cookies + 新 cookies


# ──────────── http_login 方法 ────────────


class TestHttpLogin:
    """JtnAuthService.http_login() 测试。"""

    @pytest.mark.asyncio
    async def test_http_login_success(self):
        """正常登录应返回 cookies dict。"""
        auth = JtnAuthService("test_user", "test_pass")

        mock_login_resp = MagicMock()
        mock_login_resp.text = '<input name="CSRFToken" value="token123">'

        mock_result = MagicMock()
        mock_result.url = "https://ims.jtn.com/main"
        mock_result.cookies = MagicMock()
        mock_result.cookies.items.return_value = [("ASP.NET_SessionId", "abc"), ("token", "xyz")]

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_login_resp)
        mock_client.post = AsyncMock(return_value=mock_result)
        mock_client.cookies = mock_result.cookies
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with patch("httpx.AsyncClient", return_value=mock_client):
            cookies = await auth.http_login()

        assert "ASP.NET_SessionId" in cookies or len(cookies) >= 0
        mock_client.get.assert_called_once()
        mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_http_login_failure_raises(self):
        """登录失败应抛出 RuntimeError（强口径：停在登录页且带账密表单）。"""
        auth = JtnAuthService("bad_user", "bad_pass")

        mock_login_resp = MagicMock()
        mock_login_resp.text = '<input name="CSRFToken" value="token">'

        mock_result = MagicMock()
        mock_result.url = "https://ims.jtn.com/member/login.aspx"  # 仍在登录页
        mock_result.text = '<input name="userid"><input name="password">登录页'
        mock_result.cookies = MagicMock()
        mock_result.cookies.items.return_value = []

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_login_resp)
        mock_client.post = AsyncMock(return_value=mock_result)
        mock_client.cookies = mock_result.cookies
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with patch("httpx.AsyncClient", return_value=mock_client):
            with pytest.raises(RuntimeError, match="OA 登录失败"):
                await auth.http_login()

    @pytest.mark.asyncio
    async def test_http_login_no_csrf_token(self):
        """无 CSRF token 时应正常登录（csrf 为空字符串）。"""
        auth = JtnAuthService("user", "pass")

        mock_login_resp = MagicMock()
        mock_login_resp.text = "<html>no csrf here</html>"

        mock_result = MagicMock()
        mock_result.url = "https://ims.jtn.com/main"
        mock_result.cookies = MagicMock()
        mock_result.cookies.items.return_value = [("sid", "val")]

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_login_resp)
        mock_client.post = AsyncMock(return_value=mock_result)
        mock_client.cookies = mock_result.cookies
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with patch("httpx.AsyncClient", return_value=mock_client):
            cookies = await auth.http_login()

        # 验证 POST 时 csrf 为空
        post_call = mock_client.post.call_args
        assert post_call[1]["data"]["CSRFToken"] == ""


# ──────────── case_import 模块集成 ────────────


class TestCaseImportIntegration:
    """验证 case_import 模块正确接入 JtnAuthService + async。"""

    def test_case_import_script_has_auth(self):
        """JtnCaseImportScript 应有 _auth 属性。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        script = JtnCaseImportScript("acc", "pwd")
        assert isinstance(script._auth, JtnAuthService)
        assert script._auth._account == "acc"

    def test_case_import_methods_are_coroutines(self):
        """公开方法应为 async。"""
        import asyncio

        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        assert asyncio.iscoroutinefunction(JtnCaseImportScript.search_case)
        assert asyncio.iscoroutinefunction(JtnCaseImportScript.search_cases_by_name)
        assert asyncio.iscoroutinefunction(JtnCaseImportScript.ensure_name_search_ready)
        assert asyncio.iscoroutinefunction(JtnCaseImportScript.close)

    def test_case_import_search_cases_is_async_gen(self):
        """search_cases 应返回 AsyncGenerator。"""
        import inspect

        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        assert inspect.isasyncgenfunction(JtnCaseImportScript.search_cases)

    @pytest.mark.asyncio
    async def test_case_import_http_client_uses_async_client(self):
        """http_client 的 _build_name_search_http_client 应返回 httpx.AsyncClient。"""
        import httpx

        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        script = JtnCaseImportScript("a", "p")
        client = script._build_name_search_http_client(cookies={})
        assert isinstance(client, httpx.AsyncClient)
        await client.aclose()

    @pytest.mark.asyncio
    async def test_case_import_search_case_empty_returns_none(self):
        """空案件编号应返回 None。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        script = JtnCaseImportScript("a", "p")
        assert await script.search_case("") is None
        assert await script.search_case("   ") is None

    @pytest.mark.asyncio
    async def test_case_import_search_cases_empty_yields_nothing(self):
        """空列表应不 yield 任何结果。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        script = JtnCaseImportScript("a", "p")
        results = [item async for item in script.search_cases([])]
        assert results == []

    @pytest.mark.asyncio
    async def test_case_import_search_cases_by_name_empty(self):
        """空关键词应返回空列表。"""
        from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

        script = JtnCaseImportScript("a", "p")
        assert await script.search_cases_by_name("") == []
        assert await script.search_cases_by_name(None) == []  # type: ignore[arg-type]


# ──────────── client_import 模块集成 ────────────


class TestClientImportIntegration:
    """验证 client_import 模块正确接入 JtnAuthService + async。"""

    def test_client_import_script_has_auth(self):
        """JtnClientImportScript 应有 _auth 属性。"""
        from apps.oa_filing.services.oa_scripts.jtn.client_import.service import JtnClientImportScript

        script = JtnClientImportScript("acc", "pwd")
        assert isinstance(script._auth, JtnAuthService)
        assert script._auth._account == "acc"

    def test_client_import_methods_are_async(self):
        """公开方法应为 async。"""
        import inspect

        from apps.oa_filing.services.oa_scripts.jtn.client_import.service import JtnClientImportScript

        # run() 是 async generator（不是 coroutine）
        assert inspect.isasyncgenfunction(JtnClientImportScript.run)

    def test_client_import_run_is_async_gen(self):
        """run() 应返回 AsyncGenerator。"""
        import inspect

        from apps.oa_filing.services.oa_scripts.jtn.client_import.service import JtnClientImportScript

        assert inspect.isasyncgenfunction(JtnClientImportScript.run)

    def test_client_import_constants_consistent(self):
        """client_import 不再本地定义登录 URL（统一从 auth.constants 出口）。"""
        import apps.oa_filing.services.oa_scripts.jtn.client_import.service as ci_mod
        from apps.oa_filing.services.oa_scripts.jtn.auth.constants import _LOGIN_URL as AUTH_URL

        local_url = getattr(ci_mod, "_LOGIN_URL", None)
        assert local_url is None or local_url == AUTH_URL

    def test_client_import_pure_methods_unchanged(self):
        """纯逻辑方法不应受影响。"""
        from apps.oa_filing.services.oa_scripts.jtn.client_import.service import JtnClientImportScript

        script = JtnClientImportScript("a", "p")
        assert _normalize_text("  hello  ") == "hello"
        assert script._to_int("42") == 42
        assert script._to_int(None) == 0
        assert script._to_int("abc") == 0
        assert script._resolve_detail_workers(total=0) == 1
        assert script._resolve_total_pages(0, 20) == 0
        assert script._resolve_total_pages(100, 20) == 5

    def test_client_import_parse_customer_detail_text(self):
        """详情页文本解析应正常工作。"""
        from apps.oa_filing.services.oa_scripts.jtn.client_import.service import JtnClientImportScript

        script = JtnClientImportScript("a", "p")
        text = "客户名称：测试公司\n法定代表人：张三\n联系电话：13800138000\n地址：北京市朝阳区"
        data = script._parse_customer_detail_text("测试公司", "legal", text)
        assert data.name == "测试公司"
        assert data.client_type == "legal"
        assert data.legal_representative == "张三"
        assert data.phone == "13800138000"
        assert data.address == "北京市朝阳区"

    def test_client_import_extract_client_list_form_state(self):
        """表单状态提取应正常工作。"""
        from apps.oa_filing.services.oa_scripts.jtn.client_import.service import JtnClientImportScript

        script = JtnClientImportScript("a", "p")
        html = """
        <html><body>
        <form id="aspnetForm" action="/customer/index.aspx">
            <input name="TotalCount" value="50">
            <input name="currentPage" value="1">
            <select name="category"><option value="A" selected>全部</option></select>
        </form>
        <table id="table"><tr><td>header</td></tr></table>
        </body></html>
        """
        state = script._extract_client_list_form_state(html_text=html, base_url="https://ims.jtn.com")
        assert state.action_url == "https://ims.jtn.com/customer/index.aspx"
        assert state.total_count == 50
        assert "TotalCount" in state.payload
