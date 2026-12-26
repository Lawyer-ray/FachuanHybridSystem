"""出站地址 SSRF 守卫（纯 stdlib，不依赖 Django）。

供 ``mcp_server.tools.web_search.fetch_url`` 与 reminders 的 ICS URL provider 共用：
解析主机名 → 校验**全部**解析地址 → 返回可钉在连接上的已校验 IP。

为什么不能只看 IPv4 私网/环回/保留三个布尔值（B-INJ-06 / D-BENCHMARK §2.7）：
Python ``ipaddress`` 对 NAT64 well-known prefix（``64:ff9b::/96``）、
IPv4-translated（``::ffff:0:0:0/96``）、组播（``224.0.0.0/4``）等仍可能给出
``is_global=True``，只靠单一属性会被绕过（LibreChat GHSA-j9fg-f7w5-xf6r 同款）。
这里采用「显式非公网网段表 + ``is_global`` 兜底 + 逐项显式布尔判定」三层口径。
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Sequence

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

#: 必须拒绝的非公网网段。显式列出是为了跨 Python 版本稳定，同时兼容
#: 只检查私有/环回/保留的历史口径；``is_global`` 再兜底没有列到的非公网段。
BLOCKED_NETS: tuple[IPNetwork, ...] = tuple(
    ipaddress.ip_network(net)
    for net in (
        # ── IPv4 ──
        "0.0.0.0/8",  # 未指定/本网络
        "10.0.0.0/8",
        "100.64.0.0/10",  # CGNAT 共享地址段
        "127.0.0.0/8",  # loopback
        "169.254.0.0/16",  # 链路本地/云元数据
        "172.16.0.0/12",
        "192.0.0.0/24",  # IETF 协议分配（192.0.0.9/10 虽标 global 仍按整段拒）
        "192.0.2.0/24",  # TEST-NET-1
        "192.88.99.0/24",  # 6to4 中继任播（已废弃）
        "192.168.0.0/16",
        "198.18.0.0/15",  # 基准测试/代理 TUN 常用段
        "198.51.100.0/24",  # TEST-NET-2
        "203.0.113.0/24",  # TEST-NET-3
        "224.0.0.0/4",  # 组播
        "240.0.0.0/4",  # 保留（含 255.255.255.255）
        # ── IPv6 ──
        "::/128",  # 未指定地址（连接等价本机）
        "::1/128",
        "::/96",  # IPv4-compatible IPv6（::7f00:1 = 127.0.0.1）
        "::ffff:0:0/96",  # IPv4-mapped IPv6（内嵌 IPv4 直连）
        "::ffff:0:0:0/96",  # IPv4-translated IPv6（::ffff:0:a00:1 = 10.0.0.1）
        "64:ff9b::/96",  # NAT64 well-known prefix（64:ff9b::7f00:1 = 127.0.0.1）
        "64:ff9b:1::/48",  # NAT64 local-use prefix
        "100::/64",  # discard-only
        "2001::/32",  # Teredo（内嵌 IPv4）
        "2001:2::/48",  # benchmarking
        "2001:10::/28",  # deprecated ORCHID
        "2001:20::/28",  # ORCHIDv2（非全局路由）
        "2001:db8::/32",  # 文档示例
        "2002::/16",  # 6to4（内嵌 IPv4）
        "3fff::/20",  # 文档示例（RFC 9637）
        "fc00::/7",
        "fe80::/10",
        "fec0::/10",  # 已废弃的 site-local
        "ff00::/8",  # 组播
    )
)


def _strip_host(host: str) -> str:
    raw = (host or "").strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    return raw


def parse_ip(value: str) -> IPAddress | None:
    """把字符串解析成 IP（容忍方括号与 IPv6 zone id）；不是 IP 返回 None。"""
    raw = _strip_host(value)
    if "%" in raw:
        raw = raw.split("%", 1)[0]
    try:
        return ipaddress.ip_address(raw)
    except ValueError:
        return None


def is_public_ip(value: str | IPAddress) -> bool:
    """该 IP 是否允许作为出站目标（显式非公网网段 + ``is_global`` + 逐项兜底）。"""
    addr = parse_ip(value) if isinstance(value, str) else value
    if addr is None:
        return False
    if any(addr in net for net in BLOCKED_NETS):
        return False
    if (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    ):
        return False
    return True


def resolve_host_ips(host: str) -> list[IPAddress]:
    """``socket.getaddrinfo`` → 去重后的 IP 列表；解析失败抛 OSError。"""
    infos = socket.getaddrinfo(_strip_host(host), None)
    seen: set[str] = set()
    addresses: list[IPAddress] = []
    for info in infos:
        raw = str(info[4][0])
        addr = parse_ip(raw)
        if addr is None:
            continue
        key = str(addr)
        if key in seen:
            continue
        seen.add(key)
        addresses.append(addr)
    return addresses


def select_pinned_ip(addresses: Sequence[IPAddress]) -> IPAddress:
    """从已校验地址里挑一个钉 IP 的连接目标：优先 IPv4（可达性更稳），否则首个 IPv6。"""
    for addr in addresses:
        if addr.version == 4:
            return addr
    return addresses[0]


def resolve_validated_ip(host: str) -> str | None:
    """解析 host 并校验**全部**地址；返回可钉的已校验 IP 字符串，失败/非公网返回 None。

    ``host`` 可以是字面 IP 或域名。域名的任一 A/AAAA 记录落在非公网段即整体拒绝
    （防 round-robin 夹带内网地址）；DNS 异常/空结果统一 fail-closed 返回 None。
    """
    normalized = _strip_host(host)
    if not normalized:
        return None
    literal = parse_ip(normalized)
    if literal is not None:
        return str(literal) if is_public_ip(literal) else None
    try:
        addresses = resolve_host_ips(normalized)
    except OSError:
        return None
    if not addresses:
        return None
    if any(not is_public_ip(addr) for addr in addresses):
        return None
    return str(select_pinned_ip(addresses))
