"""mcp_server 按请求透传用户身份（confused deputy 修复的 server 侧）。

链路：ASGI 中间件读 Authorization → ContextVar → ``client._headers`` 透传。
重点验证 ContextVar 能跨到工作线程（同步工具经 anyio/asyncio ``to_thread`` 执行）。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest import mock

import httpx
import pytest

with mock.patch.dict(
    "os.environ",
    {
        "FACHUAN_BASE_URL": "http://testserver/api/v1",
        "FACHUAN_USERNAME": "testuser",
        "FACHUAN_PASSWORD": "testpass",  # pragma: allowlist secret
    },
    clear=False,
):
    from mcp_server.client import FachuanClient

from mcp_server.identity import (
    USER_ID_CLAIM,
    RequestAuthMiddleware,
    current_run_id,
    current_session_id,
    current_user_id,
    passthrough_authorization,
    request_authorization,
    request_run_id,
    request_session_id,
    request_user_id,
)


def _mint_access_token(user_id: int = 7, lifetime_seconds: int = 300) -> str:
    """本地铸一张真 access token（不查库：``user_id`` 直接写进载荷）。"""
    from ninja_jwt.tokens import AccessToken

    token: Any = AccessToken()
    token[USER_ID_CLAIM] = user_id
    token.set_exp(lifetime=timedelta(seconds=lifetime_seconds))
    return str(token)


def _capture_send(collected: list[dict[str, Any]]) -> Any:
    """收集 ASGI 响应消息的 send（断言状态吗/响应体）。"""

    async def send(message: dict[str, Any]) -> None:
        collected.append(message)

    return send


@pytest.fixture(autouse=True)
def _reset_request_authorization() -> Any:
    """每项测试均从空请求上下文开始。"""
    token = request_authorization.set("")
    id_token = request_user_id.set(None)
    session_token = request_session_id.set("")
    run_token = request_run_id.set("")
    yield
    request_run_id.reset(run_token)
    request_session_id.reset(session_token)
    request_user_id.reset(id_token)
    request_authorization.reset(token)


# ===================================================================
# passthrough_authorization 判定
# ===================================================================


class TestPassthroughRule:
    def test_valid_bearer_is_returned_verbatim(self) -> None:
        request_authorization.set("Bearer abc.def.ghi")
        assert passthrough_authorization() == "Bearer abc.def.ghi"

    def test_case_insensitive_scheme(self) -> None:
        request_authorization.set("bearer xyz")
        assert passthrough_authorization() == "bearer xyz"

    @pytest.mark.parametrize("raw", ["", "   ", "Bearer", "Bearer ", "Basic dXNlcjpwYXNz", "Token abc"])
    def test_invalid_or_missing_falls_back(self, raw: str) -> None:
        """空 token（pi 的 ${FACHUAN_USER_TOKEN} 展开为空）与非 Bearer 方案都回退服务账号。"""
        request_authorization.set(raw)
        assert passthrough_authorization() == ""


# ===================================================================
# ASGI 中间件 → ContextVar → 工作线程
# ===================================================================


class TestMiddleware:
    @pytest.mark.asyncio
    async def test_sets_contextvar_and_reaches_worker_thread(self) -> None:
        seen: dict[str, str] = {}

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            seen["in_task"] = passthrough_authorization()
            # 同步工具由 to_thread 执行：context 必须被拷进线程
            seen["in_thread"] = await asyncio.to_thread(passthrough_authorization)

        scope = {
            "type": "http",
            "headers": [(b"content-type", b"application/json"), (b"authorization", b"Bearer user-token")],
        }
        await RequestAuthMiddleware(app)(scope, None, None)

        assert seen == {"in_task": "Bearer user-token", "in_thread": "Bearer user-token"}

    @pytest.mark.asyncio
    async def test_non_http_scope_untouched(self) -> None:
        called: list[str] = []

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            called.append(passthrough_authorization())

        await RequestAuthMiddleware(app)({"type": "lifespan"}, None, None)
        assert called == [""]

    @pytest.mark.asyncio
    async def test_missing_header_leaves_empty(self) -> None:
        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            assert passthrough_authorization() == ""

        await RequestAuthMiddleware(app)({"type": "http", "headers": []}, None, None)


# ===================================================================
# HTTP 模式强制鉴权：只查前缀/长度的实现在这里全部 401
# ===================================================================


def _auth_scope(auth: str | None) -> dict[str, Any]:
    headers = [] if auth is None else [(b"authorization", auth.encode("latin-1"))]
    return {"type": "http", "headers": headers}


class TestBearerVerificationRequired:
    """共享 MCP（streamable-http）下：任意 ``Bearer x`` 曾能 200，等于无鉴权。"""

    @pytest.fixture(autouse=True)
    def _http_mode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_MCP_TRANSPORT", "streamable-http")
        monkeypatch.delenv("FACHUAN_MCP_REQUIRE_AUTH", raising=False)
        # 本类不免库：HTTP 模式新增的「账号仍存在且 is_active」查库用替身固定为真
        # （真实 DB 的 inactive/deleted 回归在 test_identity_active.py）。
        from mcp_server import identity as identity_mod

        async def _active(_user_id: int) -> bool:
            return True

        monkeypatch.setattr(identity_mod, "_active_user_exists", _active)

    @staticmethod
    async def _call(auth: str | None) -> tuple[list[tuple[int | None, str]], list[dict[str, Any]]]:
        """记录下游执行期间的身份和响应消息。"""
        reached: list[tuple[int | None, str]] = []

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            reached.append((current_user_id(), passthrough_authorization()))

        messages: list[dict[str, Any]] = []
        await RequestAuthMiddleware(app)(_auth_scope(auth), None, _capture_send(messages))
        return reached, messages

    @pytest.mark.asyncio
    async def test_valid_token_passes_and_carries_identity(self) -> None:
        token = _mint_access_token(user_id=42)
        reached, messages = await self._call(f"Bearer {token}")

        assert reached, f"合法 token 被拒: {messages}"
        assert messages == []
        assert reached == [(42, f"Bearer {token}")]
        assert current_user_id() is None
        assert request_authorization.get() == ""

    @pytest.mark.asyncio
    async def test_missing_metadata_is_empty_in_request_and_outer_context_is_restored(self) -> None:
        request_session_id.set("outer-session")
        request_run_id.set("outer-run")
        request_authorization.set("outer-auth")
        request_user_id.set(81)
        auth = f"Bearer {_mint_access_token(user_id=82)}"
        seen: list[tuple[int | None, str, str, str]] = []

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            seen.append((current_user_id(), passthrough_authorization(), current_session_id(), current_run_id()))

        await RequestAuthMiddleware(app)(_auth_scope(auth), None, None)

        assert seen == [(82, auth, "", "")]
        assert (current_session_id(), current_run_id()) == ("outer-session", "outer-run")
        assert (current_user_id(), request_authorization.get()) == (81, "outer-auth")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
    async def test_context_restored_on_downstream_exit(self, error: type[BaseException]) -> None:
        scope = _auth_scope(f"Bearer {_mint_access_token(user_id=31)}")
        scope["headers"].extend([(b"x-fachuan-session", b"unit-session"), (b"x-fachuan-run-id", b"unit-run")])

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            assert (current_user_id(), current_session_id(), current_run_id()) == (31, "unit-session", "unit-run")
            raise error()

        with pytest.raises(error):
            await RequestAuthMiddleware(app)(scope, None, None)

        assert (current_user_id(), request_authorization.get()) == (None, "")
        assert (current_session_id(), current_run_id()) == ("", "")

    @pytest.mark.asyncio
    async def test_metadata_does_not_grant_identity_and_is_reset_after_401(self) -> None:
        scope = _auth_scope(None)
        scope["headers"].extend([(b"x-fachuan-session", b"unit-session"), (b"x-fachuan-run-id", b"unit-run")])
        downstream = mock.AsyncMock()
        messages: list[dict[str, Any]] = []

        await RequestAuthMiddleware(downstream)(scope, None, _capture_send(messages))

        downstream.assert_not_awaited()
        assert messages[0]["status"] == 401
        assert (current_session_id(), current_run_id()) == ("", "")
        assert (current_user_id(), request_authorization.get()) == (None, "")

    @pytest.mark.asyncio
    async def test_tampered_signature_401(self) -> None:
        """签名被改（非本系统签发）→ 401，下游不被调。"""
        token = _mint_access_token(user_id=42)
        tampered = token[:-4] + "AAAA"
        reached, messages = await self._call(f"Bearer {tampered}")

        assert not reached
        assert messages[0]["status"] == 401
        assert current_user_id() is None

    @pytest.mark.asyncio
    async def test_expired_token_401(self) -> None:
        token = _mint_access_token(user_id=42, lifetime_seconds=-60)
        reached, messages = await self._call(f"Bearer {token}")

        assert not reached
        assert messages[0]["status"] == 401
        assert current_user_id() is None

    @pytest.mark.asyncio
    async def test_refresh_typed_token_401(self) -> None:
        """token 类型不对（非 access）→ 401。"""
        from ninja_jwt.tokens import AccessToken

        token: Any = AccessToken()
        token[USER_ID_CLAIM] = 42
        token["token_type"] = "refresh"
        reached, messages = await self._call(f"Bearer {token!s}")

        assert not reached
        assert messages[0]["status"] == 401

    @pytest.mark.asyncio
    async def test_inactive_or_deleted_user_401(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """R2-06：验签通过但账号不存在/已停用 → 401，下游不被调（旧 token 不能继续用）。"""
        from mcp_server import identity as identity_mod

        async def _inactive(_user_id: int) -> bool:
            return False

        monkeypatch.setattr(identity_mod, "_active_user_exists", _inactive)
        token = _mint_access_token(user_id=42)
        reached, messages = await self._call(f"Bearer {token}")

        assert not reached, "停用/已删账号的旧 token 不得进入工具层"
        assert messages[0]["status"] == 401
        assert "停用" in messages[1]["body"].decode("utf-8")
        assert current_user_id() is None

    @pytest.mark.asyncio
    async def test_inactive_user_401_even_when_require_auth_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """即使 REQUIRE_AUTH=0 的排障模式，合法签名 token 指向停用账号也必须拒绝。"""
        from mcp_server import identity as identity_mod

        monkeypatch.setenv("FACHUAN_MCP_REQUIRE_AUTH", "0")

        async def _inactive(_user_id: int) -> bool:
            return False

        monkeypatch.setattr(identity_mod, "_active_user_exists", _inactive)
        reached, messages = await self._call(f"Bearer {_mint_access_token(user_id=42)}")

        assert not reached
        assert messages[0]["status"] == 401

    @pytest.mark.asyncio
    async def test_missing_header_401(self) -> None:
        """缺头：跌回服务账号的那条旧路径必须关闭。"""
        reached, messages = await self._call(None)

        assert not reached
        assert messages[0]["status"] == 401
        headers = dict(messages[0]["headers"])
        assert headers[b"www-authenticate"] == b'Bearer realm="fachuan-mcp"'
        assert "未认证" in messages[1]["body"].decode("utf-8")

    @pytest.mark.parametrize("auth", ["", "Bearer", "Bearer ", "Bearer x", "Basic dXNlcjpwYXNz"])
    @pytest.mark.asyncio
    async def test_shape_only_or_foreign_scheme_401(self, auth: str) -> None:
        reached, messages = await self._call(auth)

        assert not reached, f"{auth!r} 不该放行"
        assert messages[0]["status"] == 401

    @pytest.mark.asyncio
    async def test_require_auth_off_bypasses_verification(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``FACHUAN_MCP_REQUIRE_AUTH=0`` 的本机调试绕过保持原样。"""
        monkeypatch.setenv("FACHUAN_MCP_REQUIRE_AUTH", "0")
        reached, messages = await self._call("Bearer not-a-jwt")

        assert reached, f"关闭强制鉴权后不应 401: {messages}"
        assert reached[0][0] is None, "验签不过就不能给出身份"

    @pytest.mark.asyncio
    async def test_identity_derived_even_when_auth_not_required(self) -> None:
        """stdio 默认模式下不强制鉴权，但带了合法 token 仍以验签结果为准。"""
        token = _mint_access_token(user_id=99)

        async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            assert current_user_id() == 99

        await RequestAuthMiddleware(app)(_auth_scope(f"Bearer {token}"), None, None)


