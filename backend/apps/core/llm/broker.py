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
- 入口有进程内并发护栏（``FACHUAN_KEY_BROKER_MAX_INFLIGHT``）：配额满时最多等
  ``FACHUAN_KEY_BROKER_OVERLOAD_WAIT_SECONDS``（默认 0.25s）就立刻 429
  ``broker_overloaded``。它保护的是**单事件循环**，不是上游配额；
- 单请求在「等一把可用 Key」上的总预算是 ``FACHUAN_KEY_BROKER_REQUEST_WAIT_SECONDS``
  （默认 20s），换 Key 重试共用这份预算，不再每把 Key 各开 15s；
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
import inspect
import json
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from django.core.exceptions import ImproperlyConfigured

from apps.core.http.model_egress import model_origin_allowed
from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.llm.backends.base import OpenAIProviderConfig
from apps.core.llm.key_pool import KeyPool, SlotLease, cooldown_hint, is_key_fault, key_lease_ttl_seconds, shared_pool
from apps.core.llm.redis_lease import redis_leases_available

logger = logging.getLogger(__name__)

# ── 环境变量契约（单一权威，供 pi / gateway_cache / dsh / scripts 共同引用）────

BROKER_URL_ENV = "FACHUAN_KEY_BROKER_URL"
BROKER_TOKEN_ENV = "FACHUAN_KEY_BROKER_TOKEN"
#: 每客户端独立凭据（C-08 增强）：逗号分隔的 ``<调用方名>:<令牌>``，与单令牌兼容并存。
BROKER_TOKENS_ENV = "FACHUAN_KEY_BROKER_TOKENS"
#: 仅本机临时调试的显式无鉴权逃逸口（只允许回环监听；启动日志必告警，C-08）。
BROKER_ALLOW_UNAUTH_ENV = "FACHUAN_KEY_BROKER_ALLOW_UNAUTH"
BROKER_HOST_ENV = "FACHUAN_KEY_BROKER_HOST"
BROKER_PORT_ENV = "FACHUAN_KEY_BROKER_PORT"
BROKER_WORKERS_ENV = "FACHUAN_KEY_BROKER_WORKERS"
#: 进程内入口并发上限（保护事件循环；不是上游 Key 配额）。
BROKER_MAX_INFLIGHT_ENV = "FACHUAN_KEY_BROKER_MAX_INFLIGHT"
BROKER_CLIENT_RPM_ENV = "FACHUAN_KEY_BROKER_CLIENT_RPM"
#: 是否允许请求头 ``x-fachuan-provider`` 覆盖平台选择（默认允许，设为 0/false/no/off 关闭）。
#: 关闭后带该请求头的请求回 403 ``provider_override_forbidden``，防止持任一令牌的调用方
#: 把请求导向另一家（可能是外部）平台。
BROKER_ALLOW_PROVIDER_OVERRIDE_ENV = "FACHUAN_KEY_BROKER_ALLOW_PROVIDER_OVERRIDE"
#: 拿不到入口配额时最多等多久（秒），超时立刻 429 ``broker_overloaded``。
BROKER_OVERLOAD_WAIT_ENV = "FACHUAN_KEY_BROKER_OVERLOAD_WAIT_SECONDS"
#: 单请求在「等一把可用 Key」上能花的总预算（秒），换 Key 重试共用。
BROKER_REQUEST_WAIT_ENV = "FACHUAN_KEY_BROKER_REQUEST_WAIT_SECONDS"

DEFAULT_BROKER_HOST = "127.0.0.1"
DEFAULT_BROKER_PORT = 8012
DEFAULT_BROKER_WORKERS = 1
DEFAULT_BROKER_MAX_INFLIGHT = 512
DEFAULT_BROKER_OVERLOAD_WAIT_SECONDS = 0.25
DEFAULT_BROKER_REQUEST_WAIT_SECONDS = 20.0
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

#: per-caller 60s 窗口计数键前缀（Redis 跨 worker 共享；同窗口内按调用方名计数）。
_CALLER_RPM_KEY_PREFIX = "broker:caller:rpm:"
_CALLER_TOKENS_KEY_PREFIX = "broker:caller:tokens:"
#: 窗口计数键 TTL（秒）：两倍窗口，保证跨分钟边界时上一窗口的键自然过期。
_CALLER_COUNTER_TTL_SECONDS = 120
#: per-caller Redis 计数要吞掉的预期失败（显式具名元组：mypy 不接受 except 里展开 *tuple）。
_CALLER_COUNT_ERRORS: tuple[type[BaseException], ...] = (TypeError, ValueError, ImproperlyConfigured, *CACHE_ERRORS)


def broker_url() -> str:
    """当前配置的中央 Key Broker 地址（为空表示未启用 HTTP 代理路由）。"""
    return (os.environ.get(BROKER_URL_ENV) or "").strip().rstrip("/")


def broker_token() -> str:
    """中央 Key Broker 鉴权令牌（优先 ``FACHUAN_KEY_BROKER_TOKEN``，兼容 ``FACHUAN_PI_GATEWAY_KEY``）。

    这是客户端（各 Agent 进程）拿来当 apiKey 的**单值**令牌；Broker 侧的服务端校验
    用 :func:`broker_auth_tokens`（单令牌 + 多令牌允许列表的并集）。
    """
    token = (os.environ.get(BROKER_TOKEN_ENV) or "").strip()
    if token:
        return token
    return (os.environ.get("FACHUAN_PI_GATEWAY_KEY") or "").strip()


def broker_auth_identities() -> dict[str, str]:
    """Broker 接受的调用方身份表 ``{调用方名: 令牌}``（每客户端独立凭据，C-08 增强）。

    两种配置按出现顺序合并去重，任一令牌命中即鉴权通过：

    - 单令牌 ``FACHUAN_KEY_BROKER_TOKEN``（或旧名 ``FACHUAN_PI_GATEWAY_KEY``）——
      老部署一行不动照常工作，调用方名记为 ``default``；
    - 多令牌 ``FACHUAN_KEY_BROKER_TOKENS``：逗号分隔的 ``<调用方名>:<令牌>``
      （也接受不带名字的裸令牌，调用方名记为 ``unnamed`` / ``unnamed-2`` …）。
      名字只作运维对账/审计日志用途，**不参与鉴权判定**；空项与空令牌跳过，首尾空白
      去掉。重名时按出现顺序补 ``-2``/``-3`` 后缀，保证每个令牌都保留、不会被静默丢弃。
      裸令牌请勿含 ``:``（会被当成 ``名:令牌``）。

    两者都为空时返回空字典（是否接受无鉴权请求只由
    :func:`broker_allow_unauth` 决定，默认 fail-closed）。
    """
    identities: dict[str, str] = {}
    used_names: set[str] = set()
    seen_tokens: set[str] = set()

    def _add(name: str, token: str) -> None:
        candidate = (token or "").strip()
        if not candidate or candidate in seen_tokens:
            return
        base = (name or "").strip() or "unnamed"
        unique = base
        suffix = 2
        while unique in used_names:
            unique = f"{base}-{suffix}"
            suffix += 1
        identities[unique] = candidate
        used_names.add(unique)
        seen_tokens.add(candidate)

    raw_many = os.environ.get(BROKER_TOKENS_ENV) or ""
    for entry in raw_many.split(","):
        item = entry.strip()
        if not item:
            continue
        if ":" in item:
            name, _, raw_candidate = item.partition(":")
        else:
            name, raw_candidate = "unnamed", item
        _add(name, raw_candidate)
    single = broker_token()
    if single:
        _add("default", single)
    return identities


