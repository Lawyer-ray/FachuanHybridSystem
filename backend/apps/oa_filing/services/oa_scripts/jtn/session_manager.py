"""JTN OA 统一纯 HTTP 会话自愈与持久化管理器。

收口 6 处重复的「磁盘缓存 → 飞连网关回调 → 门户一键登录 → 账密表单登录」恢复链，
并在自愈成功后把最新 cookie 以 Playwright 格式（保留 domain/path）写回磁盘，
避免下次请求重复多轮自愈。

三层身份边界（与 case_guid 时代一致，勿混用）：
① 网关层：ims.jtn.com 前置飞连网关，回调 Set-Cookie 下发新网关会话；
② SSO 门户层：本机飞连客户端（127.0.0.1:31080）一键登录恢复门户会话
   （一键登录身份=本机飞连客户端当前登录用户）；
③ 应用层：仍用各律师自己的 AccountCredential 账密 POST member/login.aspx。
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import weakref
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .http_session import (
    build_client,
    cached_cookies,
    export_client_cookies,
    flatten_ims_cookies,
    has_login_error_text,
    http_login_cookies,
    is_login_url,
    is_oa_login_page,
    is_session_placeholder,
    is_sso_gateway_url,
)

logger = logging.getLogger("apps.oa_filing.jtn_session_manager")

# ── 恢复链常量 ────────────────────────────────────────────────
_DEFAULT_PROBE_URL = "https://ims.jtn.com/project/index.aspx?FirstModel=PROJECT&SecondModel=PROJECT002"

# 门户登录页特征（区别于 corplink 网关回调：后者吃 Set-Cookie 即放行，前者需恢复会话）
_SSO_PORTAL_LOGIN_MARKER = "access.jtn.com/login"

# 本机飞连客户端一键登录端点（CORS 仅放行 access.jtn.com 来源）
_LOCAL_QUICK_LOGIN_URL = "http://127.0.0.1:31080/v1/quick-login"
_LOCAL_QUICK_LOGIN_ORIGIN = "https://access.jtn.com"

# 门户兑换一次性 token 的接口（token 换 SSO 会话 cookie）；os=web 必须携带——
# 缺了它门户按非 web 客户端判「当前登录方式未开启」（194008）
_SSO_QUICK_LOGIN_URL = "https://access.jtn.com/api/quick-login?os=web"
_SSO_QUICK_LOGIN_SCENE = "feilian"

# 门户会话 cookie 名（缓存扁平值过期后与门户新下发同名共存，恢复前须清扁平值）
_PORTAL_SESSION_COOKIE_NAMES = frozenset({"session", "csrf-token"})

# 网关资源访问 token：回调每轮重发，旧值残留会在 jar 里同名共存并压过新值，
# 导致网关死循环——自愈前必须清掉。
_GATEWAY_TOKEN_COOKIE_NAMES = frozenset({"corplink_at", "corplink_it"})

# 会话恢复的最大 GET 轮数：门户一键恢复 → 网关回调 → 应用层登录 → 各留余量
_MAX_SESSION_ROUNDS = 6
_SESSION_ROUND_GAP_SECONDS = 0.3

# 本机飞连客户端探活的单端点超时（秒）
_LOCAL_QUICK_LOGIN_TIMEOUT = 5.0

# 按 (事件循环, 账号) 持有进程内 asyncio.Lock。跨 loop 复用单个 Lock 会报
# "bound to a different event loop"——ScriptExecutorService 每次 run_coro_sync
# 都是独立 loop；WeakKeyDictionary 让 loop 销毁后锁自然回收。
_ACCOUNT_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)
_ACCOUNT_LOCKS_GUARD = threading.Lock()


def _get_account_lock(loop: asyncio.AbstractEventLoop, account: str) -> asyncio.Lock:
    """取当前事件循环内该账号的单飞异步锁（不同 loop 互不共享）。"""
    with _ACCOUNT_LOCKS_GUARD:
        per_loop = _ACCOUNT_LOCKS.get(loop)
        if per_loop is None:
            per_loop = {}
            _ACCOUNT_LOCKS[loop] = per_loop
        lock = per_loop.get(account)
        if lock is None:
            lock = asyncio.Lock()
            per_loop[account] = lock
        return lock


def _has_string_credentials(auth: Any) -> bool:
    """真实 JtnAuthService 才带字符串账密；duck-typed 测试替身缺账密时跳过纯 HTTP 刷新。"""
    return isinstance(getattr(auth, "_account", None), str) and isinstance(getattr(auth, "_password", None), str)


def _is_sso_portal_login_page(url: Any) -> bool:
    """URL 停在飞连 SSO 门户登录页（需要恢复门户会话，而非仅吃回调 Set-Cookie）。"""
    return _SSO_PORTAL_LOGIN_MARKER in str(url).lower()


def _drop_flat_cookies(client: httpx.AsyncClient, names: frozenset[str]) -> None:
    """清除无 domain 的扁平缓存 cookies（存在才清）。

    缓存扁平值与门户/网关新下发的域 scoped 值同名共存时：请求头旧值在前压过
    新值（网关死循环），且 client.cookies.get() 直接抛 CookieConflict。
    """
    jar = client.cookies.jar
    for cookie in [c for c in jar if c.name in names and not c.domain]:
        try:
            jar.clear(cookie.domain, cookie.path, cookie.name)
        except KeyError:  # pragma: no cover - jar 迭代后已被清除的竞态
            continue


def _portal_csrf_token(client: httpx.AsyncClient) -> str:
    """取 access.jtn.com 域 scoped 的 csrf-token（门户登录 POST 的 CSRF 头）。"""
    for cookie in client.cookies.jar:
        domain = (cookie.domain or "").lstrip(".")
        if cookie.name == "csrf-token" and (domain == "access.jtn.com" or domain.endswith(".access.jtn.com")):
            return str(cookie.value)
    return ""


async def _fetch_local_quick_login_token() -> str | None:
    """从本机飞连客户端取一键登录一次性 token（客户端未运行/未登录返回 None）。"""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=_LOCAL_QUICK_LOGIN_TIMEOUT) as client:
            resp = await client.get(
                _LOCAL_QUICK_LOGIN_URL,
                headers={"Origin": _LOCAL_QUICK_LOGIN_ORIGIN, "Referer": _LOCAL_QUICK_LOGIN_ORIGIN + "/"},
            )
        resp.raise_for_status()
        payload = resp.json()
        token = payload.get("data") if isinstance(payload, dict) else None
        return str(token) if isinstance(token, str) and token else None
    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError) as exc:
        logger.info("本机飞连客户端一键登录端点不可用: %s", _LOCAL_QUICK_LOGIN_URL)
        logger.debug("飞连一键登录失败详情: %s", exc)
        return None


def _strip_stale_gateway_cookies(client: httpx.AsyncClient) -> None:
    """从 client cookie jar 清除残留的网关 token cookies（存在才清）。"""
    jar = client.cookies.jar
    for cookie in [c for c in jar if c.name in _GATEWAY_TOKEN_COOKIE_NAMES]:
        try:
            jar.clear(cookie.domain, cookie.path, cookie.name)
        except KeyError:  # pragma: no cover - jar 迭代后已被清除的竞态
            continue


def _inject_scoped_cookies(client: httpx.AsyncClient, cookies: list[dict[str, Any]]) -> None:
    """把 Playwright 格式 cookies 注入 httpx client，保留真实 domain/path 避免同名冲突。"""
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name") or "").strip()
        if not name:
            continue
        value = str(cookie.get("value") or "")
        domain = str(cookie.get("domain") or "")
        path = str(cookie.get("path") or "/") or "/"
        try:
            client.cookies.set(name, value, domain=domain, path=path)
        except (TypeError, ValueError, KeyError):
            continue


def _client_jar_is_empty(client: httpx.AsyncClient) -> bool:
    """client jar 是否尚无任何 cookie（测试替身无真实 jar 时视为空）。"""
    jar = getattr(getattr(client, "cookies", None), "jar", None)
    if jar is None:
        return True
    try:
        return next(iter(jar), None) is None
    except TypeError:
        return True


def _cookie_state_snapshot(client: httpx.AsyncClient) -> tuple[tuple[str, str, str, str], ...]:
    """cookie jar 状态快照（仅内存比较，不写日志，不含敏感值输出）。"""
    exported = export_client_cookies(client)
    return tuple(
        sorted(
            (
                str(c.get("name") or ""),
                str(c.get("value") or ""),
                str(c.get("domain") or ""),
                str(c.get("path") or ""),
            )
            for c in exported
        )
    )


def has_aspnet_form(html_text: str) -> bool:
    """页面是否包含 OA WebForms 表单特征（判断会话已进入业务页）。"""
    lower = str(html_text or "").lower()
    return 'id="aspnetform"' in lower or "id='aspnetform'" in lower or "__viewstate" in lower


def default_session_is_ready(response: httpx.Response) -> bool:
    """通用会话就绪判定：不是登录/网关/占位页且含 OA WebForms 表单。"""
    url = getattr(response, "url", "")
    text = str(getattr(response, "text", "") or "")
    if is_oa_login_page(url, text) or is_session_placeholder(text):
        return False
    return has_aspnet_form(text)


def business_page_is_ready(response: httpx.Response) -> bool:
    """业务页资源（JS/JSON/非 WebForms 页）就绪判定：仅排除登录/网关/占位页。"""
    url = getattr(response, "url", "")
    text = str(getattr(response, "text", "") or "")
    if is_oa_login_page(url, text) or is_sso_gateway_url(url) or is_session_placeholder(text):
        return False
    return "login" not in str(url).lower()


async def fetch_headless_cookies(
    auth: Any,
    *,
    account: str,
    password: str,
    probe_url: str | None = None,
) -> list[dict[str, Any]] | None:
    """Playwright 登录前先试一次纯 HTTP 无感刷新（飞连一键登录 + 账密），成功返回新 cookies。"""
    manager = JtnSessionManager(auth, account=account, password=password)
    return await manager.refresh_cookies_headless(probe_url=probe_url, is_ready=business_page_is_ready)


async def ensure_headless_admin_cookies(
    auth: Any,
    *,
    account: str,
    password: str,
    probe_url: str | None = None,
) -> list[dict[str, Any]] | None:
    """供跨 app 协议（ScriptExecutorService）调用的纯 HTTP cookies 刷新入口。"""
    return await fetch_headless_cookies(auth, account=account, password=password, probe_url=probe_url)


class JtnSessionExpiredError(RuntimeError):
    """OA 会话在最大轮数内仍无法建立（网关/登录页循环），调用方可整体重试一次。"""


class JtnSessionManager:
    """JTN OA 统一纯 HTTP 会话自愈与持久化管理器（按账号加锁）。"""

    def __init__(self, auth: Any, *, account: str | None = None, password: str | None = None) -> None:
        self._auth = auth
        if account is not None:
            self._account = str(account)
        else:
            raw_account = getattr(auth, "_account", "")
            self._account = raw_account if isinstance(raw_account, str) else str(raw_account or "")
        if password is not None:
            self._password = str(password)
        else:
            raw_password = getattr(auth, "_password", "")
            self._password = raw_password if isinstance(raw_password, str) else str(raw_password or "")

    # ------------------------------------------------------------------
    # 实例级客户端工厂（单测接缝）
    # ------------------------------------------------------------------
    def _build_client(self, *, cookies: dict[str, str] | None = None) -> httpx.AsyncClient:
        return build_client(cookies=cookies)

    # ------------------------------------------------------------------
    # 单 client 内顺序自愈
    # ------------------------------------------------------------------
    async def ensure_client_session(
        self,
        client: httpx.AsyncClient,
        *,
        probe_url: str,
        is_ready: Callable[[httpx.Response], bool],
        allow_quick_login: bool = True,
        quick_login_token_fetcher: Callable[[], Awaitable[str | None]] | None = None,
    ) -> httpx.Response:
        """确保 client 具备有效 OA 会话，必要时在同一个 client 内顺序自愈。

        省略号见模块 docstring 三层；自愈成功（本轮执行过恢复动作或 jar 有新 cookie）
        时立即把最新 cookies 落盘，避免下次请求再跑多轮自愈。
        """
        loop = asyncio.get_running_loop()
        lock = _get_account_lock(loop, self._account)
        async with lock:
            return await self._ensure_client_session_locked(
                client,
                probe_url=probe_url,
                is_ready=is_ready,
                allow_quick_login=allow_quick_login,
                quick_login_token_fetcher=quick_login_token_fetcher,
            )

    async def _ensure_client_session_locked(
        self,
        client: httpx.AsyncClient,
        *,
        probe_url: str,
        is_ready: Callable[[httpx.Response], bool],
        allow_quick_login: bool,
        quick_login_token_fetcher: Callable[[], Awaitable[str | None]] | None,
    ) -> httpx.Response:
        self._ensure_cached_cookies_injected(client)
        _strip_stale_gateway_cookies(client)
        initial_snapshot = _cookie_state_snapshot(client)

        healed = False
        logged_in = False
        portal_recovered = False

        for round_index in range(_MAX_SESSION_ROUNDS):
            if round_index:
                # 网关回调/登录跳转之间留出间隙，降低连续授权被网关侧限流的概率
                await asyncio.sleep(_SESSION_ROUND_GAP_SECONDS)
            resp = await client.get(probe_url)
            resp.raise_for_status()

            if is_ready(resp):
                if healed or _cookie_state_snapshot(client) != initial_snapshot:
                    self._persist_client_cookies(client)
                return resp

            if _is_sso_portal_login_page(resp.url):
                if not allow_quick_login or portal_recovered:
                    break
                portal_recovered = True
                await self._recover_sso_via_local_client(client, quick_login_token_fetcher)
                healed = True
                logger.info("OA 会话自愈: 飞连门户一键登录恢复完成")
                continue

            if is_sso_gateway_url(resp.url):
                healed = True
                logger.info("OA 会话自愈: 网关层未放行（%s），吃回调 Set-Cookie 后重试", str(resp.url)[:60])
                continue

            if is_login_url(resp.url):
                if logged_in:
                    raise RuntimeError(f"OA 登录失败，账号或密码错误: {self._account}")
                logged_in = True
                resp = await self._login_via_form(client, resp)
                healed = True
                if is_ready(resp):
                    self._persist_client_cookies(client)
                    return resp
                continue

            if has_login_error_text(str(getattr(resp, "text", "") or "")):
                raise RuntimeError(f"OA 登录失败，账号或密码错误: {self._account}")

        raise JtnSessionExpiredError("OA 会话无法建立（网关/登录页循环），请稍后重试或先在浏览器完成一次 OA 登录")

    def _ensure_cached_cookies_injected(self, client: httpx.AsyncClient) -> None:
        """client 尚未注入 cookie 时，优先注入 auth.load_cookies()（保留 domain/path）。"""
        if not _client_jar_is_empty(client):
            return
        raw = self._auth.load_cookies()
        if not isinstance(raw, list) or not raw:
            return
        _inject_scoped_cookies(client, raw)

    def _persist_client_cookies(self, client: httpx.AsyncClient) -> None:
        exported = export_client_cookies(client)
        if not exported:
            return
        try:
            self._auth.save_cookies(exported)
        except (OSError, TypeError, ValueError) as exc:
            logger.warning("OA 会话 cookies 落盘失败: %s", exc)
            return
        logger.info("OA 会话自愈 cookies 已落盘: %d 个", len(exported))

    async def _recover_sso_via_local_client(
        self,
        client: httpx.AsyncClient,
        quick_login_token_fetcher: Callable[[], Awaitable[str | None]] | None,
    ) -> None:
        """飞连 SSO 门户会话恢复：本机客户端一次性 token → 门户 /api/quick-login。"""
        _drop_flat_cookies(client, _PORTAL_SESSION_COOKIE_NAMES)
        fetch_token = quick_login_token_fetcher or _fetch_local_quick_login_token
        token = await fetch_token()
        if token is None:
            raise RuntimeError(
                "OA 会话已过期，且本机飞连客户端不可用（无法一键登录恢复）；"
                "请确认飞连客户端已启动并登录后重试，或在浏览器完成一次 OA 登录"
            )
        resp = await client.post(
            _SSO_QUICK_LOGIN_URL,
            headers={
                "csrf-token": _portal_csrf_token(client),
                "admin-csrf-token": "",
                "Referer": _LOCAL_QUICK_LOGIN_ORIGIN + "/",
            },
            json={"token": token, "login_scene": _SSO_QUICK_LOGIN_SCENE},
        )
        resp.raise_for_status()
        try:
            code = int(resp.json().get("code", -1))
        except (ValueError, TypeError, AttributeError):
            code = -1
        if code != 0:
            raise RuntimeError(f"飞连门户一键登录恢复失败（code={code}），请稍后重试或在浏览器完成一次 OA 登录")

    async def _login_via_form(self, client: httpx.AsyncClient, login_resp: httpx.Response) -> httpx.Response:
        """在 OA 应用层登录页提取 CSRFToken 并 POST 账密（rurl 参数使登录后 302 回原页）。"""
        csrf_match = re.search(r'name=["\']CSRFToken["\'] value=["\']([^"\']+)["\']', login_resp.text)
        resp = await client.post(
            str(login_resp.url),
            data={
                "CSRFToken": csrf_match.group(1) if csrf_match else "",
                "userid": self._account,
                "password": self._password,
            },
        )
        resp.raise_for_status()
        if is_sso_gateway_url(resp.url):
            raise RuntimeError(
                "OA 登录被 SSO 网关拦截（access.jtn.com），HTTP 账密登录不可用；"
                "请先在浏览器完成一次 OA 登录刷新会话后重试"
            )
        if is_login_url(resp.url) and has_login_error_text(resp.text):
            raise RuntimeError(f"OA 登录失败，账号或密码错误: {self._account}")
        logger.info("OA 会话自愈: 应用层登录完成，落到 %s", str(resp.url)[:60])
        return resp

    # ------------------------------------------------------------------
    # 纯 HTTP 刷新 / 供跨 app 调用的 cookie 解析
    # ------------------------------------------------------------------
    async def refresh_cookies_headless(
        self,
        *,
        probe_url: str | None = None,
        is_ready: Callable[[httpx.Response], bool] | None = None,
    ) -> list[dict[str, Any]] | None:
        """纯 HTTP 尝试自愈并落盘 cookies；成功返回新 cookies，飞连不可用/失败返回 None（不弹浏览器）。"""
        if not _has_string_credentials(self._auth):
            return None
        url = probe_url or _DEFAULT_PROBE_URL
        ready = is_ready or default_session_is_ready
        try:
            async with self._build_client(cookies=None) as client:
                await self.ensure_client_session(client, probe_url=url, is_ready=ready)
                return export_client_cookies(client)
        except (
            httpx.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ) as exc:
            logger.info("纯 HTTP OA 会话自愈失败（将回落人工登录）: %s", exc)
            return None

    async def resolve_http_cookies(
        self,
        *,
        probe_url: str | None = None,
        is_ready: Callable[[httpx.Response], bool] | None = None,
    ) -> dict[str, str]:
        """解析可用的扁平 HTTP cookies：纯 HTTP 自愈 → 磁盘缓存 → HTTP 账密登录。

        供 case_import / client_import 等仍使用扁平 dict 的 HTTP 客户端调用。
        """
        raw = await self.refresh_cookies_headless(probe_url=probe_url, is_ready=is_ready)
        if raw:
            flat = flatten_ims_cookies(raw)
            if flat:
                return flat
        cached = cached_cookies(self._auth)
        if cached:
            return cached
        return await http_login_cookies(self._auth)