# ===================================================================
# client：透传优先，无透传回退服务账号
# ===================================================================


class TestClientPassthrough:
    @pytest.fixture()
    def fc(self) -> FachuanClient:
        c = FachuanClient()
        c._http = mock.MagicMock(spec=httpx.Client)
        c._access_token = "service-token"
        c._expires_at = 10**12  # 远未过期，_ensure_token 不发网络请求
        return c

    def test_prefers_request_identity(self, fc: FachuanClient) -> None:
        request_authorization.set("Bearer lawyer-token")
        assert fc._headers() == {"Authorization": "Bearer lawyer-token"}

    def test_falls_back_to_service_account(self, fc: FachuanClient) -> None:
        assert fc._headers() == {"Authorization": "Bearer service-token"}

    def test_passthrough_skips_service_login(self, fc: FachuanClient) -> None:
        """有律师身份时不应触发服务账号登录/刷新（避免无谓的 token/pair）。"""
        fc._access_token = ""  # 本该触发 _obtain_token
        request_authorization.set("Bearer lawyer-token")
        assert fc._headers() == {"Authorization": "Bearer lawyer-token"}
        fc._http.post.assert_not_called()

    def test_request_methods_carry_passthrough(self, fc: FachuanClient) -> None:
        request_authorization.set("Bearer lawyer-token")
        fc._http.get.return_value = httpx.Response(
            200, json={"ok": True}, request=httpx.Request("GET", "http://testserver/api/v1/x")
        )
        fc.get("/x")
        assert fc._http.get.call_args[1]["headers"] == {"Authorization": "Bearer lawyer-token"}