def broker_auth_tokens() -> tuple[str, ...]:
    """Broker 接受的全部客户端令牌（:func:`broker_auth_identities` 的兼容元组视图）。

    两种配置合并后按出现顺序去重，任一命中即鉴权通过；两者都为空时返回空元组。
    """
    return tuple(broker_auth_identities().values())


def broker_allow_unauth() -> bool:
    """是否显式开启了「回环无鉴权」逃逸口（``FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1``）。

    默认 ``False``：中央 Key Broker 无论如何监听都必须设置 :func:`broker_token`，
    否则拒绝启动（C-08）。loopback 是主机级共享，不是用户级隔离，不能当信任边界。
    只有本机临时调试才显式设为 ``1``/``true``/``yes``/``on``，启动日志会打 WARNING。
    """
    raw = (os.environ.get(BROKER_ALLOW_UNAUTH_ENV) or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def broker_provider_override_allowed() -> bool:
    """是否允许 ``x-fachuan-provider`` 请求头覆盖平台选择（默认允许，保持既有行为）。

    任一持 token 的调用方都可以用该请求头把请求导向另一家平台（例如从本地 vLLM 切到
    外部网关）。默认保持开启以兼容现有多平台调用方；设为 ``0/false/no/off`` 可关闭，
    关闭后带该头的请求一律 403 ``provider_override_forbidden``。
    """
    raw = (os.environ.get(BROKER_ALLOW_PROVIDER_OVERRIDE_ENV) or "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def broker_enabled() -> bool:
    """是否已启用中央 HTTP Key Broker 路由。"""
    return bool(broker_url())


def _is_loopback_host(host: str) -> bool:
    return (host or "").strip().lower() in _LOOPBACK_HOSTS


def _env_number(name: str, default: float, low: float, high: float) -> float:
    """读一个数值型环境变量并夹到 ``[low, high]``（非法值回落默认，绝不让代理启动失败）。"""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(low, min(float(raw), high))
    except ValueError:
        logger.warning("%s 不是数字（%r），按默认 %s 处理", name, raw, default)
        return default


def _env_int(name: str, default: int, low: int, high: int) -> int:
    return int(_env_number(name, float(default), float(low), float(high)))


def broker_max_inflight() -> int:
    """进程内入口并发上限（每个 worker 进程各一份，默认 512，夹 1..20000）。"""
    return _env_int(BROKER_MAX_INFLIGHT_ENV, DEFAULT_BROKER_MAX_INFLIGHT, 1, 20000)


def broker_overload_wait_seconds() -> float:
    """拿不到入口配额时最多等多久（秒，默认 0.25；超过就立即 429）。"""
    return _env_number(BROKER_OVERLOAD_WAIT_ENV, DEFAULT_BROKER_OVERLOAD_WAIT_SECONDS, 0.0, 10.0)


def broker_request_wait_seconds() -> float:
    """单请求等 Key 槽位的总预算（秒，默认 20，夹 0..120）。"""
    return _env_number(BROKER_REQUEST_WAIT_ENV, DEFAULT_BROKER_REQUEST_WAIT_SECONDS, 0.0, 120.0)


def _resolve_workers() -> int:
    """uvicorn worker 进程数（默认 1，夹 1..32）。"""
    return _env_int(BROKER_WORKERS_ENV, DEFAULT_BROKER_WORKERS, 1, 32)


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
    """从启用的平台列表中挑出匹配目标模型/平台名的配置（与 ``openai_compatible`` 同口径）。

    V2-new-7 fail-closed：显式模型未在任何启用平台的 ``all_models`` 中声明时返回
    ``None``（调用方回 503 ``model_not_declared``）；仅当模型为空时才取最高
    优先级的启用平台作为默认平台选择。``preferred_name`` 指定平台时，若同时给了
    非空模型，要求该平台显式声明该模型，否则也不放行。
    """
    enabled = [p for p in providers if p.enabled and p.base_url]
    if not enabled:
        return None
    used = (model or "").strip()
    if preferred_name:
        target = preferred_name.strip().lower()
        for provider in enabled:
            if provider.name.strip().lower() == target:
                if used and used not in provider.all_models and (provider.embedding_model or "").strip() != used:
                    return None
                return provider
        return None
    if used:
        for provider in enabled:
            if used in provider.all_models:
                return provider
        for provider in enabled:
            if (provider.embedding_model or "").strip() == used:
                return provider
        return None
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
    from apps.core.llm.provider_endpoint import is_local_or_private_url

    parts = urlsplit((base_url or "").strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    if parts.scheme == "http" and not is_local_or_private_url(base_url):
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


def _normalize_auth_identities(
    expected_tokens: str | Iterable[str] | Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    """把单个令牌 / 令牌集合 / ``{名: 令牌}`` 归一成 ``((调用方名, 令牌), ...)``。"""
    if isinstance(expected_tokens, str):
        return (("default", expected_tokens),) if expected_tokens else ()
    if isinstance(expected_tokens, Mapping):
        out: list[tuple[str, str]] = []
        for name, token in expected_tokens.items():
            value = str(token or "")
            if value:
                out.append((str(name or "").strip() or "unnamed", value))
        return tuple(out)
    out = []
    unnamed = 0
    for token in expected_tokens:
        value = str(token or "")
        if not value:
            continue
        unnamed += 1
        name = "unnamed" if unnamed == 1 else f"unnamed-{unnamed}"
        out.append((name, value))
    return tuple(out)


def _caller_redis_client() -> Any | None:
    """取**原生** Redis 客户端用于 per-caller 计数；不可用/未就绪时返回 ``None``（不抛）。

    取法沿用 ``backend/mcp_server/cancellation.py::_redis_client``：Django
    ``CACHES['default'].BACKEND`` 含 ``redis`` 时，经 ``cache._cache.get_client(None, write=True)``
    或 ``django-redis`` 的 ``cache.client.get_client(write=True)`` 拿底层客户端（绕过 Django
    cache 的键加工，直接写裸键 ``broker:caller:...``）。Broker 可能在未初始化 Django
    settings 的进程里跑（如 ``create_broker_app`` 单测），取不到一律返回 ``None``，
    由调用方回退进程内 ``_client_counts``。
    """
    try:
        from django.conf import settings
    except ImportError:
        return None
    try:
        if not settings.configured:
            return None
        backend = str(((getattr(settings, "CACHES", None) or {}).get("default") or {}).get("BACKEND", ""))
        if "redis" not in backend.lower():
            return None
        from django.core.cache import cache

        inner = getattr(cache, "_cache", None)
        get_client = getattr(inner, "get_client", None)
        if callable(get_client):
            client = get_client(None, write=True)
            if client is not None and hasattr(client, "incr"):
                return client
        legacy = getattr(cache, "client", None)
        if legacy is not None and hasattr(legacy, "get_client"):
            client = legacy.get_client(write=True)
            if client is not None and hasattr(client, "incr"):
                return client
    except _CALLER_COUNT_ERRORS:
        logger.debug("Key Broker 取 Redis 客户端失败，per-caller 计数回退进程内", exc_info=True)
    return None


def _check_auth(
    headers: Any,
    expected_tokens: str | Iterable[str] | Mapping[str, str],
    *,
    allow_unauth: bool = False,
) -> str | None:
    """校验客户端令牌（fail-closed，C-08）；命中返回调用方名，否则返回 ``None``。

    ``expected_tokens`` 可以是单个令牌、令牌集合或 ``{调用方名: 令牌}``（每客户端独立
    凭据，**任一**命中即通过）。没有任何已配置令牌时**默认拒绝**（返回 ``None``）：只有
    显式开启 ``allow_unauth``（``FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1``）才放行并返回
    ``"anonymous"``（保持原 ``bool(allow_unauth)`` 放行语义）。回环地址并不构成信任边界
    ——同机任意进程都能访问 ``127.0.0.1:8012``。

    防时序：先对**全部**候选各做一次常数时间比较，再按首个命中确定调用方名，绝不提前
    return；未命中的请求也走完同样次数的比较。

    ``hmac.compare_digest`` 比较 ``str`` 时只接受 ASCII，遇到非 ASCII 会抛 ``TypeError``；
    HTTP 头经 Starlette 按 latin-1 解码后可带 U+0080–U+00FF（obs-text 字节），未鉴权即可把
    401 变成 500。这里统一先转 bytes 再比：``surrogatepass`` 对任意 ``str``（含代理码位）
    恒可编码且保持双射，不会因请求头内容抛异常，也保持「对全部候选都做一次比较」的语义。
    """
    candidates = _normalize_auth_identities(expected_tokens)
    if not candidates:
        return "anonymous" if allow_unauth else None
    provided = _extract_client_token(headers)
    if not provided:
        return None
    provided_bytes = provided.encode("utf-8", "surrogatepass")
    matches = [
        hmac.compare_digest(provided_bytes, candidate.encode("utf-8", "surrogatepass"))
        for _name, candidate in candidates
    ]
    if not any(matches):
        return None
    return candidates[matches.index(True)][0]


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


def _read_pool_status(pool: KeyPool) -> tuple[list[int], list[dict[str, Any]], list[dict[str, Any]]]:
    """读一次池子的在飞数 + 冷却快照 + 60 秒 rpm/tpm 快照（同步 Redis 读，供 ``asyncio.to_thread`` 调用）。"""
    active = pool.active_counts
    return active, pool.snapshot(), pool.rate_snapshot()


def _json_error(
    status_code: int,
    message: str,
    *,
    code: str,
    retry_after: int | None = None,
    close_connection: bool = False,
) -> Any:
    from starlette.responses import JSONResponse

    headers: dict[str, str] = {}
    if retry_after is not None:
        headers["retry-after"] = str(retry_after)
    if close_connection:
        # 请求体没读完就拒（413）：显式关连接，别让 keep-alive 上残留的大包继续占读循环。
        headers["connection"] = "close"
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}},
        status_code=status_code,
        headers=headers,
    )


#: 非流式响应体最多缓存多少字节用于解析 usage（超出则放弃统计，按 0 处理）。
_USAGE_BODY_MAX_BYTES = 1024 * 1024
#: 流式 SSE 单行缓冲上限（超出则丢弃该行缓冲，避免无界占用内存）。
_USAGE_SSE_LINE_MAX_BYTES = 1024 * 1024


def _nonneg_int(value: Any) -> int:
    """把 usage 字段转成非负 int（bool / 非数字 / 负数按 0）。"""
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _first_usage_int(usage: Mapping[str, Any], *keys: str) -> int:
    """按顺序取 usage 里第一个存在的整数字段。"""
    for key in keys:
        if key in usage:
            return _nonneg_int(usage.get(key))
    return 0


class _UsageAccumulator:
    """跨 SSE 事件/整段 JSON 累计 usage（兼容 OpenAI chat/responses 与 Anthropic messages）。

    - OpenAI chat：``usage.prompt_tokens`` / ``completion_tokens`` / ``total_tokens``；
    - OpenAI responses：``usage.input_tokens`` / ``output_tokens`` / ``total_tokens``；
    - Anthropic messages：非流式 ``usage.input_tokens`` / ``output_tokens``；流式
      ``message_start.message.usage``（输入）与 ``message_delta.usage``（输出）。

    分片事件按字段取最大值累计（Anthropic 的输入/输出常分在两个事件里，取 max 后再相加），
    绝不记录任何正文内容。
    """

    def __init__(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def observe(self, payload: Any) -> None:
        if not isinstance(payload, Mapping):
            return
        self._observe_usage(payload.get("usage"))
        message = payload.get("message")
        if isinstance(message, Mapping):
            self._observe_usage(message.get("usage"))
        response = payload.get("response")
        if isinstance(response, Mapping):
            self._observe_usage(response.get("usage"))

    def _observe_usage(self, usage: Any) -> None:
        if not isinstance(usage, Mapping):
            return
        prompt = _first_usage_int(usage, "prompt_tokens", "input_tokens")
        completion = _first_usage_int(usage, "completion_tokens", "output_tokens")
        total = _first_usage_int(usage, "total_tokens")
        self.prompt_tokens = max(self.prompt_tokens, prompt)
        self.completion_tokens = max(self.completion_tokens, completion)
        self.total_tokens = max(self.total_tokens, total, self.prompt_tokens + self.completion_tokens)

    @property
    def total(self) -> int:
        return max(0, self.total_tokens)


class _ResponseUsageParser:
    """增量解析上游响应的 token 用量（只取 usage 数字，不保留正文）。

    上游响应在本 Broker 里一律以 ``aiter_bytes`` 透传（不论客户端是否流式），所以这里
    同时处理两种形态：``text/event-stream`` 按行扫描 ``data:`` 里的 JSON；其它响应在
    体积不超过 :data:`_USAGE_BODY_MAX_BYTES` 时整段缓存、结束时解析一次 JSON。
    解析失败/缺失/超限一律按 0（保持原有行为，不影响转发）。
    """

    def __init__(self, *, content_type: str = "") -> None:
        self._sse = "text/event-stream" in (content_type or "").lower()
        self._acc = _UsageAccumulator()
        self._buffer = bytearray()
        self._stopped = False
        self._limit = _USAGE_SSE_LINE_MAX_BYTES if self._sse else _USAGE_BODY_MAX_BYTES

    def feed(self, chunk: bytes) -> None:
        if not chunk or self._stopped:
            return
        if not self._sse:
            if len(self._buffer) + len(chunk) > self._limit:
                # 响应体过大：放弃统计，不能让审计缓存拖垮内存。
                self._stopped = True
                self._buffer.clear()
                return
            self._buffer.extend(chunk)
            return
        self._buffer.extend(chunk)
        self._drain_sse(final=False)

    def finish(self) -> int:
        """收尾并返回累计的 total tokens（解析不到按 0）。"""
        if self._sse:
            self._drain_sse(final=True)
        elif self._buffer and not self._stopped:
            self._observe_json(bytes(self._buffer))
        self._buffer.clear()
        return self._acc.total

    def _drain_sse(self, *, final: bool) -> None:
        while True:
            idx = self._buffer.find(b"\n")
            if idx < 0:
                break
            line = bytes(self._buffer[:idx])
            del self._buffer[: idx + 1]
            self._observe_sse_line(line)
        if len(self._buffer) > self._limit:
            # 单行超长（多半是模型大段输出）：丢弃缓冲，后续行照常解析。
            self._buffer.clear()
        if final and self._buffer:
            self._observe_sse_line(bytes(self._buffer))
            self._buffer.clear()

    def _observe_sse_line(self, line: bytes) -> None:
        text = line.strip()
        if not text.startswith(b"data:"):
            return
        data = text[5:].strip()
        if not data or data == b"[DONE]":
            return
        self._observe_json(data)

    def _observe_json(self, raw: bytes) -> None:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError, UnicodeDecodeError):
            return
        self._acc.observe(payload)


class _RequestAudit:
    """单次代理请求的结构化审计状态（只含调用方/平台/模型/状态/耗时/用量，绝不含 body/key/token）。"""

    def __init__(self, *, method: str = "", path: str = "") -> None:
        self.started = time.monotonic()
        self.caller = "unauthenticated"
        self.provider = ""
        self.model = "*"
        self.status = 500
        self.tokens = 0
        self.provider_override = False
        self.method = method
        self.path = path
        self._deferred = False
        self._logged = False

    def defer(self) -> None:
        """流式响应：本函数返回时流还没跑完，审计改到流收口时再落。"""
        self._deferred = True

    @property
    def deferred(self) -> bool:
        return self._deferred

    def emit(self) -> None:
        """写一行 ``broker_request`` 结构化审计（幂等；异常/断连路径也会调用）。"""
        if self._logged:
            return
        self._logged = True
        duration_ms = round(max(0.0, (time.monotonic() - self.started) * 1000.0), 1)
        logger.info(
            "broker_request",
            extra={
                "caller": self.caller,
                "provider": self.provider or "-",
                "model": self.model or "*",
                "status": int(self.status),
                "duration_ms": duration_ms,
                "tokens": int(self.tokens),
                "method": self.method or "-",
                "path": self.path or "-",
                "provider_override": bool(self.provider_override),
            },
        )


#: 流式响应结束后要跑的收口回调（尽量零参）。
ReleaseHook = Callable[[], Awaitable[None]]


class _LeaseAbandoned(Exception):
    """租约在「不知道 Key 有没有问题」的情况下归还（客户端提前断开 / 请求被取消）。

    为什么不直接传 ``error=None``：``KeyPool.is_key_fault(None)`` 为 ``True``，会记一次失败
    strike，两次就把健康 Key 打进冷却——客户端断线不该由 Key 背锅。
    """


async def _release_lease(pool: KeyPool, lease: SlotLease, **kwargs: Any) -> None:
    """归还租约：池子有协程版就 ``await``，否则把同步 Redis 调用挪到线程池。

    本服务是**单事件循环**：同步 redis-py 的 ``ZREM`` 哪怕只要 1ms，也会把当时所有在飞
    请求（包括每个 SSE 的续期心跳）一起卡住；流结束时几十个请求同时 ``ZREM`` 就是明确的
    事件循环卡顿。``asyncio.to_thread`` 不是免费，但比堵循环便宜得多。
    """
    async_release = getattr(pool, "arelease_slot", None)
    if inspect.iscoroutinefunction(async_release):
        await async_release(lease, **kwargs)
        return
    await asyncio.to_thread(pool.release_slot, lease, **kwargs)


async def _renew_lease(pool: KeyPool, lease: SlotLease, *, lease_ttl: float) -> bool:
    """续期租约：同上，协程版优先，否则 ``to_thread`` 跑同步版本。"""
    async_renew = getattr(pool, "arenew_slot", None)
    if inspect.iscoroutinefunction(async_renew):
        return bool(await async_renew(lease, lease_ttl=lease_ttl))
    return bool(await asyncio.to_thread(pool.renew_slot, lease, lease_ttl=lease_ttl))


async def _heartbeat_loop(pool: KeyPool, lease: SlotLease, lease_ttl: float) -> None:
    """在长流式请求期间定期续期 Redis 租约，避免 300s 响应跑到一半租约过期。"""
    interval = max(5.0, lease_ttl * _HEARTBEAT_RATIO)
    while True:
        await asyncio.sleep(interval)
        await _renew_lease(pool, lease, lease_ttl=lease_ttl)


class _InflightLimiter:
    """进程内入口并发护栏：**保护单事件循环**，不是限流上游。

    本服务是单个 Starlette 事件循环：一个请求即使只是在等 Redis 槽位，也要占一条连接、
    一个协程栈；放进来 300 个一起等，等待本身就变成负载（轮询放大 + 心跳 task 堆积），
    最后连 ``/healthz`` 都排不上。所以入口处卡一道硬上限：

    - 拿不到配额最多等 ``FACHUAN_KEY_BROKER_OVERLOAD_WAIT_SECONDS``（默认 0.25s，
      只给毫秒级毛刺一点缓冲）；
    - 仍拿不到就立刻返回 429 ``broker_overloaded`` + ``retry-after: 1``，让客户端快速失败
      重试——对上下游来说，快速失败都比排到超时更友好。

    上游 Key 配额仍由 Redis 租约精确执行（:class:`apps.core.llm.key_pool.KeyPool`），
    这里只管本进程自己的死活。配额是**每进程**的：``workers=N`` 时总上限约 ``N × limit``。
    """

    def __init__(self, limit: int, wait_seconds: float) -> None:
        self.limit = limit
        self._wait_seconds = wait_seconds
        self._semaphore = asyncio.Semaphore(limit)

    async def acquire(self) -> bool:
        """拿配额（最多等 ``wait_seconds``）；超时返回 ``False``，调用方立刻回 429。"""
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=self._wait_seconds)
        except TimeoutError:
            return False
        return True

    def release(self) -> None:
        self._semaphore.release()


