"""ICS URL provider — download .ics from a remote URL and parse it."""

from __future__ import annotations

import ipaddress
import logging
import socket
from urllib.parse import urlparse

import httpx

from apps.core.utils.outbound_guard import is_public_ip

from .base import CalendarEvent
from .ics_provider import IcsFileProvider

logger = logging.getLogger(__name__)

#: Maximum .ics file size to download (5 MB)
MAX_ICS_SIZE = 5 * 1024 * 1024

#: Download timeout in seconds
DOWNLOAD_TIMEOUT = 10

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)


def _read_limited(response: httpx.Response) -> bytes | None:
    """流式读取响应体，超过 MAX_ICS_SIZE 立即中止并返回 None。"""
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > MAX_ICS_SIZE:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def _aread_limited(response: httpx.Response) -> bytes | None:
    """异步版本：流式读取响应体，超过 MAX_ICS_SIZE 立即中止并返回 None。"""
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > MAX_ICS_SIZE:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


class IcsUrlProvider:
    """Download .ics content from a URL and parse events."""

    def __init__(self) -> None:
        self._ics_provider = IcsFileProvider()

    def fetch_events(self, *, url: str, **kwargs: object) -> list[CalendarEvent]:  # pragma: no cover
        """Download .ics from *url* and return parsed CalendarEvent list."""
        validation_error, hostname, ip = self._resolve_target(url)
        if validation_error:
            logger.info("ICS URL validation failed: %s", validation_error)
            return []

        try:
            with httpx.Client(timeout=DOWNLOAD_TIMEOUT, follow_redirects=False) as client:
                redirect_url = ""
                response = client.send(self._build_request(client, url, hostname=hostname, ip=ip), stream=True)
                try:
                    if response.status_code in _REDIRECT_STATUSES:
                        redirect_url = response.headers.get("location") or ""
                        if not redirect_url:
                            return []
                    else:
                        response.raise_for_status()
                        return self._parse_content(_read_limited(response))
                finally:
                    response.close()

                validation_error, hostname, ip = self._resolve_target(redirect_url)
                if validation_error:
                    logger.info("Redirect URL validation failed: %s", validation_error)
                    return []
                response = client.send(self._build_request(client, redirect_url, hostname=hostname, ip=ip), stream=True)
                try:
                    response.raise_for_status()
                    return self._parse_content(_read_limited(response))
                finally:
                    response.close()
        except httpx.HTTPError as exc:
            logger.info("ICS URL download failed: %s", exc)
            return []

    async def afetch_events(self, *, url: str, **kwargs: object) -> list[CalendarEvent]:  # pragma: no cover
        """异步版本。Download .ics from *url* and return parsed CalendarEvent list."""
        validation_error, hostname, ip = self._resolve_target(url)
        if validation_error:
            logger.info("ICS URL validation failed: %s", validation_error)
            return []

        try:
            async with httpx.AsyncClient(timeout=DOWNLOAD_TIMEOUT, follow_redirects=False) as client:
                redirect_url = ""
                response = await client.send(self._build_request(client, url, hostname=hostname, ip=ip), stream=True)
                try:
                    if response.status_code in _REDIRECT_STATUSES:
                        redirect_url = response.headers.get("location") or ""
                        if not redirect_url:
                            return []
                    else:
                        response.raise_for_status()
                        return self._parse_content(await _aread_limited(response))
                finally:
                    await response.aclose()

                validation_error, hostname, ip = self._resolve_target(redirect_url)
                if validation_error:
                    logger.info("Redirect URL validation failed: %s", validation_error)
                    return []
                response = await client.send(
                    self._build_request(client, redirect_url, hostname=hostname, ip=ip), stream=True
                )
                try:
                    response.raise_for_status()
                    return self._parse_content(await _aread_limited(response))
                finally:
                    await response.aclose()
        except httpx.HTTPError as exc:
            logger.info("ICS URL download failed: %s", exc)
            return []

    def _parse_content(self, content: bytes | None) -> list[CalendarEvent]:
        if content is None:
            logger.info("ICS URL content too large: exceeds %d bytes", MAX_ICS_SIZE)
            return []
        return self._ics_provider.fetch_events(ics_content=content)

    def _build_request(
        self, client: httpx.Client | httpx.AsyncClient, url: str, *, hostname: str, ip: str
    ) -> httpx.Request:
        """把请求钉在已校验的 IP 上，Host/SNI 仍用原主机名，避免连接时二次 DNS 解析。"""
        parsed = urlparse(url)
        ip_host = f"[{ip}]" if ":" in ip else ip
        port_suffix = f":{parsed.port}" if parsed.port else ""
        userinfo = ""
        if parsed.username:
            userinfo = parsed.username + (f":{parsed.password}" if parsed.password else "") + "@"
        pinned_url = parsed._replace(netloc=f"{userinfo}{ip_host}{port_suffix}").geturl()
        ascii_hostname = hostname.encode("idna").decode("ascii") if ":" not in hostname else hostname
        host_header = f"[{ascii_hostname}]" if ":" in ascii_hostname else ascii_hostname
        if parsed.port:
            host_header = f"{host_header}{port_suffix}"
        return client.build_request(
            "GET",
            pinned_url,
            headers={"Host": host_header},
            extensions={"sni_hostname": ascii_hostname},
        )

    def _validate_url(self, url: str) -> str:
        """Return an error message if the URL is invalid/unsafe, empty string if OK."""
        error, _, _ = self._resolve_target(url)
        return error

    def _resolve_target(self, url: str) -> tuple[str, str, str]:
        """校验 URL 并返回 (错误信息, 主机名, 已校验 IP)；错误非空时后两项为空串。"""
        try:
            parsed = urlparse(url)
        except Exception:
            return "URL 格式无效", "", ""

        if parsed.scheme != "https":
            return "仅支持 https 协议的 URL", "", ""

        hostname = parsed.hostname
        if not hostname:
            return "URL 缺少主机名", "", ""

        try:
            _ = parsed.port
        except ValueError:
            return "URL 格式无效", "", ""

        # ── 字面 IP：直接按内网/环回/保留判定（保持「内网地址」口径）──
        try:
            ip = ipaddress.ip_address(hostname)
        except ValueError:
            ip = None
        if ip is not None:
            # 与 fetch_url 共用同一非公网口径（B-INJ-06 同族）：NAT64 / IPv4-translated /
            # 组播 / CGNAT / 198.18 等只靠 is_private/is_reserved 会漏。
            if not is_public_ip(ip):
                return "不允许访问内网地址", "", ""
            return "", hostname, str(ip)

        # ── 域名：本地名单先行（localhost 保持「本地地址」口径）──
        # "0.0.0.0" 是 SSRF 拦截名单条目，并非 bind 地址
        blocked_hosts = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}  # nosec B104
        if hostname.lower() in blocked_hosts:
            return "不允许访问本地地址", "", ""

        # 安全审计（2026-10-19）：域名要做 DNS 解析后再校验——只拦字面 IP 时，
        # 一条 A 记录指向内网的公网域名即可绕过（DNS rebinding 到内网）
        try:
            infos = socket.getaddrinfo(hostname, None)
        except OSError:
            return "域名解析失败", "", ""
        resolved_ip = ""
        for info in infos:
            addr = info[4][0]
            try:
                resolved = ipaddress.ip_address(str(addr).split("%")[0])
            except ValueError:
                continue
            if not is_public_ip(resolved):
                return "不允许访问内网地址", "", ""
            if not resolved_ip:
                resolved_ip = str(resolved)
        if not resolved_ip:
            return "域名解析失败", "", ""
        return "", hostname, resolved_ip
