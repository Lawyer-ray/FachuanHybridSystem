"""出站 HTTP 安全下载/抓取公共层（SSRF 守卫 + 钉 IP + 手动重定向 + 字节上限）。

地址判定口径全部复用 ``apps.core.utils.outbound_guard``（``resolve_validated_ip`` /
``is_public_ip`` / ``resolve_host_ips`` / ``select_pinned_ip`` / ``parse_ip``），
不另造一套网段表；``outbound_guard`` 继续保持纯 stdlib，本模块只提供依赖 httpx
的请求/下载层。

给两类调用方共用（B-INJ-07 / B-INJ-08）：

- OnlyOffice 保存回调下载（``apps.onlyoffice.services.callback_service``）：
  目标必须在管理员配置的 DS 主机/端口白名单内；白名单主机（管理员显式配置的
  DS 地址或内网容器名）允许解析到内网/环回地址，但仍解析并钉 IP；
- 云解析结果下载（MinerU ``_download_result_zip`` / Textin ``_download_result_json``）：
  只允许 https + 全部解析地址为公网 IP（与 fetch_url 同口径），并钉 IP 消除
  DNS rebinding TOCTOU。

统一约束：只发 GET；拒绝 userinfo；``follow_redirects=False`` 手动逐跳、每跳重新
校验并重新钉 IP；流式读取并强制字节上限（Content-Length 预检 + 实读累计双保险）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from apps.core.utils import outbound_guard

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_PORTS = {"http": 80, "https": 443}


class OutboundGuardError(ValueError):
    """出站目标未通过安全守卫（或下载超限/重定向违规）。"""


class OutboundURLBlocked(OutboundGuardError):
    """目标的协议、主机、解析地址或重定向跳不被允许。"""


class OutboundPayloadTooLarge(OutboundGuardError):
    """响应体超过调用方给定的字节上限。"""


class OutboundTooManyRedirects(OutboundGuardError):
    """重定向跳数超过上限。"""


@dataclass(frozen=True)
class ValidatedTarget:
    """已通过校验、可直接钉 IP 请求的目标。"""

    url: httpx.URL
    host: str
    pinned_ip: str


def effective_port(url: httpx.URL) -> int:
    """URL 的有效端口（缺省按 scheme 补 80/443；未知 scheme 返回 0）。"""
    if url.port is not None:
        return url.port
    return _DEFAULT_PORTS.get(url.scheme, 0)


def parse_outbound_url(url: str, *, schemes: Sequence[str]) -> httpx.URL:
    """解析 URL 并做与地址无关的基础校验：scheme 白名单、无 userinfo、有主机名。

    Raises:
        OutboundURLBlocked: 非法 URL / 不允许的 scheme / 带 userinfo / 缺少主机名。
    """
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise OutboundURLBlocked(f"URL 不合法: {exc}") from exc
    if parsed.scheme not in schemes:
        allowed = "/".join(schemes)
        raise OutboundURLBlocked(f"仅允许 {allowed} 协议: {parsed.scheme or '空'}")
    if parsed.userinfo:
        raise OutboundURLBlocked("URL 不得携带用户名/密码")
    if not parsed.host:
        raise OutboundURLBlocked("URL 缺少主机名")
    return parsed


def resolve_pinned_host(host: str, *, require_public: bool = True) -> str:
    """解析主机并返回可钉在连接上的 IP；失败或不合规抛 ``OutboundURLBlocked``。

    ``require_public=True``：委托 ``outbound_guard.resolve_validated_ip``（字面 IP 与
    全部 A/AAAA 记录都必须通过 ``is_public_ip``，任一非公网/解析失败即拒绝）。
    ``require_public=False``：仅供调用方已按显式主机白名单确认过的目标（如管理员
    配置的 OnlyOffice DS 内网主机）使用——仍必须解析成功并钉住其中一个地址，
    不允许「解析失败就放行连接让 httpx 自己再解析」。
    """
    normalized = (host or "").strip()
    if require_public:
        pinned = outbound_guard.resolve_validated_ip(normalized)
        if pinned is None:
            raise OutboundURLBlocked(f"目标主机不是可出站公网地址（内网/保留地址或解析失败），已拒绝: {normalized}")
        return pinned
    literal = outbound_guard.parse_ip(normalized)
    if literal is not None:
        return str(literal)
    try:
        addresses = outbound_guard.resolve_host_ips(normalized)
    except OSError as exc:
        raise OutboundURLBlocked(f"主机名解析失败: {normalized}") from exc
    if not addresses:
        raise OutboundURLBlocked(f"主机名没有解析结果: {normalized}")
    return str(outbound_guard.select_pinned_ip(addresses))


def _host_allowed(host: str, allowed_hosts: Sequence[str]) -> bool:
    """主机是否命中可选域名白名单。

    条目大小写不敏感：``cdn.example.com`` 精确匹配；``*.example.com`` 匹配
    ``example.com`` 及任意子域（``a.b.example.com``）。
    """
    normalized = (host or "").lower().rstrip(".")
    for entry in allowed_hosts:
        pattern = (entry or "").strip().lower().rstrip(".")
        if not pattern:
            continue
        if pattern.startswith("*."):
            suffix = pattern[1:]  # ".example.com"
            if normalized == pattern[2:] or normalized.endswith(suffix):
                return True
        elif normalized == pattern:
            return True
    return False


def validate_public_target(
    url: str,
    *,
    schemes: Sequence[str] = ("https",),
    allowed_hosts: Sequence[str] = (),
) -> ValidatedTarget:
    """校验为「scheme 白名单 + 可选域名白名单 + 全部解析地址公网」的目标，返回钉 IP 信息。

    ``allowed_hosts`` 非空时在公网 IP 校验之上再加一层「只允许已知域名」；两者是
    与的关系（白名单不会豁免公网 IP 校验）。
    """
    parsed = parse_outbound_url(url, schemes=schemes)
    if allowed_hosts and not _host_allowed(parsed.host, allowed_hosts):
        raise OutboundURLBlocked(f"目标主机不在允许的域名白名单内，已拒绝: {parsed.host}")
    pinned_ip = resolve_pinned_host(parsed.host, require_public=True)
    return ValidatedTarget(url=parsed, host=parsed.host, pinned_ip=pinned_ip)


def pinned_request_parts(url: httpx.URL, pinned_ip: str) -> tuple[httpx.URL, dict[str, str], dict[str, Any]]:
    """把请求钉在已校验 IP：URL 主机换成 IP，Host 头与 TLS SNI 仍保留原主机名。

    校验与连接之间不再二次解析 DNS（消除 DNS rebinding TOCTOU）：httpx 直接连
    ``pinned_ip``，证书校验与 HTTP Host 语义仍按原域名。仅 https 才带
    ``sni_hostname`` 扩展（明文 http 没有 TLS 握手）。
    """
    pinned = url.copy_with(host=pinned_ip)
    extra_headers = {"Host": url.netloc.decode("ascii")}
    extensions: dict[str, Any] = {}
    if url.scheme == "https":
        raw_host = url.raw_host.decode("ascii")
        if raw_host:
            extensions["sni_hostname"] = raw_host
    return pinned, extra_headers, extensions


TargetValidator = Callable[[str], ValidatedTarget]


@contextmanager
def open_validated_stream(
    client: httpx.Client,
    url: str,
    *,
    validate: TargetValidator,
    max_redirects: int = 5,
    headers: Mapping[str, str] | None = None,
    timeout: Any = None,
) -> Iterator[tuple[ValidatedTarget, httpx.Response]]:
    """手动逐跳跟随重定向并打开流式响应，每跳都重新校验 + 钉 IP。

    重定向响应不读 body（状态码/headers 立即可用），3xx 的 Location 作为下一跳
    交给 ``validate`` 重新过检；非 2xx（``raise_for_status``）抛 httpx 异常。
    """
    current = validate(url)
    for _hop in range(max_redirects + 1):
        pinned_url, extra_headers, extensions = pinned_request_parts(current.url, current.pinned_ip)
        request_headers = {**(headers or {}), **extra_headers}
        stream_kwargs: dict[str, Any] = {
            "headers": request_headers,
            "follow_redirects": False,
            "extensions": extensions,
        }
        if timeout is not None:
            stream_kwargs["timeout"] = timeout
        with client.stream("GET", pinned_url, **stream_kwargs) as response:
            if response.status_code in _REDIRECT_STATUSES:
                location = response.headers.get("location") or ""
                if not location:
                    raise OutboundURLBlocked("重定向响应缺少 Location 头")
                try:
                    next_url = str(current.url.join(location))
                except httpx.InvalidURL as exc:
                    raise OutboundURLBlocked(f"重定向目标 URL 不合法: {exc}") from exc
                current = validate(next_url)
                continue
            response.raise_for_status()
            yield current, response
            return
    raise OutboundTooManyRedirects(f"重定向超过 {max_redirects} 跳，已停止跟随")


def _declared_content_length(headers: httpx.Headers) -> int | None:
    """读取 Content-Length；缺失或非纯数字（含单测替身）返回 None。"""
    raw = headers.get("content-length")
    if isinstance(raw, str):
        text = raw.strip()
        if text.isdigit():
            return int(text)
    return None


def _check_declared_length(headers: httpx.Headers, max_bytes: int) -> None:
    """Content-Length 预检：声明超限时一个字节都不下载。"""
    declared = _declared_content_length(headers)
    if declared is not None and declared > max_bytes:
        raise OutboundPayloadTooLarge(f"响应 Content-Length {declared} 字节超过上限 {max_bytes} 字节，已拒绝下载")


def download_bytes(
    client: httpx.Client,
    url: str,
    *,
    validate: TargetValidator,
    max_bytes: int,
    max_redirects: int = 5,
    headers: Mapping[str, str] | None = None,
    timeout: Any = None,
    chunk_size: int = 65536,
) -> tuple[str, httpx.Headers, bytes]:
    """安全下载到内存（仅用于有明确上限的小文件，如 OnlyOffice 保存产物）。

    Returns:
        ``(final_url, headers, body)``；超限抛 ``OutboundPayloadTooLarge``。
    """
    with open_validated_stream(
        client,
        url,
        validate=validate,
        max_redirects=max_redirects,
        headers=headers,
        timeout=timeout,
    ) as (target, response):
        _check_declared_length(response.headers, max_bytes)
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes(chunk_size):
            total += len(chunk)
            if total > max_bytes:
                raise OutboundPayloadTooLarge(f"响应体超过上限 {max_bytes} 字节，已中止下载")
            chunks.append(chunk)
        return str(target.url), response.headers, b"".join(chunks)


def download_to_path(
    client: httpx.Client,
    url: str,
    destination: str | Path,
    *,
    validate: TargetValidator,
    max_bytes: int,
    max_redirects: int = 5,
    headers: Mapping[str, str] | None = None,
    timeout: Any = None,
    chunk_size: int = 65536,
) -> str:
    """安全流式下载到 ``destination``；超限或中途失败会清理半截文件。

    Returns:
        最终生效的 URL（重定向后的最后一跳）。
    """
    dest = Path(destination)
    with open_validated_stream(
        client,
        url,
        validate=validate,
        max_redirects=max_redirects,
        headers=headers,
        timeout=timeout,
    ) as (target, response):
        _check_declared_length(response.headers, max_bytes)
        total = 0
        try:
            with open(dest, "wb") as handle:
                for chunk in response.iter_bytes(chunk_size):
                    total += len(chunk)
                    if total > max_bytes:
                        raise OutboundPayloadTooLarge(f"响应体超过上限 {max_bytes} 字节，已中止下载")
                    handle.write(chunk)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return str(target.url)


__all__ = [
    "OutboundGuardError",
    "OutboundPayloadTooLarge",
    "OutboundTooManyRedirects",
    "OutboundURLBlocked",
    "TargetValidator",
    "ValidatedTarget",
    "download_bytes",
    "download_to_path",
    "effective_port",
    "open_validated_stream",
    "parse_outbound_url",
    "pinned_request_parts",
    "resolve_pinned_host",
    "validate_public_target",
]
