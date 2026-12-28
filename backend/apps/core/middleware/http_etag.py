"""列表/详情读接口的条件 GET（ETag + 304）中间件（P2A 原型，默认不进中间件栈）。

为什么需要它：cases / contracts / inbox 列表每次刷新都要全量重算 + 序列化
（340–418ms / 15–20 SQL，解压后 361–510KB），字典端点 courts / causes / LPR 每次 2 SQL
约 7ms；而这些数据在秒级窗口里几乎不变，客户端刷新却一律重算并回传全量字节。
浏览器拿到 ETag + Cache-Control 后，max-age 内零请求复用；过了窗口带
``If-None-Match`` 回来，服务端用「版本戳」判 304，命中时可连视图都不跑。

ETag 输入 = 版本戳(资源域) + 权限 scope(调用方) + 请求路径 + 规范化 query
（page / limit / offset / slim 等全部在 query 里）。真正省掉 340ms 的是**版本戳**：
它不代表字节相等，且外层 gzip 会改变传输字节，所以校验符用弱形式 ``W/"…"``
（与 ``apps/doc_convert/api/doc_convert_api.py:143`` 同口径），200 与 304 上保持一致。

安全边界（每条都对应一个 fail-closed 兜底）：
1. 只有 GET/HEAD、路径命中已登记策略、且能**认证**到调用方时才参与。认证不到
   （匿名 / token 无效 / 没有 Authorization 头）一律不发 ETag、不改写响应头。
2. 调用方身份与权限 scope 都进 ETag，跨用户、跨组织可见范围的命中不可能发生；
   响应恒带 ``Cache-Control: private`` 与 ``Vary: Authorization, Cookie, Accept-Encoding``，
   共享代理不会把 A 的响应给 B。
3. 跳过视图（pre-view 短路）必须显式打开 ``allow_pre_view_short_circuit``：短路时视图
   自己的权限检查不会跑，所以该策略的版本戳必须把「数据变更 + ACL 变更」都算进去，
   否则权限撤销后旧副本的寿命会被 304 续期。关闭该开关时仍会返回 304，但只在视图
   已经跑完并返回 200（即权限已判定）之后。
4. 流式响应（SSE ``text/event-stream``、``FileResponse``）、非 200、带 ``no-store``
   的响应一律不碰：304 短路对 SSE 是错的（会掐掉事件流）。
5. 版本戳取不到（空串）→ 放弃条件 GET，走普通请求；宁可多花一次 340ms，也不能
   在内容已变时报 304。

与 gzip 的顺序：本中间件必须写在 ``SSESafeGZipMiddleware`` **内侧**（在
settings.MIDDLEWARE 里更靠后）。响应向外时本中间件先加弱 ETag 与缓存头，
gzip 再压缩正文并补 ``Vary: Accept-Encoding``——弱校验符在内容编码变化后仍合法。
放在外侧则 304 短路会绕过 gzip 的 ``Vary`` 合并，且 200 上的校验符会描述未压缩字节。

与认证的顺序：前端走 JWT Bearer，认证发生在 Ninja operation 层（``JWTOrSessionAuth``），
不在 Django 中间件层，所以 ``request.user`` 对 Bearer 请求是匿名。本中间件复用项目
同一条认证链（不自己解 token：``is_active`` / 票据白名单 / CSRF 口径只有一处），
代价是每请求多一次 JWT 校验 + 一次用户查询（基线 0.94ms），且只对命中策略的路径发生。
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.utils.cache import get_conditional_response, patch_cache_control, patch_vary_headers
from django.utils.http import split_directive_names

logger = logging.getLogger(__name__)

#: 只有安全方法参与条件 GET：写操作必须穿透到视图。
_SAFE_METHODS = frozenset({"GET", "HEAD"})

#: 只给 JSON 响应装 ETag：媒体、HTML、SSE 各有自己的缓存协议。
_JSON_CONTENT_TYPE = "application/json"

#: 响应恒带：``private`` 挡住共享缓存，Vary 让缓存键带上身份与内容编码。
_VARY_HEADERS = ("Authorization", "Cookie", "Accept-Encoding")

#: 版本戳链路上的「可预期失败」——失败一律放弃条件 GET（fail-open 到普通请求）。
#: 具名元组而不是裸 ``except Exception``：宽异常棘轮只许下调（父仓结构测试钉死）。
_ETAG_FALLBACK_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, ValueError, TypeError)


@dataclass(frozen=True)
class ETagPolicy:
    """一条资源域的条件 GET 策略。

    ``path_prefix`` 按「等于该前缀，或以「前缀/」开头」匹配（最长前缀优先），
    因此 ``/api/v1/cases/cases`` 只覆盖列表与它的子路径，不会连带
    ``/api/v1/cases/cases-search`` 之类同前缀的兄弟端点。

    ``version`` 返回资源域版本戳（数据 + ACL 变更都会改变它），空串表示「版本不可得」，
    该请求直接放弃条件 GET。它在每个请求上都要跑，成本必须远小于被省掉的视图：
    落法是 ``aggregate_version_stamp`` 那种「一条聚合 SQL + 共享缓存 TTL」，
    或写路径显式 bump 的版本号。

    ``max_age`` 是 ``Cache-Control`` 里的新鲜期（秒）：期内浏览器零请求复用，
    期满带 ``If-None-Match`` 回来。设 0 = 每次都要回来验证（只省传输与解析）。

    ``scope`` 返回调用方的权限 scope，默认 ``user_scope`` 只含用户身份。行级 ACL
    决定可见集合的列表端点必须覆写成完整 scope（用户 + org 可见范围 + 越权开关）。
    """

    path_prefix: str
    version: Callable[[], str]
    max_age: int = 0
    scope: Callable[[HttpRequest, Any], str] | None = None
    allow_pre_view_short_circuit: bool = False


_POLICIES: list[ETagPolicy] = []
_POLICY_LOCK = threading.Lock()
_AUTHENTICATOR: Any | None = None


def register_etag_policy(policy: ETagPolicy) -> None:
    """登记一条策略（同一 ``path_prefix`` 重复登记以后者为准）。

    启动期由各资源域自己调用（app ready / 模块导入皆可），测试里配合
    ``clear_etag_policies`` 使用。策略表按前缀长度降序，查询走最长前缀优先。
    """
    with _POLICY_LOCK:
        _POLICIES[:] = [p for p in _POLICIES if p.path_prefix != policy.path_prefix]
        _POLICIES.append(policy)
        _POLICIES.sort(key=lambda p: len(p.path_prefix), reverse=True)


def clear_etag_policies() -> None:
    """清空策略表（测试与热重载用）。"""
    with _POLICY_LOCK:
        _POLICIES.clear()


def etag_policy_for(path: str) -> ETagPolicy | None:
    """按请求路径取策略；无命中返回 None（该路径完全不参与条件 GET）。"""
    for policy in _POLICIES:
        prefix = policy.path_prefix
        if path == prefix or path.startswith(prefix + "/"):
            return policy
    return None


def user_scope(request: HttpRequest, caller: Any) -> str:
    """默认权限 scope：只有用户身份。

    行级 ACL 收紧可见集合的列表端点必须覆写本函数（例如带上 org 可见范围与
    越权开关），否则两个可见集合不同的用户在版本戳相同的情况下会算出同一个 ETag。
    """
    return f"u{getattr(caller, 'pk', '?')}"


def resolve_caller(request: HttpRequest) -> Any | None:
    """认证到的调用方；取不到返回 None（该请求不参与条件 GET）。

    ``request.user`` 只有 Session 认证（Django Admin / 浏览器会话）会填；Bearer 请求
    必须走项目同一条 ``JWTOrSessionAuth``。它在内部已经把 JWT 失败、票据失败吞成
    ``None``（见 ``apps/core/security/auth.py``），GET/HEAD 上也不触发它的 CSRF 分支，
    所以这里不需要再包一层异常捕获。
    """
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return user
    if not request.META.get("HTTP_AUTHORIZATION", ""):
        return None
    return _authenticator()(request)


def _authenticator() -> Any:
    """进程级认证器单例：与 Ninja operation 层用的是同一个类、同一套口径。"""
    global _AUTHENTICATOR
    if _AUTHENTICATOR is None:
        from apps.core.security.auth import JWTOrSessionAuth

        _AUTHENTICATOR = JWTOrSessionAuth()
    return _AUTHENTICATOR


def canonical_query(request: HttpRequest) -> str:
    """规范化 query：按 (键, 值) 排序，消除参数顺序差异造成的假未命中。"""
    raw = request.META.get("QUERY_STRING", "")
    if not raw:
        return ""
    return urlencode(sorted(parse_qsl(raw, keep_blank_values=True)))


def build_etag(version: str, scope: str, request: HttpRequest) -> str:
    """ETag = ``W/"…"`` = sha256(版本戳 | 权限 scope | 路径 | 规范化 query) 前 32 位。

    同一个 (版本戳, 权限 scope, 路径, query) 恒得同一个值，所以它可以在视图运行前
    由版本戳算出——这正是 304 短路能省掉 340ms 重算的原因。
    """
    payload = "|".join((version, scope, request.path, canonical_query(request)))
    return f'W/"{hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]}"'


def aggregate_version_stamp(cache_key: str, loader: Callable[[], str], ttl: int = 5) -> str:
    """版本戳的通用落法：``loader`` 通常是一条聚合 SQL（max(updated_at) + count），
    结果按 ``ttl`` 秒缓存在共享缓存里，把「每请求一条聚合」摊成「每 ttl 一条」。

    缓存层失败时直接调 ``loader``（fail-open）：宁可多一条 SQL，也不能拿旧版本戳报 304。
    ``loader`` 自身抛错不在这里吞——版本戳算不出来时由中间件放弃整个条件 GET。
    """
    if not cache_key:
        return loader()
    from django.core.cache import cache

    from apps.core.infrastructure.cache import CACHE_ERRORS

    try:
        stamp = cache.get(cache_key)
        if isinstance(stamp, str) and stamp:
            return stamp
    except CACHE_ERRORS:
        return loader()
    stamp = loader()
    if stamp:
        try:
            cache.set(cache_key, stamp, timeout=ttl)
        except CACHE_ERRORS:
            logger.debug("etag_version_stamp_cache_set_failed", extra={"cache_key": cache_key})
    return stamp


def _is_cacheable_response(response: HttpResponseBase) -> bool:
    """只有「200 + 非流式 + JSON + 未声明 no-store」的响应才装 ETag。"""
    if getattr(response, "streaming", False):
        return False
    if response.status_code != 200:
        return False
    if not str(response.get("Content-Type", "")).startswith(_JSON_CONTENT_TYPE):
        return False
    return "no-store" not in split_directive_names(response.get("Cache-Control", ""))


def _attach_cache_headers(response: HttpResponseBase, etag: str, policy: ETagPolicy) -> None:
    """装 ETag + ``private, max-age=<n>, must-revalidate`` + Vary。"""
    response["ETag"] = etag
    patch_cache_control(response, private=True, max_age=policy.max_age, must_revalidate=True)
    patch_vary_headers(response, _VARY_HEADERS)


def _short_circuit(request: HttpRequest, etag: str, policy: ETagPolicy) -> HttpResponseBase | None:
    """视图运行**之前**判条件请求：命中 304 就返回带缓存头的短路响应。

    判定复用 ``django.utils.cache.get_conditional_response``（RFC 9110 §13.2.2 口径，
    含弱比较、``*``、逗号列表、If-Match/If-Modified-Since 优先级），不自己解析
    ``If-None-Match``。它返回的 304 在 ``response=None`` 时不带缓存头，这里补上。
    """
    conditional = get_conditional_response(request, etag=etag)
    if conditional is None or conditional.status_code != 304:
        return None
    _attach_cache_headers(conditional, etag, policy)
    return conditional


def _finalize(request: HttpRequest, response: HttpResponseBase, etag: str, policy: ETagPolicy) -> HttpResponseBase:
    """视图跑完之后：给可缓存响应装头，客户端已持有同版本时把 200 降成 304。"""
    if not _is_cacheable_response(response):
        return response
    _attach_cache_headers(response, etag, policy)
    # 这里用带 response 的判定：304 由 Django 重建，并按 RFC 9110 §15.4.5 保留
    # Cache-Control / ETag / Vary / Date 等必需头与 cookie，省掉正文与它的传输。
    # `get_conditional_response` 的类型标注只收 `HttpResponse | None`（django-stubs），
    # 而本函数入参是更宽的 `HttpResponseBase`；能走到这里的响应已过 `_is_cacheable_response`
    # （非流式、200、JSON），实际就是 `HttpResponse`，故用 cast 收窄。
    return get_conditional_response(request, etag=etag, response=cast(HttpResponse, response)) or response


def _applicable_policy(request: HttpRequest) -> ETagPolicy | None:
    """该请求是否参与条件 GET：安全方法 + 客户端未要求 no-store + 路径命中策略。"""
    if request.method not in _SAFE_METHODS:
        return None
    if "no-store" in split_directive_names(request.headers.get("Cache-Control", "")):
        return None
    return etag_policy_for(request.path)


def _etag_for(request: HttpRequest, policy: ETagPolicy) -> str | None:
    """算出该请求的确定性 ETag；认证不到调用方或版本戳不可得时返回 None。"""
    caller = resolve_caller(request)
    if caller is None:
        return None
    scope = (policy.scope or user_scope)(request, caller)
    try:
        version = policy.version() or ""
    except _ETAG_FALLBACK_ERRORS:
        logger.warning(
            "etag_version_stamp_failed",
            extra={"action": "etag_version_stamp", "path": request.path, "policy": policy.path_prefix},
            exc_info=True,
        )
        return None
    if not version:
        return None
    return build_etag(version, scope, request)


class HttpETagMiddleware:
    """双模中间件：sync 链直接执行，async 链返回协程由 Django handler await。

    写法与 ``request_id.RequestIdMiddleware`` 一致：声明 ``sync_capable`` /
    ``async_capable``，async 链上给实例打 ``inspect.markcoroutinefunction``，
    否则整条 ASGI 中间件栈会被降级成 sync_to_async(thread_sensitive=True) 单线程串行。
    """

    sync_capable = True
    async_capable = True

    _is_async: bool
    get_response: Callable[..., Any]

    def __init__(self, get_response: Callable[..., Any]) -> None:
        self.get_response = get_response
        self._is_async = inspect.iscoroutinefunction(get_response)
        if self._is_async:
            inspect.markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        if self._is_async:
            return self._async_dispatch(request)
        return self._sync_dispatch(request)

    async def _async_dispatch(self, request: HttpRequest) -> Any:
        policy = _applicable_policy(request)
        if policy is None:
            return await self.get_response(request)
        # 认证与版本戳都是同步 IO（DB / 共享缓存）：默认 thread_sensitive=True 回
        # 单线程执行，与本仓其余 sync_to_async 同口径（thread_sensitive=False 被结构
        # 测试 test_db_pool_default_off.py 的 _ALLOWED_CALLS 钉死，不可新增）。
        etag = await sync_to_async(_etag_for)(request, policy)
        if etag is None:
            return await self.get_response(request)
        if policy.allow_pre_view_short_circuit:
            short_circuit = _short_circuit(request, etag, policy)
            if short_circuit is not None:
                return short_circuit
        return _finalize(request, await self.get_response(request), etag, policy)

    def _sync_dispatch(self, request: HttpRequest) -> Any:
        policy = _applicable_policy(request)
        if policy is None:
            return self.get_response(request)
        etag = _etag_for(request, policy)
        if etag is None:
            return self.get_response(request)
        if policy.allow_pre_view_short_circuit:
            short_circuit = _short_circuit(request, etag, policy)
            if short_circuit is not None:
                return short_circuit
        return _finalize(request, self.get_response(request), etag, policy)


__all__ = [
    "ETagPolicy",
    "HttpETagMiddleware",
    "aggregate_version_stamp",
    "build_etag",
    "canonical_query",
    "clear_etag_policies",
    "etag_policy_for",
    "register_etag_policy",
    "resolve_caller",
    "user_scope",
]
