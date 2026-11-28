"""中央 Key Broker 的进程级探活兜底（CLOSED / OPEN / HALF_OPEN 熔断）。

## 要修的真实缺陷

:mod:`apps.core.llm.broker` 是中央 Key Broker（默认 ``127.0.0.1:8012``）。三个
调用点（``agent/backends/gateway_cache.py``、``agent/pi/model_config.py``、
``agent/backends/dsh_config.py``）原来只要 ``FACHUAN_KEY_BROKER_URL`` 非空就把
Agent 的 ``base_url`` 改指 Broker，**没有探活、没有回退**：Broker 一挂（或配了
URL 但服务没起——``deploy/env/prod.env`` 就是这样 export 的），所有 Agent 对话
直接失败，launchd 的 KeepAlive 只能事后拉起。

## 红线一：进程级唯一答案，绝不按请求随机分流

同一进程里若 A 请求走 Broker、B 请求回落直连，两条路径会**同时**打网关；直连
那份用的是进程内计数 ``max(1, concurrency_per_key // N)``，等于把「3 × N 顶穿
网关」的老 bug 请回来。所以决策收敛到 :func:`effective_broker_url` 一个函数，
三个调用点只调它、不再直接调 ``broker_url()``：状态在模块级、``_lock`` 保护、
TTL 窗口内复用同一结论，因此「同一进程同一时刻只有一个答案」是结构上成立的，
而不是靠调用方自觉。

## 红线二：探活必须便宜 —— 短超时 + TTL 缓存

一次 TCP 连接（不依赖服务端 body 形状，比 HTTP 请求少一个 RTT），默认超时
0.3 秒，且**每个 TTL 窗口（默认 5 秒）最多真探一次**；窗口内直接复用上次结论，
绝不每个请求都探。探活本身在锁外执行（用 ``_Health.probing`` 占位），任何线程
都不会因为「别的线程正在探」而被卡住。

## 红线三：绝不抛异常，只影响「走不走 Broker」

:func:`probe_broker` 只捕获 ``OSError`` / ``ValueError`` 并返回 ``False``；
URL 解不出合法的 host:port 也算不健康。未配置 ``FACHUAN_KEY_BROKER_URL`` 时
:func:`effective_broker_url` 直接返回 ``""``，**一次 socket 都不开**。

## 状态机

| 状态 | 何时 | 本进程的行为 |
|:-|:-|:-|
| ``CLOSED`` | 初始 / 探活成功 / 失败次数未达阈值 | 走 Broker。每个 TTL 窗口真探一次；连续失败达阈值 → ``OPEN`` |
| ``OPEN`` | 连续探活失败达阈值 | 回落直连，**完全不探活**，持续 ``COOLDOWN`` 秒 |
| ``HALF_OPEN`` | 冷却到期 | 只允许一次探活：成功回 ``CLOSED``，失败立即重新 ``OPEN`` |

「未达阈值时仍走 Broker」是刻意的（与 :class:`apps.core.llm.circuit_breaker.CircuitBreaker`
同口径）：CLOSED 的语义就是「电路闭合、流量照走」，探活结论只用于**累计**连续
失败；真正改变路由的是 ``OPEN``。代价是 Broker 挂掉后本进程会再失败
``FAIL_THRESHOLD`` 个探活窗口（默认约 5 秒），换来的是绝不会在同一个 TTL 窗口
里出现「一半走 Broker、一半走直连」。

状态切换各打一条 WARNING（含 ``host:port``、原因、持续时长）；TTL 窗口内的正常
探活**不打日志**——否则一次 Broker 故障会在日志里刷出满屏，把「不许每个请求打
一条」变成空话。

## 配置（都不许填出「等于不熔断」的值，所以一律夹取）

- ``FACHUAN_KEY_BROKER_PROBE_TTL``：探活间隔秒数，默认 5，夹 0.5..60
- ``FACHUAN_KEY_BROKER_FAIL_THRESHOLD``：连续失败阈值，默认 2，夹 1..10
- ``FACHUAN_KEY_BROKER_COOLDOWN_SECONDS``：熔断时长秒数，默认 30，夹 1..600

## 边界

模块 import 时不做任何 I/O、不 import Django 模型；``broker_url()`` 在函数内
延迟 import，因此本模块自身只依赖 stdlib（``socket`` / ``threading`` / ``time``
/ ``os`` / ``logging``）。
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

PROBE_TTL_ENV = "FACHUAN_KEY_BROKER_PROBE_TTL"
FAIL_THRESHOLD_ENV = "FACHUAN_KEY_BROKER_FAIL_THRESHOLD"
COOLDOWN_ENV = "FACHUAN_KEY_BROKER_COOLDOWN_SECONDS"

DEFAULT_PROBE_TTL_SECONDS = 5.0
DEFAULT_FAIL_THRESHOLD = 2
DEFAULT_COOLDOWN_SECONDS = 30.0

#: 单次探活超时（秒）。它挡在「要不要走 Broker」这一步上，必须远小于网关请求
#: 超时：宁可把一次探活判成失败（回落直连），也不能让请求线程陪着等。
DEFAULT_PROBE_TIMEOUT_SECONDS = 0.3

#: 环境变量夹取区间。下限防「配成 0 等于不熔断」，上限防「配太大等于再也不探」。
TTL_RANGE = (0.5, 60.0)
THRESHOLD_RANGE = (1, 10)
COOLDOWN_RANGE = (1.0, 600.0)

_State = Literal["closed", "open", "half_open"]
_Action = Literal["route", "direct", "probe"]

_STATE_CLOSED: _State = "closed"
_STATE_OPEN: _State = "open"
_STATE_HALF_OPEN: _State = "half_open"

_ACTION_ROUTE: _Action = "route"
_ACTION_DIRECT: _Action = "direct"
_ACTION_PROBE: _Action = "probe"


@dataclass
class _Health:
    """熔断状态机的全部可变量（只在 :data:`_lock` 内读写）。"""

    state: _State = _STATE_CLOSED
    #: 连续探活失败次数（成功一次即清零）。
    failures: int = 0
    #: 上次真探的时刻（:func:`_now` 的读法；``0`` = 从未探过）。
    probed_at: float = 0.0
    #: ``OPEN`` 的到期时刻，到点即转入 ``HALF_OPEN``。
    reopen_at: float = 0.0
    #: 是否有线程正在锁外探活（避免并发请求各探一次）。
    probing: bool = False


_lock = threading.Lock()
_health = _Health()


def _now() -> float:
    """时钟收口点。

    TTL 与冷却都是时间敏感的语义，测试必须能拨表（靠 ``sleep`` 验状态机既慢又
    不稳），所以时间读法集中到这一个可替换的函数上。
    """
    return time.monotonic()


def _env_float(name: str, default: float, low: float, high: float) -> float:
    """读一个浮点环境变量并夹到 ``[low, high]``；缺失或非法时取 ``default``。"""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        # 不用 warning：本函数每 TTL 窗口都会被读到，配错一个变量会变成日志刷屏。
        logger.debug("环境变量 %s=%r 不是数字，按默认值 %s 处理", name, raw, default)
        return default
    return min(max(value, low), high)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    """读一个整数环境变量并夹到 ``[low, high]``；缺失或非法时取 ``default``。"""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(float(raw))
    except ValueError:
        logger.debug("环境变量 %s=%r 不是整数，按默认值 %s 处理", name, raw, default)
        return default
    return min(max(value, low), high)


def _configured_url() -> str:
    """当前配置的 Broker 地址（权威来源是 :func:`apps.core.llm.broker.broker_url`）。

    延迟 import：``broker`` 会连带拉起 httpx / KeyPool / Redis 租约，而本模块被
    ``Agent`` 三个调用点在热路径上引用；env 名与 ``.rstrip("/")`` 归一化只该有
    一份实现，所以这里不复制环境变量名、也不自己拼地址。
    """
    from apps.core.llm.broker import broker_url

    return broker_url()


def _parse_endpoint(url: str) -> tuple[str, int] | None:
    """``url`` → ``(host, port)``；解不出合法 host:port 时返回 ``None``（视为不健康）。"""
    raw = (url or "").strip()
    if not raw:
        return None
    # 允许只写 ``host:port``（运维手填的常见形态）：没有 ``//`` 时 urlsplit 会把
    # 整串当成 path，host:port 就丢了，探活会「永远失败」而没人知道为什么。
    parts = urlsplit(raw if "//" in raw else f"//{raw}")
    host = (parts.hostname or "").strip()
    if not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    # URL 里没写端口时按 scheme 取默认口（Broker 通常显式给 8012，这里只是兜底）。
    return host, port if port is not None else (443 if parts.scheme == "https" else 80)


def _endpoint_label(url: str) -> str:
    """日志里用的 ``host:port``（**provider 无关**，不带路径、不带 token）。"""
    endpoint = _parse_endpoint(url)
    if endpoint is None:
        return url or "<未配置>"
    return f"{endpoint[0]}:{endpoint[1]}"


def probe_broker(*, url: str = "", timeout: float | None = None) -> bool:
    """对 Broker 的 host:port 做一次 TCP 连接探活；**任何失败都返回 ``False``，绝不抛异常**。

    Args:
        url: 要探的地址；空则用当前配置的 ``FACHUAN_KEY_BROKER_URL``。
        timeout: 单次连接超时（秒）；``None`` 取 :data:`DEFAULT_PROBE_TIMEOUT_SECONDS`。

    Returns:
        ``True`` = 端口可连；``False`` = 连不上 / 超时 / DNS 失败 / URL 解不出 host:port。

    探的是 ``/healthz`` 所在的 **host:port** 而不是该路径本身：一个 TCP 连接就够
    回答「服务在不在」，真发 HTTP 要多一个 RTT，还要依赖服务端 body 形状。
    """
    endpoint = _parse_endpoint(url or _configured_url())
    if endpoint is None:
        return False
    wait = DEFAULT_PROBE_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        connection = socket.create_connection(endpoint, wait)
    except (OSError, ValueError):
        # OSError 覆盖 ConnectionRefused / 超时 / DNS / 网络不可达；ValueError 来自
        # 非法超时值。探活只回答「走不走 Broker」，失败绝不能把对话搞挂。
        return False
    try:
        connection.close()
    except OSError:
        logger.debug("关闭 Key Broker 探活连接失败（忽略）", exc_info=True)
    return True


def _plan_locked(url: str) -> _Action:
    """锁内决策：读时钟、改状态，**不做任何 I/O**（探活在锁外做）。"""
    now = _now()
    health = _health
    if health.state == _STATE_OPEN:
        if now < health.reopen_at:
            return _ACTION_DIRECT
        health.state = _STATE_HALF_OPEN
        logger.warning(
            "中央 Key Broker %s 熔断冷却到期（%.0f 秒），进入 HALF_OPEN：下一次调用探活一次决定是否恢复",
            _endpoint_label(url),
            _env_float(COOLDOWN_ENV, DEFAULT_COOLDOWN_SECONDS, *COOLDOWN_RANGE),
        )
    if health.state == _STATE_HALF_OPEN:
        if health.probing:
            # 半开期只允许一次探活；其余并发请求按「熔断中」处理（走直连）。
            return _ACTION_DIRECT
        health.probing = True
        return _ACTION_PROBE
    ttl = _env_float(PROBE_TTL_ENV, DEFAULT_PROBE_TTL_SECONDS, *TTL_RANGE)
    if health.probing or (health.probed_at > 0 and now - health.probed_at < ttl):
        # TTL 窗口内复用上次结论：CLOSED 的语义是「流量照走」，所以这里恒为 route。
        return _ACTION_ROUTE
    health.probing = True
    return _ACTION_PROBE


def _record_probe(healthy: bool, url: str) -> bool:
    """把一次真探活的结果落进状态机，返回「本轮是否走 Broker」。"""
    with _lock:
        health = _health
        health.probing = False
        health.probed_at = _now()
        if healthy:
            health.failures = 0
            health.reopen_at = 0.0
            if health.state != _STATE_CLOSED:
                health.state = _STATE_CLOSED
                logger.warning("中央 Key Broker %s 探活恢复：本进程恢复经 Broker 路由", _endpoint_label(url))
            return True
        health.failures += 1
        threshold = _env_int(FAIL_THRESHOLD_ENV, DEFAULT_FAIL_THRESHOLD, *THRESHOLD_RANGE)
        if health.state != _STATE_HALF_OPEN and health.failures < threshold:
            # 未达阈值：不改路由（见模块 docstring「状态机」）。
            return True
        cooldown = _env_float(COOLDOWN_ENV, DEFAULT_COOLDOWN_SECONDS, *COOLDOWN_RANGE)
        reason = (
            "HALF_OPEN 试探失败"
            if health.state == _STATE_HALF_OPEN
            else f"连续 {health.failures} 次探活失败（阈值 {threshold}）"
        )
        health.failures = 0
        health.state = _STATE_OPEN
        health.reopen_at = health.probed_at + cooldown
        logger.warning(
            "中央 Key Broker %s %s，熔断 %.0f 秒：本进程 Agent 回落到直连（期间不再探活）",
            _endpoint_label(url),
            reason,
            cooldown,
        )
        return False


def _route_via_broker(url: str) -> bool:
    """本进程此刻是否该把流量发给 Broker（同一时刻只有一个答案）。"""
    with _lock:
        action = _plan_locked(url)
    if action == _ACTION_ROUTE:
        return True
    if action == _ACTION_DIRECT:
        return False
    return _record_probe(probe_broker(url=url), url)


def effective_broker_url() -> str:
    """本进程此刻应该用的 Broker 地址；``""`` = 回落到直连。

    **这是三个调用点唯一该用的判定入口**（``gateway_cache.resolve_gateway_target``
    / ``pi.model_config.build_models_json`` / ``dsh_config.build_config``）。拿到空串
    就走「今天没配 Broker」的那条路（``_next_key`` 轮转 / 调用方传入的 api_key），
    不要自己再判一次 ``broker_url()``——那会让同一进程里出现两个答案。
    """
    url = _configured_url()
    if not url:
        return ""
    return url if _route_via_broker(url) else ""


def reset_health_state() -> None:
    """把熔断状态复位成初始（**仅测试隔离用**，生产代码不应调用）。"""
    with _lock:
        _health.state = _STATE_CLOSED
        _health.failures = 0
        _health.probed_at = 0.0
        _health.reopen_at = 0.0
        _health.probing = False


__all__ = ["effective_broker_url", "probe_broker", "reset_health_state"]
