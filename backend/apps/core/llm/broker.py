"""中央 LLM Key Broker —— 独立 ASGI 反向代理服务（Redis 原子租约 + 429 自动换 Key）。

## 为什么需要独立的中央 Key Broker

1. **进程内记账在多进程下必然顶穿网关**：``concurrency_per_key=3`` 时，一旦
   ``gunicorn + qcluster + 共享 MCP`` 超过 3 个进程，``FACHUAN_LLM_PROCESS_COUNT``
   折算公式 ``max(1, 3 // N) == 1`` 失效（总在飞上限反升成 ``N > 3``）。
2. **外部 Agent 子进程（pi / dsh / codex / antigravity / claude）拿不到单次请求边界**：
   它们在外部进程里做 N 次 ``tool → model`` 往返，Django 只能把单把明文 Key 写进配置，
   既无法在请求级精确占槽，也无法在遇到 429 时换下一把 Key。

本服务作为统一本地/内网入口（默认 ``127.0.0.1:8012``）彻底收口：

- 所有外部 Agent 只需把 ``base_url`` 指向 ``FACHUAN_KEY_BROKER_URL``（如
  ``http://127.0.0.1:8012/v1``），不再持有任何真实上游 Key；
- 每次 HTTP 请求进 Broker 后，经 :class:`apps.core.llm.key_pool.KeyPool` 在
  Redis ZSET（:mod:`apps.core.llm.redis_lease`）上**原子占槽 + 有界排队**，
  与 Django 服务通道、MCP 检索共享**同一组 Redis 租约键**；
- 长 SSE 流式响应自动启用后台租约续期，客户端断连/取消即刻 ``ZREM`` 释放；
- 上游返回 429/401/403/5xx 或传输异常（且尚未向客户端吐出正文）时，
  释放当前租约并按 ``Retry-After`` 写入跨进程冷却，**透明换下一把健康 Key 重试**；
- 客户端 4xx（如 400/422）不冷却、不重放，原样透传；
- 严格 SSRF 防护：上游 ``scheme://netloc`` 一律来自数据库 ``LLMProvider``，
  请求路径白名单校验，出网 ``httpx.AsyncClient(trust_env=False)`` 绕开系统代理。

## 运行方式

```bash
cd backend
PYTHONPATH=apiSystem:. uv run python -m apps.core.llm.broker
```
或根目录 ``make broker``（脚本 ``scripts/key_broker.sh``）。
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from apps.core.llm.backends.base import OpenAIProviderConfig
from apps.core.llm.key_pool import KeyPool, SlotLease, cooldown_hint, is_key_fault, key_lease_ttl_seconds, shared_pool
from apps.core.llm.redis_lease import redis_leases_available

logger = logging.getLogger(__name__)

# ── 环境变量契约（单一权威，供 pi / gateway_cache / dsh / scripts 共同引用）────

BROKER_URL_ENV = "FACHUAN_KEY_BROKER_URL"
BROKER_TOKEN_ENV = "FACHUAN_KEY_BROKER_TOKEN"
BROKER_HOST_ENV = "FACHUAN_KEY_BROKER_HOST"
BROKER_PORT_ENV = "FACHUAN_KEY_BROKER_PORT"
BROKER_WORKERS_ENV = "FACHUAN_KEY_BROKER_WORKERS"

DEFAULT_BROKER_HOST = "127.0.0.1"
DEFAULT_BROKER_PORT = 8012
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

#: 允许代理转发的路径白名单（防开放代理/SSRF）。
ALLOWED_PROXY_PATHS: tuple[str, ...] = (
    "/v1/chat/completions",
    "/v1/responses",
    "/v1/embeddings",
    "/v1/messages",
    "/v1/models",
)

#: 转发到上游时允许保留的客户端请求头（全小写）。
_FORWARD_REQUEST_HEADERS: frozenset[str] = frozenset(
    {
        "content-type",
        "accept",
        "anthropic-version",
        "anthropic-beta",
        "openai-beta",
        "x-request-id",
    }
)

#: 透传回客户端的上游响应头（全小写）。
_PASSTHROUGH_RESPONSE_HEADERS: tuple[str, ...] = (
    "content-type",
    "retry-after",
    "x-request-id",
    "cache-control",
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-reset-requests",
)

#: 连接池参数：面向 300+ 并发流式长连接。
_MAX_CONNECTIONS = 512
_MAX_KEEPALIVE_CONNECTIONS = 256
#: 续期周期占租约 TTL 的比例（例如 120s TTL 每 40s 续期一次）。
_HEARTBEAT_RATIO = 0.35
#: 请求体大小硬上限（32 MiB，防畸形大包打爆代理内存；足够多模态/长上下文）。
_MAX_BODY_BYTES = 32 * 1024 * 1024


def broker_url() -> str:
    """当前配置的中央 Key Broker 地址（为空表示未启用 HTTP 代理路由）。"""
    return (os.environ.get(BROKER_URL_ENV) or "").strip().rstrip("/")


def broker_token() -> str:
    """中央 Key Broker 鉴权令牌（优先 ``FACHUAN_KEY_BROKER_TOKEN``，兼容 ``FACHUAN_PI_GATEWAY_KEY``）。"""
    token = (os.environ.get(BROKER_TOKEN_ENV) or "").strip()
    if token:
        return token
    return (os.environ.get("FACHUAN_PI_GATEWAY_KEY") or "").strip()


def broker_enabled() -> bool:
    """是否已启用中央 HTTP Key Broker 路由。"""
    return bool(broker_url())


def _is_loopback_host(host: str) -> bool:
    return (host or "").strip().lower() in _LOOPBACK_HOSTS


class _UpstreamStatusError(Exception):
    """把上游 HTTP 错误包装成与 ``key_pool.is_key_fault`` / ``cooldown_hint`` 同口径的异常。"""

    def __init__(self, status_code: int, headers: httpx.Headers) -> None:
        super().__init__(f"upstream HTTP {status_code}")
        self.status_code = status_code
        self.response = type("_Resp", (), {"status_code": status_code, "headers": headers})()


def _extract_model(body: bytes, query_model: str = "") -> str:
    """从 JSON 请求体或查询参数提取模型名（失败返空串，绝不抛错）。"""
    if body:
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            model = str(parsed.get("model") or "").strip()
            if model:
                return model
    return (query_model or "").strip()


def _pick_provider(
    providers: list[OpenAIProviderConfig],
    model: str,
    *,
    preferred_name: str = "",
) -> OpenAIProviderConfig | None:
    """从启用的平台列表中挑出匹配目标模型/平台名的配置（与 ``openai_compatible`` 同口径）。"""
    enabled = [p for p in providers if p.enabled and p.base_url]
    if not enabled:
        return None
    if preferred_name:
        target = preferred_name.strip().lower()
        for provider in enabled:
            if provider.name.strip().lower() == target:
                return provider
    used = (model or "").strip()
    if used:
        for provider in enabled:
            if used in provider.all_models:
                return provider
        for provider in enabled:
            if (provider.embedding_model or "").strip() == used:
                return provider
    return min(enabled, key=lambda p: (p.priority, p.name))


def _normalize_proxy_path(raw_path: str) -> str | None:
    """校验并规整代理路径；不在白名单或含路径穿越则返回 ``None``。"""
    path = (raw_path or "").strip()
    if ".." in path or "\\" in path:
        return None
    if len(path) > 1:
        path = path.rstrip("/")
    # 兼容客户端把 base_url 配成 http://127.0.0.1:8012（不带 /v1）或 .../v1（重复拼出 /v1/v1/...）
    if path.startswith("/v1/v1/"):
        path = path[len("/v1") :]
    if path in ALLOWED_PROXY_PATHS:
        return path
    return None


def _build_upstream_url(base_url: str, proxy_path: str, query: str) -> str | None:
    """拼装上游目标 URL（严格 SSRF 闸门：scheme 与 netloc 只取自 DB 配置）。"""
    parts = urlsplit((base_url or "").strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    base_path = parts.path.rstrip("/")
    if base_path.endswith("/v1") and proxy_path.startswith("/v1"):
        base_path = base_path[: -len("/v1")]
    return urlunsplit((parts.scheme, parts.netloc, base_path + proxy_path, query, ""))


def _extract_client_token(headers: Any) -> str:
    auth = str(headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    x_key = str(headers.get("x-api-key") or "").strip()
    if x_key:
        return x_key
    return ""


def _check_auth(headers: Any, expected_token: str) -> bool:
    if not expected_token:
        return True
    provided = _extract_client_token(headers)
    if not provided:
        return False
    return hmac.compare_digest(provided, expected_token)


def _passthrough_headers(upstream_headers: httpx.Headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in _PASSTHROUGH_RESPONSE_HEADERS:
        value = upstream_headers.get(name)
        if value is not None:
            out[name] = value
    return out


def _build_upstream_headers(request_headers: Any, *, api_key: str, proxy_path: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name in _FORWARD_REQUEST_HEADERS:
        val = request_headers.get(name)
        if val:
            headers[name] = str(val)
    headers.setdefault("content-type", "application/json")
    headers.setdefault("accept", "*/*")
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
        if proxy_path == "/v1/messages":
            headers["x-api-key"] = api_key
    return headers


def _json_error(status_code: int, message: str, *, code: str, retry_after: int | None = None) -> Any:
    from starlette.responses import JSONResponse

    headers = {"retry-after": str(retry_after)} if retry_after is not None else None
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}},
        status_code=status_code,
        headers=headers,
    )


async def _heartbeat_loop(pool: KeyPool, lease: SlotLease, lease_ttl: float) -> None:
    """在长流式请求期间定期续期 Redis 租约，避免 300s 响应跑到一半租约过期。"""
    interval = max(5.0, lease_ttl * _HEARTBEAT_RATIO)
    while True:
        await asyncio.sleep(interval)
        pool.renew_slot(lease, lease_ttl=lease_ttl)


async def _default_load_providers() -> list[OpenAIProviderConfig]:
    from apps.core.services.llm_provider_service import LLMProviderService

    return await LLMProviderService.aget_providers()


ProviderLoader = Callable[[], Awaitable[list[OpenAIProviderConfig]]]


class KeyBrokerApp:
    """中央 Key Broker ASGI 服务封装（可单测注入 ``provider_loader`` 与 ``http_client``）。"""

    def __init__(
        self,
        *,
        provider_loader: ProviderLoader | None = None,
        http_client: httpx.AsyncClient | None = None,
        auth_token: str | None = None,
    ) -> None:
        self._provider_loader: ProviderLoader = provider_loader or _default_load_providers
        self._external_client = http_client
        self._client: httpx.AsyncClient | None = http_client
        self._auth_token = auth_token if auth_token is not None else broker_token()

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # trust_env=False：内网网关必须绕过宿主代理（见 docs/harness/pitfalls.md PIT-027）。
            # timeout=None：SSE 长流不能被全局读超时切断，超时由上下游各自控制。
            self._client = httpx.AsyncClient(  # nosec B113
                trust_env=False,
                timeout=None,  # noqa: S113
                limits=httpx.Limits(
                    max_connections=_MAX_CONNECTIONS,
                    max_keepalive_connections=_MAX_KEEPALIVE_CONNECTIONS,
                ),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and self._external_client is None:
            await self._client.aclose()
            self._client = None

    def _pool_for(self, provider: OpenAIProviderConfig) -> KeyPool:
        return shared_pool(
            provider.name,
            provider.api_keys,
            provider.concurrency_per_key,
            provider.key_model_scopes,
            rpm_limit=provider.rpm_limit,
            tpm_limit=provider.tpm_limit,
        )

    async def handle_healthz(self, _request: Any) -> Any:
        from starlette.responses import JSONResponse

        return JSONResponse({"ok": True, "redis": redis_leases_available()})

    async def handle_status(self, request: Any) -> Any:
        from starlette.responses import JSONResponse

        if not _check_auth(request.headers, self._auth_token):
            return _json_error(401, "invalid broker token", code="authentication_error")

        providers = await self._provider_loader()
        rows: list[dict[str, Any]] = []
        for provider in providers:
            if not provider.enabled:
                continue
            pool = self._pool_for(provider)
            active = pool.active_counts
            snap = pool.snapshot()
            key_count = len(pool.keys)
            limit = pool.configured_limit
            rows.append(
                {
                    "name": provider.name,
                    "base_url": provider.base_url,
                    "key_count": key_count,
                    "concurrency_per_key": limit,
                    "total_capacity": key_count * limit if limit else 0,
                    "active_total": sum(active),
                    "active_per_key": active,
                    "cooling_count": sum(1 for item in snap if item.get("cooling")),
                    "snapshot": snap,
                }
            )
        return JSONResponse(
            {
                "ok": True,
                "redis_available": redis_leases_available(),
                "providers": rows,
            }
        )

    async def handle_proxy(self, request: Any) -> Any:
        from starlette.responses import Response, StreamingResponse

        if not _check_auth(request.headers, self._auth_token):
            return _json_error(401, "invalid broker token", code="authentication_error")

        proxy_path = _normalize_proxy_path(request.url.path)
        if proxy_path is None:
            return _json_error(403, f"path not allowed: {request.url.path}", code="forbidden_path")

        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > _MAX_BODY_BYTES:
            return _json_error(413, "request body too large", code="payload_too_large")

        body = await request.body()
        if len(body) > _MAX_BODY_BYTES:
            return _json_error(413, "request body too large", code="payload_too_large")

        model = _extract_model(body, request.query_params.get("model", ""))
        preferred_provider = str(request.headers.get("x-fachuan-provider") or "").strip()
        providers = await self._provider_loader()
        provider = _pick_provider(providers, model, preferred_name=preferred_provider)
        if provider is None:
            return _json_error(503, "no enabled LLMProvider configured", code="provider_unavailable")

        upstream_url = _build_upstream_url(provider.base_url, proxy_path, request.url.query)
        if upstream_url is None:
            return _json_error(503, "invalid upstream provider base_url", code="provider_misconfigured")

        # 无 Key 平台（如本地免鉴权 vLLM）：直接透传，不占 Key 槽位
        if not provider.api_keys:
            return await self._forward_keyless(request, upstream_url, proxy_path, body)

        pool = self._pool_for(provider)
        if model and not pool.has_key_for(model):
            return _json_error(
                403,
                f"provider {provider.name!r} has no key authorized for model {model!r}",
                code="model_not_authorized",
            )

        lease_ttl = max(key_lease_ttl_seconds(), min(float(provider.timeout or 300.0) + 30.0, 600.0))
        attempts = pool.attempt_budget(model)
        last_error_resp: tuple[int, dict[str, str], bytes] | None = None
        last_transport_err: BaseException | None = None
        client = self._get_client()

        for attempt in range(attempts):
            lease = await pool.aacquire_slot(model, lease_ttl=lease_ttl)
            if lease is None:
                break

            heartbeat: asyncio.Task[None] | None = None
            if lease.distributed:
                heartbeat = asyncio.create_task(_heartbeat_loop(pool, lease, lease_ttl))

            headers = _build_upstream_headers(request.headers, api_key=lease.key, proxy_path=proxy_path)
            upstream_req = client.build_request(request.method, upstream_url, headers=headers, content=body)
            try:
                upstream_resp = await client.send(upstream_req, stream=True)
            except (httpx.HTTPError, OSError) as exc:
                await _cancel_task(heartbeat)
                pool.release_slot(lease, success=False, model=model, error=exc)
                last_transport_err = exc
                logger.warning(
                    "Key Broker 上游连接失败（将换 Key 重试 %d/%d）：provider=%s model=%s err=%s",
                    attempt + 1,
                    attempts,
                    provider.name,
                    model or "*",
                    type(exc).__name__,
                )
                continue

            if upstream_resp.status_code >= 400:
                err_body = await upstream_resp.aread()
                err_headers = _passthrough_headers(upstream_resp.headers)
                err_status = upstream_resp.status_code
                status_exc = _UpstreamStatusError(err_status, upstream_resp.headers)
                await upstream_resp.aclose()
                await _cancel_task(heartbeat)
                pool.release_slot(
                    lease,
                    success=False,
                    model=model,
                    error=status_exc,
                    cooldown_seconds=cooldown_hint(status_exc),
                )
                if not is_key_fault(status_exc):
                    # 400 / 422 等客户端错：绝不换 Key 重放，直接原样返回
                    return Response(content=err_body, status_code=err_status, headers=err_headers)
                last_error_resp = (err_status, err_headers, err_body)
                logger.warning(
                    "Key Broker 上游返回 HTTP %d（换 Key 重试 %d/%d）：provider=%s model=%s key_index=%d",
                    err_status,
                    attempt + 1,
                    attempts,
                    provider.name,
                    model or "*",
                    lease.index + 1,
                )
                continue

            # 2xx / 3xx：流式透传，保证无论正常结束还是客户端断开都立刻归还 Redis 租约
            resp_headers = _passthrough_headers(upstream_resp.headers)

            async def _stream_body(
                _resp: httpx.Response = upstream_resp,
                _lease: SlotLease = lease,
                _hb: asyncio.Task[None] | None = heartbeat,
            ) -> Any:
                ok = False
                stream_exc: BaseException | None = None
                try:
                    async for chunk in _resp.aiter_bytes():
                        yield chunk
                    ok = True
                except (GeneratorExit, asyncio.CancelledError):
                    ok = True
                    raise
                except (httpx.HTTPError, OSError) as exc:
                    stream_exc = exc
                    raise
                finally:
                    await _cancel_task(_hb)
                    with contextlib.suppress(httpx.HTTPError, OSError, RuntimeError):
                        await _resp.aclose()
                    pool.release_slot(
                        _lease,
                        success=ok,
                        model=model,
                        error=None if ok else stream_exc,
                    )

            return StreamingResponse(
                _stream_body(),
                status_code=upstream_resp.status_code,
                headers=resp_headers,
            )

        # 所有尝试均未成功
        if last_error_resp is not None:
            status_code, err_headers, err_body = last_error_resp
            return Response(content=err_body, status_code=status_code, headers=err_headers)
        if last_transport_err is not None:
            return _json_error(
                502, f"upstream transport error: {type(last_transport_err).__name__}", code="bad_gateway"
            )
        if pool.rate_limited(model):
            return _json_error(
                429,
                f"provider {provider.name!r} keys are all busy or rate-limited, please retry",
                code="rate_limit_error",
                retry_after=5,
            )
        return _json_error(503, f"provider {provider.name!r} has no available key", code="no_available_key")

    async def _forward_keyless(self, request: Any, upstream_url: str, proxy_path: str, body: bytes) -> Any:
        from starlette.responses import StreamingResponse

        client = self._get_client()
        headers = _build_upstream_headers(request.headers, api_key="", proxy_path=proxy_path)
        upstream_req = client.build_request(request.method, upstream_url, headers=headers, content=body)
        try:
            upstream_resp = await client.send(upstream_req, stream=True)
        except (httpx.HTTPError, OSError) as exc:
            return _json_error(502, f"upstream transport error: {type(exc).__name__}", code="bad_gateway")

        resp_headers = _passthrough_headers(upstream_resp.headers)

        async def _stream_keyless() -> Any:
            try:
                async for chunk in upstream_resp.aiter_bytes():
                    yield chunk
            finally:
                with contextlib.suppress(httpx.HTTPError, OSError, RuntimeError):
                    await upstream_resp.aclose()

        return StreamingResponse(_stream_keyless(), status_code=upstream_resp.status_code, headers=resp_headers)

    def asgi_app(self) -> Any:
        from starlette.applications import Starlette
        from starlette.routing import Route

        @contextlib.asynccontextmanager
        async def _lifespan(_app: Any) -> Any:
            try:
                yield
            finally:
                await self.close()

        return Starlette(
            routes=[
                Route("/healthz", self.handle_healthz, methods=["GET"]),
                Route("/broker/status", self.handle_status, methods=["GET"]),
                Route("/{path:path}", self.handle_proxy, methods=["POST", "GET"]),
            ],
            lifespan=_lifespan,
        )


async def _cancel_task(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def create_broker_app(
    *,
    provider_loader: ProviderLoader | None = None,
    http_client: httpx.AsyncClient | None = None,
    auth_token: str | None = None,
) -> Any:
    """创建中央 Key Broker ASGI 应用（供 uvicorn 与单测复用）。"""
    return KeyBrokerApp(
        provider_loader=provider_loader,
        http_client=http_client,
        auth_token=auth_token,
    ).asgi_app()


def _bootstrap_django() -> None:
    """独立进程启动时初始化 Django（使 ORM 与 RedisCache 就绪）。"""
    backend_dir = Path(__file__).resolve().parents[3]
    api_system_dir = backend_dir / "apiSystem"
    for entry in (str(api_system_dir), str(backend_dir)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apiSystem.settings")
    import django

    django.setup()


def main() -> None:
    """CLI 入口：``python -m apps.core.llm.broker``。"""
    _bootstrap_django()

    host = (os.environ.get(BROKER_HOST_ENV) or DEFAULT_BROKER_HOST).strip()
    port = int(os.environ.get(BROKER_PORT_ENV) or DEFAULT_BROKER_PORT)
    token = broker_token()
    if not _is_loopback_host(host) and not token:
        raise RuntimeError(f"禁止在非回环地址 ({host}) 上无鉴权启动中央 Key Broker；请先设置 {BROKER_TOKEN_ENV}")

    import uvicorn

    logger.info(
        "中央 LLM Key Broker 启动: http://%s:%d (redis=%s, auth=%s)",
        host,
        port,
        redis_leases_available(),
        "enabled" if token else "loopback-open",
    )
    uvicorn.run(
        create_broker_app(),
        host=host,
        port=port,
        log_level=os.environ.get("FACHUAN_KEY_BROKER_LOG_LEVEL", "info").lower(),
        access_log=False,
        timeout_keep_alive=30,
    )


if __name__ == "__main__":  # pragma: no cover
    main()


__all__ = [
    "ALLOWED_PROXY_PATHS",
    "BROKER_HOST_ENV",
    "BROKER_PORT_ENV",
    "BROKER_TOKEN_ENV",
    "BROKER_URL_ENV",
    "BROKER_WORKERS_ENV",
    "DEFAULT_BROKER_HOST",
    "DEFAULT_BROKER_PORT",
    "KeyBrokerApp",
    "broker_enabled",
    "broker_token",
    "broker_url",
    "create_broker_app",
]
