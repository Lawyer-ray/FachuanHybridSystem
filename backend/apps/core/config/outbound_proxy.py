"""出站代理健康闸门：声明的 loopback 代理没人监听时，自动退回直连。

## 为什么存在（2026-12-04 企业搜索 502 事故）

本机要在两个网络间切换：家里由 OpenWrt 路由器出网（不需要本地代理），律所需要
本机 Clash 监听 ``127.0.0.1:7897``。``backend/.env`` 里写死
``HTTPS_PROXY/HTTP_PROXY=http://127.0.0.1:7897``，由 ``settings.py`` 的
``load_dotenv()`` 注入 Django 进程——Clash 没开时那个端口没有监听，所有信任环境
代理的 httpx 客户端立刻 ``ConnectError: All connection attempts failed``，
一次「代理没开」放大成整站出站调用全挂。

## 怎么做

一个开关 + 一道健康闸门，**不需要按地点改 .env**：

* ``OUTBOUND_PROXY_MODE=auto``（默认）：读当前已设置的代理变量，只有当**每一个**
  配置的代理主机都是回环地址（127.0.0.1 / localhost / ::1 / 0.0.0.0）时才去探测
  端口。全部探测不通 → 摘掉全部代理变量（本次调用退回直连）；有一个通 → 原样保留。
* ``OUTBOUND_PROXY_MODE=off``：直接摘掉全部代理变量（用 VPN 但环境里残留代理时）。
* ``OUTBOUND_PROXY_MODE=on``：不碰环境（必须走代理的场景）。

非回环代理（公司局域网/网关）**永远不动**——静默丢弃企业代理比连不通更难排查。
探测过程中的任何解析/连接异常一律吞掉并保持原样（fail-safe：宁可维持现状，也不
在不确定的情况下改写用户的网络配置）。

## 约束

本模块在 ``settings.py`` 导入期运行（``load_dotenv()`` 之后），**禁止 import Django**，
只用标准库：此时 app registry 还不存在，任何模型/settings 依赖都会把启动打挂。
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

# httpx / requests / urllib 大小写两种写法都认，摘除时必须六个全覆盖，漏一个就仍然走代理
PROXY_ENV_KEYS: tuple[str, ...] = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)

MODE_ENV_KEY = "OUTBOUND_PROXY_MODE"
MODE_AUTO = "auto"
MODE_OFF = "off"
MODE_ON = "on"

# 只有这些主机允许「没人监听就摘掉」：非回环代理一律保留，绝不静默丢弃企业 LAN 代理
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})  # nosec B104 - 主机白名单，不是 bind 地址

# 探测预算：settings 导入期同步阻塞，0.2s 足以判定本机端口有无监听
DEFAULT_PROBE_TIMEOUT_S = 0.2

# 代理地址未写端口时按协议取默认端口（与 requests/urllib3 的约定一致）
_DEFAULT_PROXY_PORTS: dict[str, int] = {
    "http": 80,
    "https": 443,
    "socks": 1080,
    "socks4": 1080,
    "socks5": 1080,
    "socks5h": 1080,
}
_FALLBACK_PROXY_PORT = 80


@dataclass(frozen=True)
class ProxyPolicyReport:
    """一次代理闸门判定的结果。

    ``mode`` 是**生效**模式（未知取值按 ``auto`` 处理）；``applied`` 表示本次调用
    是否真的改动了进程环境（为 False 时调用方不必打日志）。

    ``reason`` 取值：

    * ``forced_on`` —— 强制开启，未改动
    * ``forced_off`` —— 强制关闭，摘除 ``dropped_keys``
    * ``no_proxy_configured`` —— 当前没有任何代理变量，无事可做
    * ``non_loopback`` —— 存在非回环代理，保持不动（企业 LAN 代理保护）
    * ``loopback_alive`` —— 回环代理有监听，保持不动
    * ``loopback_unreachable`` —— 回环代理全部探测不通，已摘除 ``dropped_keys``
    * ``probe_failed`` —— 解析/探测抛异常，已吞掉并保持不动（fail-safe）
    """

    mode: str
    applied: bool
    dropped_keys: tuple[str, ...]
    reason: str
    detail: str


def _parse_proxy_endpoint(raw_value: str) -> tuple[str, int] | None:
    """解析代理地址为 ``(host, port)``；空值返回 None，无法解析抛 ValueError。

    兼容 ``http://127.0.0.1:7897``、``socks5://127.0.0.1:7897``、
    ``127.0.0.1:7897``（无 scheme）、带 userinfo 的写法（账号密码在 @ 之前，这里用
    urlsplit 的 hostname 丢掉它们）、``[::1]:7897``（IPv6）。
    """
    value = (raw_value or "").strip()
    if not value:
        return None
    if "//" not in value:
        value = f"//{value}"
    parts = urlsplit(value)
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"代理地址解析不出主机：{raw_value!r}")
    try:
        port = parts.port
    except ValueError as exc:  # 端口不是数字（urlsplit 延迟到访问 .port 才校验）
        raise ValueError(f"代理地址端口非法：{raw_value!r}") from exc
    if port is None:
        port = _DEFAULT_PROXY_PORTS.get((parts.scheme or "").lower(), _FALLBACK_PROXY_PORT)
    return host, port


def _configured_proxy_endpoints() -> list[tuple[str, str, int]]:
    """按 ``PROXY_ENV_KEYS`` 顺序返回 ``(env_key, host, port)``，空值跳过。"""
    endpoints: list[tuple[str, str, int]] = []
    for key in PROXY_ENV_KEYS:
        endpoint = _parse_proxy_endpoint(os.environ.get(key, ""))
        if endpoint is None:
            continue
        endpoints.append((key, endpoint[0], endpoint[1]))
    return endpoints


def _is_port_listening(host: str, port: int, timeout_s: float) -> bool:
    """端口有监听返回 True；连接被拒/超时/解析失败一律视为「没人监听」。"""
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:  # ConnectionRefusedError / socket.timeout / gaierror
        return False


def _drop_proxy_env() -> tuple[str, ...]:
    """摘掉全部代理变量，返回实际摘掉的键（顺序同 ``PROXY_ENV_KEYS``）。"""
    dropped: list[str] = []
    for key in PROXY_ENV_KEYS:
        if os.environ.pop(key, None) is not None:
            dropped.append(key)
    return tuple(dropped)


def _resolve_mode() -> tuple[str, str]:
    """返回 ``(生效模式, 附加说明)``；未知取值按 auto 处理并在说明里点名。"""
    raw_mode = (os.environ.get(MODE_ENV_KEY) or "").strip().lower()
    if raw_mode in (MODE_AUTO, MODE_OFF, MODE_ON):
        return raw_mode, ""
    if not raw_mode:
        return MODE_AUTO, ""
    return MODE_AUTO, f"{MODE_ENV_KEY}={raw_mode!r} 不是 auto/off/on，按 auto 处理"


def _join_detail(*parts: str) -> str:
    return "；".join(part for part in parts if part)


def _report(
    mode: str,
    reason: str,
    detail: str,
    *,
    dropped_keys: tuple[str, ...] = (),
) -> ProxyPolicyReport:
    return ProxyPolicyReport(
        mode=mode,
        applied=bool(dropped_keys),
        dropped_keys=dropped_keys,
        reason=reason,
        detail=detail,
    )


def _apply_auto_policy(mode: str, mode_detail: str, probe_timeout_s: float) -> ProxyPolicyReport:
    try:
        endpoints = _configured_proxy_endpoints()
        if not endpoints:
            return _report(mode, "no_proxy_configured", _join_detail(mode_detail, "当前未设置任何代理变量"))

        non_loopback = [f"{key}={host}:{port}" for key, host, port in endpoints if host not in LOOPBACK_HOSTS]
        if non_loopback:
            return _report(
                mode,
                "non_loopback",
                _join_detail(mode_detail, f"存在非回环代理，保持不动：{', '.join(non_loopback)}"),
            )

        probed = list(dict.fromkeys((host, port) for _key, host, port in endpoints))
        alive = [(host, port) for host, port in probed if _is_port_listening(host, port, probe_timeout_s)]
        if alive:
            return _report(
                mode,
                "loopback_alive",
                _join_detail(mode_detail, f"回环代理 {alive[0][0]}:{alive[0][1]} 有监听，保持不动"),
            )

        probed_label = ", ".join(f"{host}:{port}" for host, port in probed)
        dropped = _drop_proxy_env()
        return _report(
            mode,
            "loopback_unreachable",
            _join_detail(
                mode_detail,
                f"回环代理全部不可连接（已探测 {probed_label}，超时 {probe_timeout_s}s），已摘除代理变量退回直连",
            ),
            dropped_keys=dropped,
        )
    except (OSError, ValueError, UnicodeError) as exc:
        # 探测期内的解析/连接失败必须吞掉（fail-safe：不确定就维持现状，不改写用户的网络配置）；
        # 真正意料之外的异常由调用方 settings.py 的兜底接住，启动不受影响。
        return _report(mode, "probe_failed", _join_detail(mode_detail, f"探测异常已忽略：{type(exc).__name__}: {exc}"))


def apply_outbound_proxy_policy(*, probe_timeout_s: float = DEFAULT_PROBE_TIMEOUT_S) -> ProxyPolicyReport:
    """按 ``OUTBOUND_PROXY_MODE`` 判定是否摘除进程内的代理环境变量。

    幂等：重复调用不会抛异常，也不会让环境在两次调用之间反复变化（第一次摘掉之后，
    第二次看到的就是「没有代理变量」）。
    """
    mode, mode_detail = _resolve_mode()
    if mode == MODE_ON:
        return _report(mode, "forced_on", mode_detail)
    if mode == MODE_OFF:
        return _report(mode, "forced_off", mode_detail, dropped_keys=_drop_proxy_env())
    return _apply_auto_policy(mode, mode_detail, probe_timeout_s)


def proxy_policy_summary(report: ProxyPolicyReport) -> str:
    """把报告压成一行日志文案（settings.py 在 ``report.applied`` 时用 warning 打出来）。"""
    head = f"出站代理闸门 mode={report.mode} reason={report.reason}"
    if report.dropped_keys:
        head = f"{head} 已摘除 {', '.join(report.dropped_keys)}"
    return _join_detail(head, report.detail)