class _RequestBudget:
    """单请求的「入口配额 + 当前 Key 租约 + 续期心跳 + 已交付的流式上游」收口器（全部幂等）。

    只有两条出口，但都靠 ``finish`` 收口，所以**绝不双释放、绝不泄漏**：

    - 请求在 :meth:`KeyBrokerApp.handle_proxy` 内就地结束（错误响应、满载 429、未预期异常、
      客户端在等 Key 时取消）：外层 ``finally`` 调 :meth:`finish`；
    - 流式响应已交付：:meth:`handoff` 把收口交给响应的 ``__call__`` ``finally``，
      覆盖「客户端在响应开始前断开、生成器一次都没被迭代」那种租约挂到 TTL 的场景。
    """

    def __init__(self, inflight: _InflightLimiter, pool: KeyPool, model: str) -> None:
        self.model = model
        self._inflight = inflight
        self._pool = pool
        self._lease: SlotLease | None = None
        self._heartbeat: asyncio.Task[None] | None = None
        self._upstream: httpx.Response | None = None
        self._handed_off = False
        self._finished = False
        self._tokens = 0

    @property
    def handed_off(self) -> bool:
        """租约与配额的生命周期是否已转交给流式响应。"""
        return self._handed_off

    @property
    def tokens(self) -> int:
        """本请求从上游响应解析到的 token 总量（未拿到按 0）。"""
        return self._tokens

    def add_tokens(self, tokens: int) -> None:
        """累计本请求 tokens（供归还租约时回传 KeyPool 的 60s 滑窗）。"""
        self._tokens += _nonneg_int(tokens)

    async def acquire_inflight(self) -> bool:
        return await self._inflight.acquire()

    def hold(self, lease: SlotLease, *, heartbeat: asyncio.Task[None] | None = None) -> None:
        """登记本次尝试占到的租约与它的续期心跳（调用前应先 ``release_lease`` 上一次的）。"""
        self._lease = lease
        self._heartbeat = heartbeat

    def hold_stream(self, upstream: httpx.Response) -> None:
        """登记交付给客户端的流式上游响应：收口时必须 ``aclose``（提前断开也不例外）。"""
        self._upstream = upstream

    async def release_lease(
        self,
        *,
        success: bool,
        error: BaseException | None = None,
        cooldown_seconds: float | None = None,
        tokens: int | None = None,
    ) -> None:
        """停掉心跳并归还当前租约（幂等：没持着租约就什么都不做）。"""
        lease, self._lease = self._lease, None
        heartbeat, self._heartbeat = self._heartbeat, None
        await _cancel_task(heartbeat)
        if lease is None:
            return
        charged = self._tokens if tokens is None else _nonneg_int(tokens)
        await _release_lease(
            self._pool,
            lease,
            success=success,
            model=self.model,
            error=error,
            cooldown_seconds=cooldown_seconds,
            tokens=charged,
        )

    async def finish(self, *, success: bool = False, error: BaseException | None = None) -> None:
        """关闭流式上游 + 归还租约 + 归还入口配额（幂等；兜底路径按「非 Key 侧故障」记账）。"""
        if self._finished:
            return
        self._finished = True
        if not success and error is None:
            error = _LeaseAbandoned()
        upstream, self._upstream = self._upstream, None
        try:
            if upstream is not None:
                with contextlib.suppress(httpx.HTTPError, OSError, RuntimeError):
                    await upstream.aclose()
            # shield：入口配额在 finally 里兜底，即便归还租约的 await 被取消，租约归还也不会被断掉。
            await asyncio.shield(self.release_lease(success=success, error=error))
        finally:
            self._inflight.release()

    def handoff(self) -> ReleaseHook:
        """把收口权交给流式响应，返回零参回调（由响应的 ``__call__`` ``finally`` 调用）。"""
        self._handed_off = True
        return self.finish


