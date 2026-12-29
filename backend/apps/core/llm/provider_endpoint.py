"""本地/内网免鉴权 AI 平台的端点判定与占位 Key。

## 为什么需要它

``LLMProvider.api_keys`` 为空有三种可能：管理员还没填、云端平台漏填、或本地/内网
免鉴权服务（Ollama / llama.cpp / vLLM / LM Studio）。前两种必须判为「平台不可用」
（``resolve_gateway_target`` 返回 ``None``）；第三种按 magpie ``keyOptional`` 的同口径
放行，并由各通道用占位 Key 避免 SDK 在空 Key 上直接抛 ``Missing credentials``。

判定只看 ``base_url`` 的主机名（**不做 DNS 解析**，避免每次读配置触发网络 I/O）：
loopback / 私网 IP / link-local / CGNAT(100.64/10) / ``.local`` / ``localhost``。
公网地址即使没填 Key 也不放行——那会把漏填 Key 的云平台误当本地服务。
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

#: 免鉴权平台在必须非空 Key 的通道（pi models.json、dsh env、子进程代理）使用的占位符。
#:
#: 不是真实凭据；``openai_compatible`` 与 ``pydantic_ai_gateway`` 会显式省略
#: ``Authorization`` 头，不把占位符发给任何上游。
KEYLESS_API_KEY = "fachuan-no-key"  # pragma: allowlist secret

#: 100.64.0.0/10（Tailscale 等 CGNAT 地址，Python 的 ``is_private`` 不覆盖它）。
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
#: RFC 5737 文档保留网段（TEST-NET-1/2/3）：Python 判 is_private=True，但不是真实私网。
_DOCUMENTATION_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
)


def _clean_host(host: str) -> str:
    value = (host or "").strip().lower().rstrip(".")
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value


def is_local_or_private_url(base_url: str) -> bool:
    """``base_url`` 的主机是否本机/私网（因此允许免 Key）；非法/空 URL 返回 ``False``。"""
    parts = urlsplit((base_url or "").strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return False
    host = _clean_host(parts.hostname or "")
    if not host:
        return False
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    # 文档保留地址（TEST-NET-1/2/3，RFC 5737）在 Python 里 is_private=True；它们不指向
    # 任何真实内网服务，应按「非本机/非私网」处理，避免被当成可信内网地址绕过明文 HTTP 检查。
    if any(ip in network for network in _DOCUMENTATION_NETWORKS):
        return False
    return bool(
        ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified or (ip.version == 4 and ip in _CGNAT)
    )


def api_key_is_placeholder(api_key: str) -> bool:
    """该 Key 是否为空或免鉴权占位符（发送请求时应省略 Authorization 头）。"""
    key = (api_key or "").strip()
    return not key or key == KEYLESS_API_KEY


def is_keyless_provider(base_url: str, api_keys: object) -> bool:
    """``base_url`` 指向本机/内网且没有任何 Key 的平台：允许免鉴权使用。

    公网平台没 Key 仍判不可用（漏填 Key 必须报错，不能静默打匿名请求）。
    """
    return not api_keys and is_local_or_private_url(base_url)


__all__ = [
    "KEYLESS_API_KEY",
    "api_key_is_placeholder",
    "is_keyless_provider",
    "is_local_or_private_url",
]
