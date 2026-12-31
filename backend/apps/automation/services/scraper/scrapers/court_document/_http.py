"""法院/政务站点专用 httpx 客户端工厂。

## 为什么必须 ``trust_env=False``

法院文书下载全部是**国内政务直连**（zxfw.court.gov.cn、hbfy.gov.cn、
各级法院 OSS），不该经过任何出口代理。但 ``httpx.Client()`` 默认
``trust_env=True``，会读 ``os.environ`` 里的 ``HTTP_PROXY`` / ``HTTPS_PROXY``。

真实事故（2026-11-17，任务 344）：

``backend/.env`` 里写着 ``HTTPS_PROXY=http://127.0.0.1:7897``（本地代理软件），
 ``load_dotenv()`` 把它注入了 ``os.environ``。当天代理软件没开，端口无监听，
 于是每一次直连 API 都变成：

    ConnectError: [Errno 61] Connection refused

 而当时的日志只说「直接 API 连续 3 次调用失败」，看不出是代理问题；风控上
 也完全没有必要——法院站点在国内，走代理反而更慢更不稳。

 ``trust_env=False`` 让这批请求**无视进程级代理环境变量**：代理软件开或没开，
 法院下载都走直连。副作用是也不会读 ``NETRC`` / ``SSL_CERT_FILE``——政务站点
 用公共 CA，不需要这两者。

## 代理软件确实需要时的出口

 真要给法院流量上代理，应该在 ``proxies=`` 显式传参（按需、可审计），
 而不是让它从环境变量里悄悄漏进来。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx

from apps.core.http.safe_outbound import pinned_request_parts
from apps.core.utils.outbound_guard import OutboundTargetError, validate_outbound_url

#: 法院/政务出站端口白名单：http 80、https 443，另放行广西司法送达网的 28083。
COURT_ALLOWED_PORTS: frozenset[int] = frozenset({80, 443, 28083})
#: 单次响应体上限（防恶意/异常大响应拖垮 worker 内存）。
COURT_MAX_RESPONSE_BYTES = 100 * 1024 * 1024


class _SizeLimitedStream(httpx.SyncByteStream):
    """响应体流包装：累计字节超过上限即抛错中止（防内存耗尽）。"""

    def __init__(self, inner: Any, max_bytes: int) -> None:
        self._inner = inner
        self._max_bytes = max_bytes
        self._total = 0

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._inner:
            self._total += len(chunk)
            if self._total > self._max_bytes:
                raise OutboundTargetError(f"响应体超过上限 {self._max_bytes} 字节")
            yield chunk

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if close is not None:
            close()


class _GuardedTransport(httpx.HTTPTransport):
    """每跳出站校验 + 钉 IP 的 httpx 传输层。

    httpx 的 ``follow_redirects=True`` 会为每一跳构造新的 Request 再交给本 transport，
    因此每次 ``handle_request`` 都重新 ``validate_outbound_url``（仅 http/https、端口白名单、
    全部解析地址公网，禁 userinfo），并把实际连接目标换成已校验 IP（Host/SNI 保留原域名），
    消除校验与连接之间的 DNS rebinding 窗口。原请求对象不改写——重定向解析与 cookie
    归属仍以原始域名 URL 为准。
    """

    def __init__(self, max_response_bytes: int = COURT_MAX_RESPONSE_BYTES, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._max_response_bytes = max_response_bytes

    def _build_pinned_request(self, request: httpx.Request) -> httpx.Request:
        target = validate_outbound_url(str(request.url), schemes=("http", "https"), allowed_ports=COURT_ALLOWED_PORTS)
        pinned_url, pinned_headers, extensions = pinned_request_parts(request.url, target.pinned_ip)
        headers = request.headers.copy()
        for name, value in pinned_headers.items():
            headers[name] = value
        merged_extensions = {**request.extensions, **extensions}
        return httpx.Request(
            method=request.method,
            url=pinned_url,
            headers=headers,
            stream=request.stream,
            extensions=merged_extensions,
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        pinned_request = self._build_pinned_request(request)
        response = super().handle_request(pinned_request)
        response.request = request
        response.stream = _SizeLimitedStream(response.stream, self._max_response_bytes)
        return response


def court_client(**kwargs: Any) -> httpx.Client:
    """创建法院/政务站点专用同步客户端（强制直连，忽略进程代理环境变量）。

    传参同 ``httpx.Client``；``trust_env`` 由本函数固定为 ``False``，
    调用方即使误传也会被覆盖——这是刻意的，避免再出现「某处漏配代理」。
    传输层固定为 :class:`_GuardedTransport`：每个请求（含每一跳重定向）都过
    ``outbound_guard.validate_outbound_url``（公网 IP + 端口白名单）并钉 IP，
    响应体超过 ``max_response_bytes`` 上限即中止。
    """
    kwargs.pop("trust_env", None)
    kwargs.pop("transport", None)
    kwargs.pop("mounts", None)
    max_response_bytes = int(kwargs.pop("max_response_bytes", COURT_MAX_RESPONSE_BYTES))
    transport = _GuardedTransport(max_response_bytes=max_response_bytes)
    return httpx.Client(trust_env=False, transport=transport, **kwargs)