def _streaming_response(
    content: Any,
    *,
    status_code: int,
    headers: dict[str, str],
    on_finish: ReleaseHook,
) -> Any:
    """构造流式响应，并把「响应生命周期结束」的收口挂在 ``__call__`` 的 ``finally`` 上。

    为什么不用 ``StreamingResponse`` 自带的 ``background`` 或生成器 ``finally``：

    - 客户端在**响应开始前**断开时，Starlette 会取消 ``stream_response`` 任务，生成器
      可能一次都没被迭代；未启动的异步生成器即使 ``aclose()`` 也不执行 ``finally``（PEP 525），
      于是租约与入口配额一起漏到 TTL 到期；
    - ``background`` 只在正常收尾时执行，异常/中断路径会直接跳过。

    ``__call__`` 的 ``finally`` 是唯一「无论如何都会跑一次」的锚点；``on_finish`` 幂等，
    所以生成器正常结束时已经释放过的资源不会被重复释放。

    子类在函数内定义，是为了跟本文件其余部分一样**惰性导入** starlette（本模块也会被
    Django 侧（gateway_cache / pi / dsh）import，没必要每次启动都把 starlette 拉起来）。
    """
    from starlette.responses import StreamingResponse

    class _LeaseGuardedStreamingResponse(StreamingResponse):
        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            try:
                await super().__call__(scope, receive, send)
            finally:
                await on_finish()

    return _LeaseGuardedStreamingResponse(content, status_code=status_code, headers=headers)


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
        auth_tokens: Iterable[str] | Mapping[str, str] | None = None,
        auth_identities: Mapping[str, str] | None = None,
        allow_unauth: bool | None = None,
    ) -> None:
        self._provider_loader: ProviderLoader = provider_loader or _default_load_providers
        self._external_client = http_client
        self._client: httpx.AsyncClient | None = http_client
        if auth_identities is not None:
            self._auth_identities: dict[str, str] = dict(_normalize_auth_identities(auth_identities))
        elif auth_tokens is not None:
            self._auth_identities = dict(_normalize_auth_identities(auth_tokens))
        elif auth_token is not None:
            self._auth_identities = {"default": auth_token} if auth_token else {}
        else:
            self._auth_identities = broker_auth_identities()
        # 兼容视图：仍保留令牌元组（既有调用方/测试按“已配令牌数”判断是否启用鉴权）。
        self._auth_tokens: tuple[str, ...] = tuple(self._auth_identities.values())
        # 构造期不留「空令牌即放行」的静默默认：未显式注入 allow_unauth 时读环境变量，
        # 默认 False（缺令牌时所有需要鉴权的入口一律 401，C-08）。
        self._allow_unauth = allow_unauth if allow_unauth is not None else broker_allow_unauth()
        self._inflight = _InflightLimiter(broker_max_inflight(), broker_overload_wait_seconds())
        self._client_rpm = _env_int(BROKER_CLIENT_RPM_ENV, 0, 0, 1_000_000)
        self._client_window = -1
        self._client_counts: dict[str, int] = {}
        #: 当前窗口内每 caller 的 tokens 累计（Redis 不可用时的进程内兜底/状态快照）。
        self._caller_tokens: dict[str, int] = {}
        #: 见过的调用方名（只记名字，绝不记原始令牌），供 /broker/status 输出。
        self._seen_callers: set[str] = set(self._auth_identities)

    def _caller_retry_after_redis(self, caller: str, window: int, elapsed: int) -> int | None:
        """Redis 共享窗口计数：返回 retry-after；Redis 不可用/异常返回 ``None`` 回退进程内。"""
        redis_client = _caller_redis_client()
        if redis_client is None:
            return None
        key = f"{_CALLER_RPM_KEY_PREFIX}{caller}:{window}"
        try:
            count = int(redis_client.incr(key))
        except _CALLER_COUNT_ERRORS:
            logger.warning("Key Broker per-caller Redis 计数失败，回退进程内", exc_info=True)
            return None
        if count == 1:
            with contextlib.suppress(*_CALLER_COUNT_ERRORS):
                redis_client.expire(key, _CALLER_COUNTER_TTL_SECONDS)
        if count > self._client_rpm:
            return 60 - elapsed
        return 0

    def _record_caller_tokens(self, caller: str, tokens: int) -> None:
        """累加 per-caller 60s tokens（Redis 优先跨 worker 共享，失败只记进程内，绝不抛）。"""
        amount = _nonneg_int(tokens)
        if not caller or amount <= 0:
            return
        window = int(time.monotonic()) // 60
        if window != self._client_window:
            self._client_counts.clear()
            self._caller_tokens.clear()
            self._client_window = window
        self._seen_callers.add(caller)
        self._caller_tokens[caller] = self._caller_tokens.get(caller, 0) + amount
        redis_client = _caller_redis_client()
        if redis_client is None:
            return
        key = f"{_CALLER_TOKENS_KEY_PREFIX}{caller}:{window}"
        try:
            redis_client.incrby(key, amount)
            redis_client.expire(key, _CALLER_COUNTER_TTL_SECONDS)
        except _CALLER_COUNT_ERRORS:
            logger.warning("Key Broker per-caller Redis tokens 统计失败，仅记进程内")

    def _client_retry_after(self, headers: Any, *, caller: str | None = None) -> int:
        """鉴权成功后按调用方计数（Redis 优先跨 worker 共享，无 Redis/异常回退进程内）。

        ``FACHUAN_KEY_BROKER_CLIENT_RPM`` 为 0/未设时完全不计数不拦。窗口按
        ``int(time.monotonic()) // 60`` 对齐，多 worker 共享同一 Redis 键
        ``broker:caller:rpm:{caller}:{window}``；Redis 抛错时降级到本进程
        ``_client_counts``，保持原有单进程限流不失效。
        """
        # 显式匿名模式共享一个桶。正常模式下键的数量受已配置凭据/调用方数限制；
        # 计数键用调用方名而不是原始令牌，避免把令牌明文留在进程字典里。
        if caller is not None:
            client = caller
        else:
            client = _extract_client_token(headers) if self._auth_tokens else ""
        self._seen_callers.add(client)
        if not self._client_rpm:
            return 0
        window, elapsed = divmod(int(time.monotonic()), 60)
        redis_retry = self._caller_retry_after_redis(client, window, elapsed)
        if redis_retry is not None:
            return redis_retry
        if window != self._client_window:
            self._client_counts.clear()
            self._caller_tokens.clear()
            self._client_window = window
        count = self._client_counts.get(client, 0)
        if count >= self._client_rpm:
            return 60 - elapsed
        self._client_counts[client] = count + 1
        return 0

    def _caller_counts_snapshot(self, names: list[str], window: int) -> dict[str, dict[str, int]]:
        """每 caller 当前窗口的 rpm/tokens 快照（Redis 优先，读不到用进程内状态）。"""
        fresh = self._client_window == window
        redis_client = _caller_redis_client()
        rows: dict[str, dict[str, int]] = {}
        for name in names:
            rpm = self._client_counts.get(name, 0) if fresh else 0
            tokens = self._caller_tokens.get(name, 0) if fresh else 0
            if redis_client is not None:
                try:
                    raw_rpm = redis_client.get(f"{_CALLER_RPM_KEY_PREFIX}{name}:{window}")
                    raw_tokens = redis_client.get(f"{_CALLER_TOKENS_KEY_PREFIX}{name}:{window}")
                    if raw_rpm is not None:
                        rpm = int(raw_rpm)
                    if raw_tokens is not None:
                        tokens = int(raw_tokens)
                except _CALLER_COUNT_ERRORS:
                    logger.debug("读取 caller 计数快照失败")
            rows[name] = {"window": window, "rpm": rpm, "tokens": tokens}
        return rows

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

        if _check_auth(request.headers, self._auth_identities, allow_unauth=self._allow_unauth) is None:
            return _json_error(401, "invalid broker token", code="authentication_error")

        providers = await self._provider_loader()
        rows: list[dict[str, Any]] = []
        for provider in providers:
            if not provider.enabled:
                continue
            pool = self._pool_for(provider)
            # active_counts / snapshot / rate_snapshot 内部是同步 redis-py 读（ZCARD/ZRANGE）：
            # 必须挪出事件循环，否则运维一刷 /broker/status 就卡住所有在飞 SSE。
            active, snap, rate = await asyncio.to_thread(_read_pool_status, pool)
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
                    "rate_snapshot": rate,
                    "requests_60s_total": sum(int(item.get("requests_60s") or 0) for item in rate),
                    "tokens_60s_total": sum(int(item.get("tokens_60s") or 0) for item in rate),
                }
            )
        caller_names = sorted(self._seen_callers)
        window = int(time.monotonic()) // 60
        callers = await asyncio.to_thread(self._caller_counts_snapshot, caller_names, window)
        return JSONResponse(
            {
                "ok": True,
                "redis_available": redis_leases_available(),
                "providers": rows,
                "callers": callers,
            }
        )

    async def handle_proxy(self, request: Any) -> Any:
        """代理入口：鉴权/白名单/体积 → 选平台 → （带入口配额地）占 Key 槽位转发。

        逐请求结构化审计 ``broker_request`` 只记 caller/provider/model/status/duration_ms/
        tokens/method/path/provider_override，绝不记请求体、Key 或 token 明文；错误路径
        （401/403/413/429/5xx）同样落审计。
        """
        url = getattr(request, "url", None)
        # 初始 path 留空：白名单校验通过前绝不把原始请求路径写进审计（防把凭据/隐私带进日志）。
        audit = _RequestAudit(
            method=str(getattr(request, "method", "") or ""),
            path="",
        )
        try:
            caller = _check_auth(request.headers, self._auth_identities, allow_unauth=self._allow_unauth)
            if caller is None:
                audit.status = 401
                return _json_error(401, "invalid broker token", code="authentication_error")
            audit.caller = caller

            proxy_path = _normalize_proxy_path(request.url.path)
            if proxy_path is None:
                audit.status = 403
                audit.path = "-"
                return _json_error(403, f"path not allowed: {request.url.path}", code="forbidden_path")
            audit.path = proxy_path

            # Redis INCR 是同步 RTT：挪出事件循环，避免单个计数请求卡住所有在飞 SSE。
            retry_after = await asyncio.to_thread(self._client_retry_after, request.headers, caller=caller)
            if retry_after:
                audit.status = 429
                return _json_error(
                    429, "client request limit reached", code="client_rate_limited", retry_after=retry_after
                )

            content_length = request.headers.get("content-length")
            if content_length and content_length.isdigit() and int(content_length) > _MAX_BODY_BYTES:
                audit.status = 413
                return _json_error(413, "request body too large", code="payload_too_large", close_connection=True)

            # 增量读请求体并累计字节：超限立刻 413 并停止消费，绝不把整个大包读进内存后
            # 才比较（chunked / 无 Content-Length / 伪小 CL 都能绕过上面的 headers 预检）。
            chunks: list[bytes] = []
            total = 0
            async with contextlib.aclosing(request.stream()) as body_stream:
                async for chunk in body_stream:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > _MAX_BODY_BYTES:
                        audit.status = 413
                        return _json_error(
                            413, "request body too large", code="payload_too_large", close_connection=True
                        )
                    chunks.append(chunk)
            # 循环内已保证 total <= _MAX_BODY_BYTES，这里汇总即可（不再有「先读完整包才校验」的路径）。
            body = b"".join(chunks)

            model = _extract_model(body, request.query_params.get("model", ""))
            audit.model = model or "*"
            preferred_provider = str(request.headers.get("x-fachuan-provider") or "").strip()
            audit.provider_override = bool(preferred_provider)
            if preferred_provider and not broker_provider_override_allowed():
                audit.status = 403
                return _json_error(403, "x-fachuan-provider override is disabled", code="provider_override_forbidden")
            providers = await self._provider_loader()
            provider = _pick_provider(providers, model, preferred_name=preferred_provider)
            if provider is None:
                has_enabled = any(p.enabled and p.base_url for p in providers)
                if model and has_enabled:
                    audit.status = 503
                    return _json_error(
                        503,
                        f"model {model!r} is not declared by any enabled LLMProvider",
                        code="model_not_declared",
                    )
                audit.status = 503
                return _json_error(503, "no enabled LLMProvider configured", code="provider_unavailable")
            audit.provider = provider.name

            upstream_url = _build_upstream_url(provider.base_url, proxy_path, request.url.query)
            if upstream_url is None:
                audit.status = 503
                return _json_error(503, "invalid upstream provider base_url", code="provider_misconfigured")
            if not model_origin_allowed(upstream_url):
                audit.status = 403
                return _json_error(403, "model destination not permitted", code="model_origin_denied")

            # 无 Key 平台（如本地免鉴权 vLLM）：直接透传，不占 Key 槽位，也不吃入口配额
            if not provider.api_keys:
                resp = await self._forward_keyless(
                    request, upstream_url, proxy_path, body, timeout=float(provider.timeout or 300.0), audit=audit
                )
                audit.status = int(getattr(resp, "status_code", 502))
                return resp

            pool = self._pool_for(provider)
            if model and not pool.has_key_for(model):
                audit.status = 403
                return _json_error(
                    403,
                    f"provider {provider.name!r} has no key authorized for model {model!r}",
                    code="model_not_authorized",
                )

            budget = _RequestBudget(self._inflight, pool, model)
            if not await budget.acquire_inflight():
                logger.warning(
                    "Key Broker 入口并发已满（上限 %d，等了 %.2fs）：provider=%s model=%s → 立刻 429",
                    self._inflight.limit,
                    broker_overload_wait_seconds(),
                    provider.name,
                    model or "*",
                )
                audit.status = 429
                return _json_error(
                    429,
                    "broker overloaded: too many in-flight requests, please retry",
                    code="broker_overloaded",
                    retry_after=1,
                )
            try:
                resp = await self._forward_with_lease(
                    request,
                    provider=provider,
                    pool=pool,
                    budget=budget,
                    proxy_path=proxy_path,
                    upstream_url=upstream_url,
                    body=body,
                    audit=audit,
                )
                audit.status = int(getattr(resp, "status_code", 500))
                return resp
            finally:
                # 流式响应已交付时收口交给响应的 __call__ finally；其余任何退出路径（错误响应、
                # 未预期异常、客户端在等 Key 时取消）都在这里兜底。finish 幂等，不会双释放。
                if not budget.handed_off:
                    await budget.finish()
        finally:
            # 流式响应的审计在流收口时落；其余路径（含未预期异常）在此落。
            if not audit.deferred:
                audit.emit()

    async def _forward_with_lease(
        self,
        request: Any,
        *,
        provider: OpenAIProviderConfig,
        pool: KeyPool,
        budget: _RequestBudget,
        proxy_path: str,
        upstream_url: str,
        body: bytes,
        audit: _RequestAudit | None = None,
    ) -> Any:
        """占 Key 槽位 → 透明换 Key 重试 → 流式透传（租约/心跳/配额统一由 ``budget`` 收口）。"""
        from starlette.responses import Response

        model = budget.model
        response_timeout = float(provider.timeout or 300.0)
        lease_ttl = max(key_lease_ttl_seconds(), min(response_timeout + 30.0, 600.0))
        attempts = pool.attempt_budget(model)
        # 整个请求（含换 Key 重试）共用一份等待预算：不再给每把 Key 各开一次 key_wait_seconds，
        # 否则 4 把 Key × 15s = 60s 的最长等待就是满载时的自我放大轮询。
        wait_budget = broker_request_wait_seconds()
        deadline = time.monotonic() + wait_budget
        last_error_resp: tuple[int, dict[str, str], bytes] | None = None
        last_transport_err: BaseException | None = None
        client = self._get_client()

        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if attempt > 0 and remaining <= 0:
                logger.warning(
                    "Key Broker 等待预算已耗尽（%.1fs）：provider=%s model=%s 第 %d/%d 次尝试放弃",
                    wait_budget,
                    provider.name,
                    model or "*",
                    attempt + 1,
                    attempts,
                )
                break
            # 第一次尝试即使预算为 0 也照试（timeout=0 只会试一次不等待）
            lease = await pool.aacquire_slot(model, lease_ttl=lease_ttl, timeout=max(0.0, remaining))
            if lease is None:
                break

            heartbeat: asyncio.Task[None] | None = None
            if lease.distributed:
                heartbeat = asyncio.create_task(_heartbeat_loop(pool, lease, lease_ttl))
            budget.hold(lease, heartbeat=heartbeat)

            headers = _build_upstream_headers(request.headers, api_key=lease.key, proxy_path=proxy_path)
            upstream_req = client.build_request(request.method, upstream_url, headers=headers, content=body)
            try:
                # 只约束到「收到响应头」为止：上游接受连接后不回响应头会永久挂起租约与入口配额；
                # 响应体仍是流式透传，不受这个超时影响（SSE 长流靠心跳续约）。
                upstream_resp = await asyncio.wait_for(client.send(upstream_req, stream=True), timeout=response_timeout)
            except (httpx.HTTPError, OSError) as exc:
                await budget.release_lease(success=False, error=exc)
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
                await budget.release_lease(
                    success=False,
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

            budget.hold_stream(upstream_resp)
            usage_parser = _ResponseUsageParser(content_type=upstream_resp.headers.get("content-type", ""))
            tokens_collected = False

            async def _collect_usage() -> None:
                nonlocal tokens_collected
                if tokens_collected:
                    return
                tokens_collected = True
                delta = usage_parser.finish()
                budget.add_tokens(delta)
                token_caller = audit.caller if audit is not None else ""
                if delta > 0 and token_caller:
                    # per-caller tokens 统计走 Redis INCRBY：同步 RTT 挪进线程池，不堵事件循环。
                    await asyncio.to_thread(self._record_caller_tokens, token_caller, delta)

            if audit is not None:
                audit.status = int(upstream_resp.status_code)

            async def _stream_body(_resp: httpx.Response = upstream_resp) -> Any:
                ok = False
                stream_exc: BaseException | None = None
                try:
                    async for chunk in _resp.aiter_bytes():
                        usage_parser.feed(chunk)
                        yield chunk
                    ok = True
                except (GeneratorExit, asyncio.CancelledError):
                    ok = True
                    raise
                except (httpx.HTTPError, OSError) as exc:
                    stream_exc = exc
                    raise
                finally:
                    # 先解析 usage 再归还租约：tokens 必须随 release_lease 回传 KeyPool 的
                    # 60 秒滑窗，否则经 Broker 的 tpm 恒为 0。
                    await _collect_usage()
                    try:
                        await budget.finish(success=ok, error=None if ok else stream_exc)
                    finally:
                        if audit is not None:
                            audit.tokens = budget.tokens
                            audit.emit()

            finish_hook = budget.handoff()

            async def _on_stream_finish() -> None:
                # 生成器已正常跑完时本钩子只兜底幂等；客户端在响应开始前断开（生成器一次
                # 都没迭代）时，这里负责归还租约并落审计（usage 为 0）。
                await _collect_usage()
                try:
                    await finish_hook()
                finally:
                    if audit is not None:
                        audit.tokens = budget.tokens
                        audit.emit()

            response = _streaming_response(
                _stream_body(),
                status_code=upstream_resp.status_code,
                headers=resp_headers,
                on_finish=_on_stream_finish,
            )
            if audit is not None:
                # 到这里流式响应确定已交付，审计改由流收口时落（见 _on_stream_finish）。
                audit.defer()
            return response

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

    async def _forward_keyless(
        self,
        request: Any,
        upstream_url: str,
        proxy_path: str,
        body: bytes,
        *,
        timeout: float,
        audit: _RequestAudit | None = None,
    ) -> Any:
        client = self._get_client()
        headers = _build_upstream_headers(request.headers, api_key="", proxy_path=proxy_path)
        upstream_req = client.build_request(request.method, upstream_url, headers=headers, content=body)
        try:
            upstream_resp = await asyncio.wait_for(client.send(upstream_req, stream=True), timeout=timeout)
        except (httpx.HTTPError, OSError) as exc:
            return _json_error(502, f"upstream transport error: {type(exc).__name__}", code="bad_gateway")

        resp_headers = _passthrough_headers(upstream_resp.headers)
        if audit is not None:
            audit.status = int(upstream_resp.status_code)

        async def _close_upstream() -> None:
            with contextlib.suppress(httpx.HTTPError, OSError, RuntimeError):
                await upstream_resp.aclose()

        async def _stream_keyless() -> Any:
            try:
                async for chunk in upstream_resp.aiter_bytes():
                    yield chunk
            finally:
                await _close_upstream()

        async def _on_finish() -> None:
            try:
                await _close_upstream()
            finally:
                if audit is not None:
                    audit.emit()

        response = _streaming_response(
            _stream_keyless(),
            status_code=upstream_resp.status_code,
            headers=resp_headers,
            on_finish=_on_finish,
        )
        if audit is not None:
            audit.defer()
        return response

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
    auth_tokens: Iterable[str] | Mapping[str, str] | None = None,
    auth_identities: Mapping[str, str] | None = None,
    allow_unauth: bool | None = None,
) -> Any:
    """创建中央 Key Broker ASGI 应用（供 uvicorn 与单测复用）。"""
    return KeyBrokerApp(
        provider_loader=provider_loader,
        http_client=http_client,
        auth_token=auth_token,
        auth_tokens=auth_tokens,
        auth_identities=auth_identities,
        allow_unauth=allow_unauth,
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


def _requested_broker_host() -> str:
    """启动时请求的监听地址（环境变量优先，其次 uvicorn 的 ``--host`` 参数，默认回环）。"""
    host = (os.environ.get(BROKER_HOST_ENV) or "").strip()
    if host:
        return host
    args = sys.argv
    for idx, arg in enumerate(args):
        if arg == "--host" and idx + 1 < len(args):
            return args[idx + 1].strip()
        if arg.startswith("--host="):
            return arg.split("=", 1)[1].strip()
    return DEFAULT_BROKER_HOST


def _ensure_safe_binding(host: str) -> None:
    """启动前强制鉴权检查（C-08：回环也必须有 token）。

    - 配了任一种令牌（:func:`broker_auth_tokens` 非空：单令牌或多令牌列表）→ 放行
      （任何监听地址）。
    - 非回环地址且无 token → **一律拒绝**（即使设了 ``ALLOW_UNAUTH=1`` 也不放行）。
    - 回环地址且无 token：只有显式 ``FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1`` 才放行，
      并且启动日志打 WARNING（同机任意进程都能访问回环端口，不能静默无鉴权）。
    """
    if broker_auth_tokens():
        return
    if not _is_loopback_host(host):
        raise RuntimeError(f"禁止在非回环地址 ({host}) 上无鉴权启动中央 Key Broker；请先设置 {BROKER_TOKEN_ENV}")
    if not broker_allow_unauth():
        raise RuntimeError(
            f"中央 Key Broker 必须设置 {BROKER_TOKEN_ENV}（回环监听同样要求，C-08）；"
            f"仅本机临时调试可显式设置 {BROKER_ALLOW_UNAUTH_ENV}=1（无鉴权，启动日志会告警）"
        )
    logger.warning(
        "中央 Key Broker 无鉴权启动：未设置 %s，因显式 %s=1 在回环地址 (%s) 放行；"
        "同机任意进程都可直接使用上游 LLM Key，仅限本机临时调试，请尽快配置令牌",
        BROKER_TOKEN_ENV,
        BROKER_ALLOW_UNAUTH_ENV,
        host,
    )


def build_app() -> Any:
    """uvicorn 多 worker 用的模块级无参工厂（import string: ``apps.core.llm.broker:build_app``）。

    ``workers > 1`` 时 uvicorn 只能吃 import string（app 对象不能跨进程传递），而 worker
    子进程是重新 import 本模块的，所以 Django 必须在这里自助初始化（:func:`_bootstrap_django`），
    不能依赖 ``main()`` 已经初始化过。这里也补上非回环监听的无 token 守卫，避免绕过
    ``main()`` 直接以 import string 启动时把 Broker 无鉴权暴露到内网。
    """
    _ensure_safe_binding(_requested_broker_host())
    _bootstrap_django()
    return create_broker_app()


def main() -> None:
    """CLI 入口：``python -m apps.core.llm.broker``。"""
    _bootstrap_django()

    host = (os.environ.get(BROKER_HOST_ENV) or DEFAULT_BROKER_HOST).strip()
    port = int(os.environ.get(BROKER_PORT_ENV) or DEFAULT_BROKER_PORT)
    auth_tokens = broker_auth_tokens()
    workers = _resolve_workers()
    _ensure_safe_binding(host)

    import uvicorn

    logger.info(
        "中央 LLM Key Broker 启动: http://%s:%d (redis=%s, auth=%s, workers=%d)",
        host,
        port,
        redis_leases_available(),
        "enabled" if auth_tokens else "disabled(ALLOW_UNAUTH opt-in)",
        workers,
    )
    server_options: dict[str, Any] = {
        "host": host,
        "port": port,
        "log_level": os.environ.get("FACHUAN_KEY_BROKER_LOG_LEVEL", "info").lower(),
        "access_log": False,
        "timeout_keep_alive": 30,
    }
    if workers > 1:
        # 多 worker 必须传 import string，否则 uvicorn 直接报错（app 对象无法 fork 共享）
        uvicorn.run("apps.core.llm.broker:build_app", workers=workers, **server_options)
        return
    uvicorn.run(create_broker_app(), **server_options)


if __name__ == "__main__":  # pragma: no cover
    main()


__all__ = [
    "ALLOWED_PROXY_PATHS",
    "BROKER_ALLOW_PROVIDER_OVERRIDE_ENV",
    "BROKER_ALLOW_UNAUTH_ENV",
    "BROKER_HOST_ENV",
    "BROKER_MAX_INFLIGHT_ENV",
    "BROKER_OVERLOAD_WAIT_ENV",
    "BROKER_PORT_ENV",
    "BROKER_REQUEST_WAIT_ENV",
    "BROKER_TOKEN_ENV",
    "BROKER_TOKENS_ENV",
    "BROKER_URL_ENV",
    "BROKER_WORKERS_ENV",
    "DEFAULT_BROKER_HOST",
    "DEFAULT_BROKER_MAX_INFLIGHT",
    "DEFAULT_BROKER_OVERLOAD_WAIT_SECONDS",
    "DEFAULT_BROKER_PORT",
    "DEFAULT_BROKER_REQUEST_WAIT_SECONDS",
    "DEFAULT_BROKER_WORKERS",
    "KeyBrokerApp",
    "broker_allow_unauth",
    "broker_auth_identities",
    "broker_auth_tokens",
    "broker_enabled",
    "broker_max_inflight",
    "broker_overload_wait_seconds",
    "broker_provider_override_allowed",
    "broker_request_wait_seconds",
    "broker_token",
    "broker_url",
    "build_app",
    "create_broker_app",
]
