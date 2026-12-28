"""邮件出站目标 SSRF 守卫（R2-02 统一入口）。

复用 ``apps.core.utils.outbound_guard``，不另造网段表：

- **IMAP**：``validate_outbound_host(host, port=port, allowed_ports=ALLOWED_IMAP_PORTS)``
  —— 解析出的全部 A/AAAA 必须公网，端口只允许 143 / 993；返回可钉在连接上的 IP。
- **EWS**：``validate_outbound_url(url, schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS)``
  —— 只允许 https + 443 + 公网解析，禁止明文 http 携带 BasicAuth；返回
  ``pinned_url`` / ``host_header`` / ``sni_hostname`` 供请求层钉 IP。

校验失败统一抛 ``OutboundTargetError``（``ValueError`` 子类）：IMAP/EWS 同步与附件回源
的异常族（``ValueError`` / ``OSError`` / ``RuntimeError``）都能把它翻成可读失败，
来源保存（create/update）由 API 层再翻成 ``ValidationException(code="MAIL_TARGET_BLOCKED")``。
所有入口共用同一守卫，避免「测试连接安全、实际同步绕过」。
"""

from __future__ import annotations

import imaplib
import socket
import ssl
from typing import Any, cast

from apps.core.utils.outbound_guard import (
    ALLOWED_HTTPS_PORTS,
    ALLOWED_IMAP_PORTS,
    OutboundTargetError,
    ValidatedOutboundURL,
    validate_outbound_host,
    validate_outbound_url,
)


def blocked_target_message(exc: OutboundTargetError) -> str:
    """把出站守卫的拒绝原因翻成面向用户的统一文案（与测连路径同口径）。"""
    return f"目标地址未通过出站安全校验（仅允许公网地址与标准邮件端口）：{exc}"


def validate_ews_target(url: str) -> ValidatedOutboundURL:
    """校验 EWS 端点（https + 443 + 公网），失败抛 ``OutboundTargetError``。"""
    return validate_outbound_url(url, schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS)


def validate_imap_target(host: str, port: int) -> str:
    """校验 IMAP 主机与端口（公网 + 143/993），返回可钉 IP；失败抛 ``OutboundTargetError``。"""
    return validate_outbound_host(host, port=port, allowed_ports=ALLOWED_IMAP_PORTS)


def ews_request_parts(target: ValidatedOutboundURL) -> tuple[str, dict[str, str], dict[str, Any]]:
    """已校验 EWS 目标 → ``(pinned_url, headers, extensions)``（Host + TLS SNI 保留原域名）。"""
    return (
        target.pinned_url,
        {"Host": target.host_header},
        {"sni_hostname": target.sni_hostname},
    )


def validate_source_connection_targets(
    *,
    mail_protocol: str,
    imap_host: str,
    imap_port: int,
    ews_url: str,
    credential: Any | None = None,
) -> None:
    """来源保存（create/update）时校验连接目标：后续同步会连到的地址必须当场过守卫。

    - 非空 ``imap_host``：公网 + 端口白名单（143/993）；
    - 非空 ``ews_url``：https + 443 + 公网；
    - 协议显式为 EWS 且未填 ``ews_url``：按运行期 ``resolve_ews_url`` 推断出的地址同样校验。
    """
    protocol = (mail_protocol or "imap").strip().lower()
    host = (imap_host or "").strip()
    explicit_ews = (ews_url or "").strip()

    if host:
        validate_imap_target(host, int(imap_port))

    if explicit_ews or (protocol == "ews" and host):
        # 与运行期 resolve_ews_url 保持同一归一化：缺 scheme 补 https，显式 http 原样 → 被守卫拒。
        from types import SimpleNamespace

        from apps.message_hub.services.ews.ews_fetcher import resolve_ews_url

        shim = SimpleNamespace(ews_url=explicit_ews, imap_host=host, credential=credential)
        effective_ews = resolve_ews_url(shim)  # type: ignore[arg-type]
        if effective_ews:
            validate_ews_target(effective_ews)


def build_pinned_imap_connection(
    host: str,
    pinned_ip: str,
    port: int,
    *,
    use_ssl: bool,
    ssl_context: ssl.SSLContext,
    timeout: float,
    imap4: type[imaplib.IMAP4] = imaplib.IMAP4,
    imap4_ssl: type[imaplib.IMAP4_SSL] = imaplib.IMAP4_SSL,
) -> imaplib.IMAP4:
    """连接 IMAP 时钉到已校验 IP，同时保留原主机名做 TLS SNI / 证书校验。

    ``imaplib`` 的 ``IMAP4_SSL._create_socket`` 会用 ``self.host`` 同时做连接与 SNI；
    这里用动态子类覆盖 ``_create_socket``，把 TCP 目标换成已校验的 ``pinned_ip``，
    仍用原 ``host`` 作为 ``server_hostname``（消除 DNS rebinding TOCTOU 且不破坏证书校验）。
    ``imap4`` / ``imap4_ssl`` 形参供单测注入替身；传进来的若不是类（如 MagicMock 替身），
    按原调用形状直接透传，不构造子类。
    """

    def _pinned_class(base: Any, *, wrap_tls: bool) -> Any:
        if not isinstance(base, type):
            return None

        class _PinnedImap4(base):
            def _create_socket(self, timeout_val: float | None) -> socket.socket:
                server_hostname = None if not self.host else self.host
                sock = socket.create_connection((pinned_ip, self.port), timeout_val)
                if wrap_tls:
                    return cast(socket.socket, self.ssl_context.wrap_socket(sock, server_hostname=server_hostname))
                return sock

        return _PinnedImap4

    if use_ssl:
        pinned_ssl = _pinned_class(imap4_ssl, wrap_tls=True)
        if pinned_ssl is None:
            return cast(imaplib.IMAP4, imap4_ssl(host, port, ssl_context=ssl_context, timeout=timeout))
        return cast(imaplib.IMAP4, pinned_ssl(host, port, ssl_context=ssl_context, timeout=timeout))

    plain_cls = _pinned_class(imap4, wrap_tls=False)
    if plain_cls is None:
        conn = imap4(host, port, timeout=timeout)
    else:
        conn = cast(imaplib.IMAP4, plain_cls(host, port, timeout=timeout))
    conn.starttls(ssl_context=ssl_context)
    return conn


__all__ = [
    "blocked_target_message",
    "build_pinned_imap_connection",
    "ews_request_parts",
    "validate_ews_target",
    "validate_imap_target",
    "validate_source_connection_targets",
]
