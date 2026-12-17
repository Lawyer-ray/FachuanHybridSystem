"""MCP 客户端封装（streamable-http / SSE）。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any, TypeVar, cast

import httpx2
from django.core.cache import cache
from mcp import ClientSession, types
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from apps.core.exceptions import AuthenticationError, ExternalServiceError, ValidationException
from apps.enterprise_data.services.clients.api_key_pool import McpApiKeyPool

logger = logging.getLogger(__name__)

_TRANSPORT_STREAMABLE_HTTP = "streamable_http"
_TRANSPORT_SSE = "sse"
_ResultT = TypeVar("_ResultT")
_TRANSPORT_UNHEALTHY_TTL_SECONDS = 10 * 60

# jufa案例这类上游把「key 无效」包成 **HTTP 200 + JSON-RPC error**（不是 HTTP 401）：  # privacy-allow 公开数据供应商（非当事人/客户）
# ``code=-32001``、``data.error_code="AUTH_TOKEN_INVALID"``。SDK 于是抛 ``MCPError``，
# 而换 key / 熔断（``McpApiKeyPool`` + ``_should_switch_api_key``）只认 ``AuthenticationError``，
# 结果就是死 key 既不换也不熔断，日志里只剩一行上游原话。这两个常量是**唯一**判据，
# 不按 message 关键词猜：上游把「未授权使用某子服务」也写成类似措辞，误判会白白熔断好 key。
_REMOTE_AUTH_REJECTION_CODE = -32001
_REMOTE_AUTH_REJECTION_NAMES = frozenset({"AUTH_TOKEN_INVALID"})

# 企业数据 MCP 服务（天眼查 / 企查查）全在国内、必须直连，**不得继承进程级代理环境变量**。
#
# 2026-12-04 真实事故（前端 5090 企业搜索两个 provider 齐挂、只剩一条「502 网络连接失败」）：
# ``backend/.env`` 把 ``HTTPS_PROXY`` 指向本地代理软件（那是给 GitHub/Google OAuth 用的），
# 代理没开时端口无监听；httpx 默认 ``trust_env=True`` 会把它读进来，于是每一次 MCP 调用都变成
# ``ConnectError: All connection attempts failed``，而后端日志里完全看不出是代理导致的。
#
# 为什么不能只靠 ``NO_PROXY``：``apiSystem/settings.py`` 里的 ``load_dotenv`` 是 ``override=False``，
# shell 里已经导出的 ``NO_PROXY``（本机是公司网段列表）会**盖掉** ``.env`` 那一行，
# 所以往 ``backend/.env`` 的 ``NO_PROXY`` 里加域名在本机根本不生效。``trust_env=False`` 才是确定性的。
# 与仓库其余出网客户端一致（如 `apps/automation/.../court_document/_http.py` 的 `court_client()`）。
_MCP_TRUST_ENV = False


def _mcp_http_client_factory(
    headers: dict[str, str] | None = None,
    timeout: httpx2.Timeout | None = None,
    auth: httpx2.Auth | None = None,
) -> httpx2.AsyncClient:
    """按 MCP SDK 的 ``McpHttpClientFactory`` 签名建客户端，但强制忽略代理环境变量。

    ``mcp.shared._httpx_utils.create_mcp_http_client`` 不传 ``trust_env``，默认 True；
    SSE 传输只认这个工厂（没有 ``http_client`` 形参），所以要单独做一份。
    """
    if timeout is None:
        timeout = httpx2.Timeout(30.0, read=300.0)
    return httpx2.AsyncClient(headers=headers, timeout=timeout, auth=auth, trust_env=_MCP_TRUST_ENV)


# Persistent event loop for running async coroutines from sync code.
# Avoids creating a new event loop per MCP tool call (TCP/HTTP setup cost).
#
# 刻意不复用统一桥 apps.core.infrastructure.sync_async_bridge.run_coro_sync：
# 那是「偶发调用」的一次性 loop 桥；此处是常驻 daemon loop，有独立的生命周期
# 管理语义（进程级单例 + shutdown_persistent_loop 显式关停 + 按调用超时 future），
# 目的是跨调用复用 MCP 会话的 TCP/HTTP 连接，换成一次性 loop 反而每次重建连接。
_persistent_loop: asyncio.AbstractEventLoop | None = None
_persistent_loop_thread: threading.Thread | None = None
_persistent_loop_lock = threading.Lock()


def _get_or_create_loop() -> asyncio.AbstractEventLoop:
    """Return the module-level persistent event loop, creating it on first call."""
    global _persistent_loop, _persistent_loop_thread
    if _persistent_loop is not None and not _persistent_loop.is_closed():
        return _persistent_loop
    with _persistent_loop_lock:
        # Double-check after acquiring the lock.
        if _persistent_loop is not None and not _persistent_loop.is_closed():
            return _persistent_loop
        _persistent_loop = asyncio.new_event_loop()
        _persistent_loop_thread = threading.Thread(target=_persistent_loop.run_forever, daemon=True)
        _persistent_loop_thread.start()
        return _persistent_loop


def shutdown_persistent_loop() -> None:
    """Shut down the module-level persistent event loop (call on process exit)."""
    global _persistent_loop, _persistent_loop_thread
    with _persistent_loop_lock:
        if _persistent_loop is not None and not _persistent_loop.is_closed():
            _persistent_loop.call_soon_threadsafe(_persistent_loop.stop)
            if _persistent_loop_thread is not None:
                _persistent_loop_thread.join(timeout=5)
            _persistent_loop.close()
        _persistent_loop = None
        _persistent_loop_thread = None


class McpToolClient:
    """对外提供同步调用接口，内部使用 MCP Python SDK 异步客户端。"""

    def __init__(
        self,
        *,
        provider_name: str,
        transport: str,
        base_url: str,
        sse_url: str,
        api_key: str,
        api_keys: tuple[str, ...] | list[str] | None = None,
        timeout_seconds: int = 30,
        rate_limit_requests: int = 60,
        rate_limit_window_seconds: int = 60,
        retry_max_attempts: int = 2,
        retry_backoff_seconds: float = 0.25,
    ) -> None:
        self._provider_name = provider_name
        self._transport = (transport or _TRANSPORT_STREAMABLE_HTTP).strip().lower()
        self._base_url = (base_url or "").strip()
        self._sse_url = (sse_url or "").strip()
        normalized_api_keys = [str(item or "").strip() for item in (api_keys or ()) if str(item or "").strip()]
        if not normalized_api_keys and api_key:
            normalized_api_keys = [str(api_key).strip()]
        self._api_key = normalized_api_keys[0] if normalized_api_keys else ""
        self._api_key_pool = McpApiKeyPool(provider_name=provider_name, api_keys=normalized_api_keys)
        self._timeout_seconds = max(5, int(timeout_seconds or 30))
        self._rate_limit_requests = max(1, int(rate_limit_requests or 1))
        self._rate_limit_window_seconds = max(1, int(rate_limit_window_seconds or 1))
        self._retry_max_attempts = max(1, min(5, int(retry_max_attempts or 1)))
        self._retry_backoff_seconds = max(0.0, min(5.0, float(retry_backoff_seconds or 0.0)))

    def call_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """调用 MCP 工具并返回标准化结果。"""
        self._acquire_rate_limit(action=f"call_tool:{tool_name}")
        started = time.perf_counter()
        result, execution_meta = self._execute_with_api_key_failover(
            action=f"call_tool:{tool_name}",
            operation=lambda api_key, transport: self._run_in_loop(
                self._call_tool_async(
                    transport=transport,
                    tool_name=tool_name,
                    arguments=arguments,
                    api_key=api_key,
                )
            ),
            log_context={"tool": tool_name},
        )

        payload = result["payload"]
        raw = result["raw"]
        if raw.get("is_error"):
            raise ValidationException(
                message=f"{self._provider_name} 工具调用返回错误",
                code="MCP_TOOL_ERROR",
                errors={"provider": self._provider_name, "tool": tool_name, "payload": payload},
            )

        duration_ms = int((time.perf_counter() - started) * 1000)
        result["transport"] = str(execution_meta.get("transport") or self._transport)
        result["requested_transport"] = self._transport
        result["fallback_used"] = result["transport"] != self._transport
        result["duration_ms"] = max(0, duration_ms)
        result["attempt_count"] = max(1, int(execution_meta.get("attempt_count", 1) or 1))
        result["api_key_pool_size"] = max(1, int(execution_meta.get("api_key_pool_size", 1) or 1))
        result["api_key_attempt_count"] = max(1, int(execution_meta.get("api_key_attempt_count", 1) or 1))
        result["api_key_switched"] = bool(execution_meta.get("api_key_switched", False))
        return result

    async def acall_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """异步版本的 call_tool，直接 await _call_tool_async，避免 run_coroutine_threadsafe 阻塞。"""
        self._acquire_rate_limit(action=f"call_tool:{tool_name}")
        started = time.perf_counter()
        result, execution_meta = await self._aexecute_with_api_key_failover(
            action=f"call_tool:{tool_name}",
            operation=lambda api_key, transport: self._call_tool_async(
                transport=transport,
                tool_name=tool_name,
                arguments=arguments,
                api_key=api_key,
            ),
            log_context={"tool": tool_name},
        )

        payload = result["payload"]
        raw = result["raw"]
        if raw.get("is_error"):
            raise ValidationException(
                message=f"{self._provider_name} 工具调用返回错误",
                code="MCP_TOOL_ERROR",
                errors={"provider": self._provider_name, "tool": tool_name, "payload": payload},
            )

        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info("MCP tool %s completed in %.1fms", tool_name, elapsed_ms)

        result["transport"] = str(execution_meta.get("transport") or self._transport)
        result["requested_transport"] = self._transport
        result["fallback_used"] = result["transport"] != self._transport
        result["duration_ms"] = max(0, int(elapsed_ms))
        result["attempt_count"] = max(1, int(execution_meta.get("attempt_count", 1) or 1))
        result["api_key_pool_size"] = max(1, int(execution_meta.get("api_key_pool_size", 1) or 1))
        result["api_key_attempt_count"] = max(1, int(execution_meta.get("api_key_attempt_count", 1) or 1))
        result["api_key_switched"] = bool(execution_meta.get("api_key_switched", False))
        return cast(dict[str, Any], result)

    def list_tools(self) -> list[str]:
        """获取远端 MCP 可用工具名列表。"""
        return [item["name"] for item in self.describe_tools() if item.get("name")]

    def describe_tools(self) -> list[dict[str, Any]]:
        """获取远端 MCP 工具定义（名称、描述、参数 schema）。"""
        self._acquire_rate_limit(action="describe_tools")
        tools, _meta = self._execute_with_api_key_failover(
            action="describe_tools",
            operation=lambda api_key, transport: self._run_in_loop(
                self._describe_tools_async(
                    transport=transport,
                    api_key=api_key,
                )
            ),
        )
        return tools

    def _read_timeout_seconds(self) -> float:
        """单次读的超时。``_open_session`` 写给 httpx / SSE 的值与它同源。"""
        return max(60.0, float(self._timeout_seconds) * 3)

    def _blocking_timeout_seconds(self) -> float:
        """同步壳等常驻 loop 的总超时，**必须晚于**内层读超时。

        取小了（旧值 ``timeout_seconds + 30`` = 60s < 读超时 90s）会把慢响应提前掐成
        内置 ``TimeoutError``：它不属于 ``httpx`` 超时族，既报不出 ``MCP_TIMEOUT``、
        也不会被重试。一次调用最多两次网上往返（``initialize`` + 业务调用）加一次连接，
        故按此上限再加 30s 调度余量。
        """
        return float(self._timeout_seconds) + self._read_timeout_seconds() * 2 + 30.0

    def _run_in_loop(self, coro: Coroutine[Any, Any, _ResultT]) -> _ResultT:
        """把协程丢到常驻 loop 上等结果；外层超时必须 cancel，否则会话被占到内层超时。"""
        future = asyncio.run_coroutine_threadsafe(coro, _get_or_create_loop())
        try:
            return future.result(timeout=self._blocking_timeout_seconds())
        except TimeoutError:
            future.cancel()
            raise

    async def _call_tool_async(
        self,
        *,
        transport: str,
        tool_name: str,
        arguments: dict[str, Any],
        api_key: str,
    ) -> dict[str, Any]:
        async with self._open_session(transport=transport, api_key=api_key) as session:
            result = await session.call_tool(name=tool_name, arguments=arguments)
        payload = self._extract_payload(result)
        return {
            "payload": payload,
            "raw": {
                "is_error": bool(result.is_error),
                "structured_content": result.structured_content,
                "content": [_serialize_content_item(item) for item in result.content],
            },
        }

    async def _describe_tools_async(self, *, transport: str, api_key: str) -> list[dict[str, Any]]:
        async with self._open_session(transport=transport, api_key=api_key) as session:
            result = await session.list_tools()
        tools: list[dict[str, Any]] = []
        for item in result.tools:
            name = str(getattr(item, "name", "") or "").strip()
            if not name:
                continue
            description = str(getattr(item, "description", "") or "").strip()
            input_schema = getattr(item, "input_schema", None)
            if not isinstance(input_schema, dict):
                input_schema = {}
            tools.append(
                {
                    "name": name,
                    "description": description,
                    "input_schema": input_schema,
                }
            )
        return tools

    @asynccontextmanager
    async def _open_session(self, *, transport: str, api_key: str) -> Any:  # pragma: no cover
        headers = self._headers(transport=transport, api_key=api_key)
        if transport == _TRANSPORT_SSE:
            async with sse_client(
                self._sse_url,
                headers=headers,
                timeout=float(self._timeout_seconds),
                sse_read_timeout=self._read_timeout_seconds(),
                httpx_client_factory=_mcp_http_client_factory,
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    yield session
            return

        timeout = httpx2.Timeout(float(self._timeout_seconds), read=self._read_timeout_seconds())
        async with httpx2.AsyncClient(headers=headers, timeout=timeout, trust_env=_MCP_TRUST_ENV) as http_client:
            async with streamable_http_client(
                self._base_url,
                http_client=http_client,
                terminate_on_close=True,
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    yield session

    def _headers(self, *, transport: str, api_key: str) -> dict[str, str]:
        # 天眼查当前网关对不同传输协议的鉴权兼容性并不稳定：
        # - SSE 持续使用标准 Bearer
        # - streamable-http 仍沿用既有 lowercase bearer，并在异常时快速回退到 SSE
        scheme = "bearer" if transport == _TRANSPORT_STREAMABLE_HTTP else "Bearer"
        return {"Authorization": f"{scheme} {str(api_key or self._api_key).strip()}"}

    def _transport_attempts(self) -> list[str]:
        if (
            self._transport == _TRANSPORT_STREAMABLE_HTTP
            and self._sse_url
            and self._is_transport_unhealthy(self._transport)
        ):
            return [_TRANSPORT_SSE]
        attempts = [self._transport]
        if self._transport == _TRANSPORT_STREAMABLE_HTTP and self._sse_url:
            attempts.append(_TRANSPORT_SSE)
        return attempts

    def _execute_with_api_key_failover(
        self,
        *,
        action: str,
        operation: Callable[[str, str], _ResultT],
        log_context: dict[str, Any] | None = None,
    ) -> tuple[_ResultT, dict[str, Any]]:
        api_keys = self._api_key_pool.ordered_keys()
        if not api_keys:
            raise ExternalServiceError(
                message=f"{self._provider_name} API Key 未配置",
                code="MCP_API_KEY_MISSING",
                errors={"provider": self._provider_name, "action": action},
            )

        total_attempt_count = 0
        api_key_attempt_count = 0
        last_error: Exception | None = None
        extra = dict(log_context or {})
        for api_key_index, api_key in enumerate(api_keys):
            api_key_attempt_count += 1
            fingerprint = self._api_key_pool.fingerprint(api_key)
            result, transport_used, transport_attempt_count, current_error = self._run_transport_attempts(
                action=action,
                operation=operation,
                api_key=api_key,
                log_context=extra,
            )
            total_attempt_count += transport_attempt_count
            if current_error is None and result is not None:
                self._api_key_pool.mark_success(api_key)
                return result, {
                    "transport": transport_used,
                    "attempt_count": total_attempt_count,
                    "api_key_pool_size": len(api_keys),
                    "api_key_attempt_count": api_key_attempt_count,
                    "api_key_switched": api_key_attempt_count > 1,
                }
            if current_error is None:
                continue
            last_error = current_error
            if self._should_switch_api_key(current_error):
                self._mark_api_key_failure(api_key=api_key, exc=current_error)
                has_more_keys = api_key_index < len(api_keys) - 1
                if has_more_keys:
                    logger.warning(
                        "MCP request failed with current api key, switch to next key",
                        extra={
                            "provider": self._provider_name,
                            "action": action,
                            "api_key_fingerprint": fingerprint,
                            "api_key_index": api_key_index + 1,
                            "api_key_pool_size": len(api_keys),
                            "error_type": type(current_error).__name__,
                            **extra,
                        },
                    )
                    continue
            self._raise_transport_error(action=action, exc=current_error)

        if last_error is not None:
            self._raise_transport_error(action=action, exc=last_error)
        raise ExternalServiceError(
            message=f"{self._provider_name} 调用异常",
            code="MCP_TRANSPORT_ERROR",
            errors={"provider": self._provider_name, "action": action},
        )

    def _run_transport_attempts(
        self,
        *,
        action: str,
        operation: Callable[[str, str], _ResultT],
        api_key: str,
        log_context: dict[str, Any] | None = None,
    ) -> tuple[_ResultT | None, str, int, Exception | None]:
        attempts = self._transport_attempts()
        last_error: Exception | None = None
        # 主传输（第一个被尝试的传输）的真因。备用传输常常是因为端点根本不存在才报 404，
        # 若拿「最后一次」异常去分类，真实原因（连不上 / 代理 / 超时）就被它顶掉了——
        # 天眼查的 SSE 端点恒 404，这条覆盖曾让「网络不通」显示成「调用失败（HTTP 404）」。
        primary_error: Exception | None = None
        total_attempt_count = 0
        extra = dict(log_context or {})
        for index, transport in enumerate(attempts):
            for retry_index in range(self._retry_max_attempts):
                total_attempt_count += 1
                try:
                    result = operation(api_key, transport)
                    self._clear_transport_unhealthy(transport)
                    return result, transport, total_attempt_count, None
                except Exception as exc:
                    last_error = exc
                    if primary_error is None:
                        primary_error = exc
                    has_more_retry = retry_index < self._retry_max_attempts - 1
                    if has_more_retry and self._should_retry(exc):
                        delay = self._retry_backoff_seconds * (2**retry_index)
                        if delay > 0:
                            time.sleep(delay)
                        logger.warning(
                            "MCP request failed, retry with same transport: %s",
                            _describe_exception(exc),
                            extra={
                                "provider": self._provider_name,
                                "action": action,
                                "transport": transport,
                                "retry_index": retry_index + 1,
                                "retry_max_attempts": self._retry_max_attempts,
                                "error_type": type(exc).__name__,
                                **extra,
                            },
                        )
                        continue
                    break

            has_fallback = index < len(attempts) - 1
            if has_fallback and last_error is not None:
                self._mark_transport_unhealthy(transport=transport, exc=last_error)
                logger.warning(
                    "MCP request failed on primary transport, retry with fallback: %s",
                    _describe_exception(last_error),
                    extra={
                        "provider": self._provider_name,
                        "action": action,
                        "primary_transport": transport,
                        "fallback_transport": attempts[index + 1],
                        "error_type": type(last_error).__name__,
                        **extra,
                    },
                )
                continue
        return None, self._transport, total_attempt_count, primary_error if primary_error is not None else last_error

    async def _aexecute_with_api_key_failover(
        self,
        *,
        action: str,
        operation: Callable[[str, str], Any],
        log_context: dict[str, Any] | None = None,
    ) -> tuple[Any, dict[str, Any]]:
        """异步版本的 _execute_with_api_key_failover，直接 await 而非 run_coroutine_threadsafe。"""
        api_keys = self._api_key_pool.ordered_keys()
        if not api_keys:
            raise ExternalServiceError(
                message=f"{self._provider_name} API Key 未配置",
                code="MCP_API_KEY_MISSING",
                errors={"provider": self._provider_name, "action": action},
            )

        total_attempt_count = 0
        api_key_attempt_count = 0
        last_error: Exception | None = None
        extra = dict(log_context or {})
        for api_key_index, api_key in enumerate(api_keys):
            api_key_attempt_count += 1
            fingerprint = self._api_key_pool.fingerprint(api_key)
            result, transport_used, transport_attempt_count, current_error = await self._arun_transport_attempts(
                action=action,
                operation=operation,
                api_key=api_key,
                log_context=extra,
            )
            total_attempt_count += transport_attempt_count
            if current_error is None and result is not None:
                self._api_key_pool.mark_success(api_key)
                return result, {
                    "transport": transport_used,
                    "attempt_count": total_attempt_count,
                    "api_key_pool_size": len(api_keys),
                    "api_key_attempt_count": api_key_attempt_count,
                    "api_key_switched": api_key_attempt_count > 1,
                }
            if current_error is None:
                continue
            last_error = current_error
            if self._should_switch_api_key(current_error):
                self._mark_api_key_failure(api_key=api_key, exc=current_error)
                has_more_keys = api_key_index < len(api_keys) - 1
                if has_more_keys:
                    logger.warning(
                        "MCP request failed with current api key, switch to next key",
                        extra={
                            "provider": self._provider_name,
                            "action": action,
                            "api_key_fingerprint": fingerprint,
                            "api_key_index": api_key_index + 1,
                            "api_key_pool_size": len(api_keys),
                            "error_type": type(current_error).__name__,
                            **extra,
                        },
                    )
                    continue
            self._raise_transport_error(action=action, exc=current_error)

        if last_error is not None:
            self._raise_transport_error(action=action, exc=last_error)
        raise ExternalServiceError(
            message=f"{self._provider_name} 调用异常",
            code="MCP_TRANSPORT_ERROR",
            errors={"provider": self._provider_name, "action": action},
        )

    async def _arun_transport_attempts(
        self,
        *,
        action: str,
        operation: Callable[[str, str], Any],
        api_key: str,
        log_context: dict[str, Any] | None = None,
    ) -> tuple[Any | None, str, int, Exception | None]:
        """异步版本的 _run_transport_attempts，使用 asyncio.sleep 替代 time.sleep。"""
        attempts = self._transport_attempts()
        last_error: Exception | None = None
        # 主传输（第一个被尝试的传输）的真因。备用传输常常是因为端点根本不存在才报 404，
        # 若拿「最后一次」异常去分类，真实原因（连不上 / 代理 / 超时）就被它顶掉了——
        # 天眼查的 SSE 端点恒 404，这条覆盖曾让「网络不通」显示成「调用失败（HTTP 404）」。
        primary_error: Exception | None = None
        total_attempt_count = 0
        extra = dict(log_context or {})
        for index, transport in enumerate(attempts):
            for retry_index in range(self._retry_max_attempts):
                total_attempt_count += 1
                try:
                    result = await operation(api_key, transport)
                    self._clear_transport_unhealthy(transport)
                    return result, transport, total_attempt_count, None
                except Exception as exc:
                    last_error = exc
                    if primary_error is None:
                        primary_error = exc
                    has_more_retry = retry_index < self._retry_max_attempts - 1
                    if has_more_retry and self._should_retry(exc):
                        delay = self._retry_backoff_seconds * (2**retry_index)
                        if delay > 0:
                            await asyncio.sleep(delay)
                        logger.warning(
                            "MCP request failed, retry with same transport: %s",
                            _describe_exception(exc),
                            extra={
                                "provider": self._provider_name,
                                "action": action,
                                "transport": transport,
                                "retry_index": retry_index + 1,
                                "retry_max_attempts": self._retry_max_attempts,
                                "error_type": type(exc).__name__,
                                **extra,
                            },
                        )
                        continue
                    break

            has_fallback = index < len(attempts) - 1
            if has_fallback and last_error is not None:
                self._mark_transport_unhealthy(transport=transport, exc=last_error)
                logger.warning(
                    "MCP request failed on primary transport, retry with fallback: %s",
                    _describe_exception(last_error),
                    extra={
                        "provider": self._provider_name,
                        "action": action,
                        "primary_transport": transport,
                        "fallback_transport": attempts[index + 1],
                        "error_type": type(last_error).__name__,
                        **extra,
                    },
                )
                continue
        return None, self._transport, total_attempt_count, primary_error if primary_error is not None else last_error

    def _mark_transport_unhealthy(self, *, transport: str, exc: Exception) -> None:  # pragma: no cover
        if not self._should_quarantine_transport(transport=transport, exc=exc):
            return
        cache.set(self._transport_unhealthy_cache_key(transport), True, timeout=_TRANSPORT_UNHEALTHY_TTL_SECONDS)

    def _clear_transport_unhealthy(self, transport: str) -> None:  # pragma: no cover
        cache.delete(self._transport_unhealthy_cache_key(transport))

    def _is_transport_unhealthy(self, transport: str) -> bool:  # pragma: no cover
        return bool(cache.get(self._transport_unhealthy_cache_key(transport)))

    def _transport_unhealthy_cache_key(self, transport: str) -> str:
        base_digest = hashlib.md5(self._base_url.encode("utf-8"), usedforsecurity=False).hexdigest()
        return f"enterprise_data:transport_unhealthy:{self._provider_name}:{transport}:{base_digest}"

    def _extract_payload(self, result: types.CallToolResult) -> Any:
        if result.structured_content is not None:
            return result.structured_content

        parsed_json: list[Any] = []
        plain_text: list[str] = []
        for item in result.content:
            if getattr(item, "type", None) != "text":
                continue
            text = str(getattr(item, "text", "") or "").strip()
            if not text:
                continue
            parsed = _try_parse_json(text)
            if parsed is not None:
                parsed_json.append(parsed)
            else:
                plain_text.append(text)

        if len(parsed_json) == 1:
            return parsed_json[0]
        if parsed_json:
            return parsed_json
        if len(plain_text) == 1:
            return plain_text[0]
        if plain_text:
            return plain_text
        return [_serialize_content_item(item) for item in result.content]

    def _acquire_rate_limit(self, *, action: str) -> None:  # pragma: no cover
        now = int(time.time())
        window = self._rate_limit_window_seconds
        bucket = now // window
        key = f"enterprise_data:rate_limit:{self._provider_name}:{action}:{bucket}"
        expiry = window + 5

        if cache.add(key, 0, timeout=expiry):
            current = cache.incr(key)
        else:
            try:
                current = cache.incr(key)
            except ValueError:
                cache.set(key, 1, timeout=expiry)
                current = 1

        if int(current) <= self._rate_limit_requests:
            return

        retry_after = max(1, (bucket + 1) * window - now)
        raise ValidationException(
            message=f"{self._provider_name} 调用频率过高，请稍后重试",
            code="MCP_RATE_LIMITED",
            errors={
                "provider": self._provider_name,
                "action": action,
                "limit": self._rate_limit_requests,
                "window_seconds": window,
                "retry_after_seconds": retry_after,
            },
        )

    def _should_retry(self, exc: Exception) -> bool:  # pragma: no cover
        for item in _collect_related_exceptions(exc):
            if isinstance(item, (ValidationException, AuthenticationError)):
                return False
            if isinstance(item, (httpx2.TimeoutException, TimeoutError)):
                return True
            if isinstance(item, httpx2.ConnectError):
                return True
            if isinstance(item, httpx2.HTTPStatusError):
                status_code = int(getattr(item.response, "status_code", 0) or 0)
                if status_code == 429:
                    return False
                return 500 <= status_code < 600
        return False

    def _should_switch_api_key(self, exc: Exception) -> bool:  # pragma: no cover
        for item in _collect_related_exceptions(exc):
            if isinstance(item, AuthenticationError):
                return True
            # 上游 JSON-RPC 鉴权拒绝在翻译成 AuthenticationError 之前（这里是原始异常），
            # 同样要换 key——否则排在最前的死 key 永远轮不到下一个可用 key。
            if isinstance(item, MCPError) and _is_remote_auth_rejection(item):
                return True
            if isinstance(item, ExternalServiceError):
                status_code = int((getattr(item, "errors", {}) or {}).get("status_code") or 0)
                if str(getattr(item, "code", "") or "").strip() == "MCP_HTTP_ERROR" and status_code == 429:
                    return True
            if isinstance(item, httpx2.HTTPStatusError):
                status_code = int(getattr(item.response, "status_code", 0) or 0)
                if status_code == 429 or _is_auth_like_http_error(item):
                    return True
        return False

    def _mark_api_key_failure(self, *, api_key: str, exc: Exception) -> None:  # pragma: no cover
        if not api_key:
            return
        for item in _collect_related_exceptions(exc):
            if isinstance(item, AuthenticationError):
                self._api_key_pool.mark_auth_failed(api_key)
                return
            # -32001 / AUTH_TOKEN_INVALID 与 HTTP 401 的处置一致：这个 key 进 1 小时熔断。
            if isinstance(item, MCPError) and _is_remote_auth_rejection(item):
                self._api_key_pool.mark_auth_failed(api_key)
                return
            if isinstance(item, ExternalServiceError):
                status_code = int((getattr(item, "errors", {}) or {}).get("status_code") or 0)
                if str(getattr(item, "code", "") or "").strip() == "MCP_HTTP_ERROR" and status_code == 429:
                    self._api_key_pool.mark_rate_limited(api_key)
                    return
            if isinstance(item, httpx2.HTTPStatusError):
                status_code = int(getattr(item.response, "status_code", 0) or 0)
                if _is_auth_like_http_error(item):
                    self._api_key_pool.mark_auth_failed(api_key)
                    return
                if status_code == 429:
                    self._api_key_pool.mark_rate_limited(api_key)
                    return

    def _should_quarantine_transport(self, *, transport: str, exc: Exception) -> bool:
        """主传输失败后要不要「隔离」它（10 分钟内直接走 SSE）。

        只有**传输层自身**的问题才值得隔离。网络类错误（连不上 / 超时 / 5xx）必须排除：
        换一个传输走的是同一条网络，隔离带不来任何好处，却会把 10 分钟内的所有调用都钉到
        备用传输上。天眼查的 ``/sse`` 实测恒 404，于是「一次网络抖动」被放大成
        **10 分钟硬故障**，且报错被备用传输的 404 顶掉，真实原因（网络 / 代理）彻底看不见。

        ``MCPError`` 同理排除：那是上游**语义拒绝**（如企查查子服务回
        「当前用户未授权使用历史信息服务」），传输层本身是通的，换传输也好不了，
        反倒会让同一个子服务的越权错误把整条 streamable_http 通道隔离 10 分钟。
        """
        if transport != _TRANSPORT_STREAMABLE_HTTP:
            return False
        collected = _collect_related_exceptions(exc)
        for item in collected:
            if isinstance(item, MCPError):
                return False
        for item in collected:
            if isinstance(item, (httpx2.ConnectError, httpx2.TimeoutException, TimeoutError)):
                return False
            if isinstance(item, httpx2.HTTPStatusError):
                status_code = int(getattr(item.response, "status_code", 0) or 0)
                if status_code >= 500 or status_code == 429:
                    return False
        return True

    def _raise_transport_error(self, *, action: str, exc: Exception) -> None:  # pragma: no cover
        collected = _collect_related_exceptions(exc)
        for item in collected:
            if isinstance(item, (ValidationException, AuthenticationError, ExternalServiceError)):
                raise item

        for item in collected:
            if not isinstance(item, httpx2.HTTPStatusError):
                continue
            status_code = int(getattr(item.response, "status_code", 0) or 0)
            if _is_auth_like_http_error(item):
                raise AuthenticationError(
                    message=f"{self._provider_name} 鉴权失败，请检查 API Key",
                    code="MCP_AUTH_ERROR",
                    errors={"provider": self._provider_name, "status_code": status_code},
                ) from exc
            raise ExternalServiceError(
                message=f"{self._provider_name} 调用失败（HTTP {status_code}）",
                code="MCP_HTTP_ERROR",
                errors={"provider": self._provider_name, "action": action, "status_code": status_code},
            ) from exc

        for item in collected:
            if not isinstance(item, (httpx2.TimeoutException, TimeoutError)):
                continue
            raise ExternalServiceError(
                message=f"{self._provider_name} 调用超时",
                code="MCP_TIMEOUT",
                errors={"provider": self._provider_name, "action": action, "timeout_seconds": self._timeout_seconds},
            ) from exc

        for item in collected:
            if not isinstance(item, httpx2.ConnectError):
                continue
            raise ExternalServiceError(
                message=f"{self._provider_name} 网络连接失败",
                code="MCP_NETWORK_ERROR",
                errors={"provider": self._provider_name, "action": action},
            ) from exc

        # 上游 MCP 服务自己的拒绝（鉴权/套餐/子服务未授权）走的是 JSON-RPC error，
        # SDK 抛 ``MCPError``，被 anyio 的 TaskGroup 裹进 ``ExceptionGroup``。
        # 以前这里没有这一轮，于是唯一有信息量的那句话
        # （"当前用户未授权使用历史信息服务"）被压成「调用异常 / MCP_TRANSPORT_ERROR」。
        for item in collected:
            if not isinstance(item, MCPError):
                continue
            if _is_remote_auth_rejection(item):
                # 必须长成 ``AuthenticationError``：只有这个类型会把「key 坏了」透到
                # 上层（前端提示轮换 key、Key 池熔断），躲在 ``MCP_REMOTE_ERROR`` 里
                # 就只是一句「调用失败」。消息只带 provider 与上游原话，**不含 key**。
                raise AuthenticationError(
                    message=f"{self._provider_name} 上游鉴权失败：{item.message}",
                    code="MCP_AUTH_ERROR",
                    errors={
                        "provider": self._provider_name,
                        "action": action,
                        "remote_code": int(item.code),
                        "remote_error_code": _remote_error_code(item),
                        "remote_message": item.message,
                    },
                ) from exc
            raise ExternalServiceError(
                message=f"{self._provider_name} 上游拒绝：{item.message}",
                code="MCP_REMOTE_ERROR",
                errors={
                    "provider": self._provider_name,
                    "action": action,
                    "remote_code": int(item.code),
                    "remote_message": item.message,
                },
            ) from exc

        # 这里不在 except 块内（``_run_transport_attempts`` 早已返回），
        # ``logger.exception`` 只会打出 ``NoneType: None``；用 warning + 真实原因摘要。
        logger.warning(
            "MCP transport failed: %s",
            _describe_exception(exc),
            extra={"provider": self._provider_name, "action": action, "error_type": type(exc).__name__},
        )
        raise ExternalServiceError(
            message=f"{self._provider_name} 调用异常",
            code="MCP_TRANSPORT_ERROR",
            errors={"provider": self._provider_name, "action": action, "error_type": type(exc).__name__},
        ) from exc


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _serialize_content_item(item: Any) -> dict[str, Any]:
    if hasattr(item, "model_dump"):
        return cast(dict[str, Any], item.model_dump(by_alias=True, mode="json", exclude_none=True))
    return {"value": str(item)}


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _try_parse_json(text: str) -> Any | None:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _is_auth_like_http_error(error: httpx2.HTTPStatusError) -> bool:
    status_code = int(getattr(error.response, "status_code", 0) or 0)
    if status_code in (401, 403):
        return True
    # 429（限流）永远不是「key 坏了」：上游限流/配额响应体里常带 token / api key 字样
    # （含 JSON 键），按关键词嗅探会把好 key 熔断 1 小时、还报「请检查 API Key」。
    if status_code == 429:
        return False

    response = getattr(error, "response", None)
    if response is None:
        return False

    lowered_text = ""
    try:
        lowered_text = str(response.text or "").lower()
    except Exception:
        lowered_text = ""
    if _contains_auth_token(lowered_text):
        return True

    try:
        body = response.json()
    except Exception:
        return False

    flattened_hint = _flatten_error_payload_text(body)
    if not flattened_hint:
        return False
    return _contains_auth_token(flattened_hint)


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _contains_auth_token(text: str) -> bool:
    normalized = str(text or "").lower()
    auth_tokens = (
        "auth_error",
        "authentication",
        "authentication_error",
        "unauthorized",
        "invalid api key",
        "apikey",
        "api key",
        "token",
        "signature",
    )
    return any(token in normalized for token in auth_tokens)


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _flatten_error_payload_text(payload: Any) -> str:
    fragments: list[str] = []

    def _walk(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, (str, int, float, bool)):
            text = str(value).strip().lower()
            if text:
                fragments.append(text)
            return
        if isinstance(value, dict):
            for key, nested in value.items():
                key_text = str(key).strip().lower()
                if key_text:
                    fragments.append(key_text)
                _walk(nested)
            return
        if isinstance(value, list):
            for nested in value:
                _walk(nested)
            return

    _walk(payload)
    return " ".join(fragments)


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _remote_error_code(mcp_error: MCPError) -> str:
    """取 JSON-RPC ``error.data.error_code``（如 ``AUTH_TOKEN_INVALID``）。

    SDK 只保证 ``data`` 是 ``Any``：真实反序列化出来是 dict，手工构造的桩可能是对象，
    两种形态都取，取不到就是空串。
    """
    data = getattr(mcp_error, "data", None)
    if isinstance(data, dict):
        raw_code = data.get("error_code")
    else:
        raw_code = getattr(data, "error_code", None)
    return str(raw_code or "").strip()


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _is_remote_auth_rejection(mcp_error: MCPError) -> bool:
    """这次 JSON-RPC 拒绝是不是「key 无效」——见文件顶部两个常量的来历。"""
    if int(getattr(mcp_error, "code", 0) or 0) == _REMOTE_AUTH_REJECTION_CODE:
        return True
    return _remote_error_code(mcp_error).upper() in _REMOTE_AUTH_REJECTION_NAMES


# ↓↓ 由 McpToolClient 下沉的模块级纯函数（四层架构静态方法棘轮）
def _describe_exception(exc: BaseException) -> str:
    """把异常压成一行「真实原因」摘要，专治 ``ExceptionGroup`` 的废话文案。

    anyio 的 TaskGroup 会把 ConnectError 包成 ``ExceptionGroup``，而组对象的 ``str()`` 只有
    ``unhandled errors in a TaskGroup (1 sub-exception)``——DNS / 拒连 / 代理全部长得一样，
    本次排障就卡在这行日志上。这里取组内最具体的叶子异常。
    """
    leaves = [item for item in _collect_related_exceptions(exc) if not isinstance(item, BaseExceptionGroup)]
    target: BaseException = leaves[-1] if leaves else exc
    if isinstance(target, MCPError):
        # ``MCPError.__str__`` 是 ``(code, message, data)`` 元组 repr，唯一有用的是 ``.message``。
        return f"MCPError: {target.message}"
    message = str(target or "").strip()
    return f"{type(target).__name__}: {message}" if message else type(target).__name__


def _collect_related_exceptions(exc: BaseException) -> list[BaseException]:
    queue: list[BaseException] = [exc]
    seen: set[int] = set()
    collected: list[BaseException] = []

    while queue:
        current = queue.pop(0)
        marker = id(current)
        if marker in seen:
            continue
        seen.add(marker)
        collected.append(current)

        if isinstance(current, BaseExceptionGroup):
            queue.extend(current.exceptions)

        cause = getattr(current, "__cause__", None)
        if isinstance(cause, BaseException):
            queue.append(cause)

        context = getattr(current, "__context__", None)
        if isinstance(context, BaseException):
            queue.append(context)

    return collected
