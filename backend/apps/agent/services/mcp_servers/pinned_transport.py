"""外部 MCP 出站钉 IP 传输层（防 DNS 重绑定绕过 SSRF 守卫）。

设计与 ``apps.core.http.safe_outbound.pinned_request_parts`` / ``outbound_guard.ValidatedOutboundURL``
同口径：校验阶段解析并校验主机，连接阶段把请求 URL 主机改写为已校验 ``pinned_ip``，
同时保留原域名的 ``Host`` 头与 TLS ``sni_hostname`` 扩展，校验与连接之间不再二次解析 DNS。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx2


class PinnedIPAsyncHTTPTransport(httpx2.AsyncHTTPTransport):
    """把每个出站请求钉在已校验 IP 上的异步 HTTP 传输。

    - URL 主机改为 ``pinned_ip``（不再由 httpcore 按域名解析 DNS）；
    - ``Host`` 头覆盖为原域名的 ``host_header``；
    - https 请求带 ``extensions["sni_hostname"] = 原域名`` 供 TLS SNI / 证书校验；
    - 请求主机与已校验主机不一致时直接拒绝（防止重定向/拼接 URL 逃逸到其它主机）。
    """

    def __init__(
        self,
        *,
        pinned_ip: str,
        host_header: str,
        sni_hostname: str,
        **transport_kwargs: Any,
    ) -> None:
        raw_pinned_ip = (pinned_ip or "").strip()
        raw_sni = (sni_hostname or "").strip()
        if not raw_pinned_ip or not raw_sni:
            raise ValueError("外部 MCP 缺少已校验的 pinned_ip/主机名，拒绝按原域名建连")
        self.pinned_ip = raw_pinned_ip
        self.sni_hostname = raw_sni
        self.host_header = (host_header or raw_sni).strip() or raw_sni
        transport_kwargs.setdefault("trust_env", False)
        super().__init__(**transport_kwargs)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raw_host = request.url.raw_host.decode("ascii", errors="ignore").lower().rstrip(".")
        expected_host = self.sni_hostname.lower().rstrip(".")
        if not raw_host or raw_host != expected_host:
            raise httpx2.ConnectError(f"外部 MCP 请求主机与已校验目标不一致，已拒绝：{raw_host or '空'}")

        pinned_url = request.url.copy_with(host=self.pinned_ip)
        headers = httpx2.Headers(request.headers)
        headers["Host"] = self.host_header
        extensions = dict(request.extensions)
        if request.url.scheme == "https":
            extensions["sni_hostname"] = self.sni_hostname

        pinned_request = httpx2.Request(
            method=request.method,
            url=pinned_url,
            headers=headers,
            stream=request.stream,
            extensions=extensions,
        )
        return await super().handle_async_request(pinned_request)


def make_pinned_client_factory(
    spec: Any,
    *,
    default_timeout: float,
) -> Callable[..., httpx2.AsyncClient]:
    """按 fastmcp ``McpHttpClientFactory`` 形状返回钉 IP 客户端工厂。

    接受并吞掉 ``follow_redirects`` 等额外关键字参数（fastmcp 的 streamable_http 传输会传），
    强制 ``follow_redirects=False``：跨源重定向不跟随，同源重定向由 MCP SDK 自行处理。
    """

    def _client_factory(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
        **kwargs: Any,
    ) -> httpx2.AsyncClient:
        # fastmcp 的 StreamableHttpTransport 会传 follow_redirects=True 等关键字参数；
        # 统一吞掉并保持默认超时（探测 15s / 运行时 60s），跨源重定向一律不跟随。
        del timeout, kwargs
        pinned_ip = str(getattr(spec, "pinned_ip", "") or "").strip()
        sni_hostname = str(getattr(spec, "sni_hostname", "") or "").strip()
        host_header = str(getattr(spec, "host_header", "") or "").strip() or sni_hostname
        if not pinned_ip or not sni_hostname:
            raise ValueError("外部 MCP 缺少已校验的 pinned_ip/主机名，拒绝建连")
        merged_headers = {**(headers or {}), **(getattr(spec, "headers", None) or {})}
        return httpx2.AsyncClient(
            headers=merged_headers,
            timeout=httpx2.Timeout(default_timeout),
            auth=auth,
            trust_env=False,
            follow_redirects=False,
            transport=PinnedIPAsyncHTTPTransport(
                pinned_ip=pinned_ip,
                host_header=host_header,
                sni_hostname=sni_hostname,
            ),
        )

    return _client_factory


def build_pinned_fastmcp_transport(spec: Any, *, default_timeout: float) -> Any:
    """构造带钉 IP 客户端工厂的 fastmcp SSE / Streamable HTTP 传输。"""
    from fastmcp.client.transports import SSETransport, StreamableHttpTransport

    client_factory = make_pinned_client_factory(spec, default_timeout=default_timeout)
    if str(getattr(spec, "transport", "") or "").strip().lower() == "sse":
        return SSETransport(
            url=spec.url,
            headers=spec.headers,
            sse_read_timeout=default_timeout,
            httpx_client_factory=client_factory,
        )
    return StreamableHttpTransport(
        url=spec.url,
        headers=spec.headers,
        httpx_client_factory=client_factory,
    )


__all__ = [
    "PinnedIPAsyncHTTPTransport",
    "build_pinned_fastmcp_transport",
    "make_pinned_client_factory",
]
