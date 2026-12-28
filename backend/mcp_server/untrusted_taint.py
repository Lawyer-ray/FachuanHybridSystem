"""会话级「已读取过外部内容」标记（B-INJ-11 遗留：读外部内容后写工具强制审批）。

## 为什么需要

B-INJ-11 第一轮把 ``fetch_url`` / ``web_search`` / 收件箱 / 法院短信 / 附件正文**
包上 ``content_policy`` + 每次随机 nonce 包裹 —— 那是软约束（模型是否遵守取决于
系统提示）。剩下的硬缺口是**同一会话里「先读后写」**：被提示注入的外部正文诱导
模型在后续调写工具（``create_case_log`` / ``update_case`` 等 MEDIUM，原先静默
执行）把注入内容落成业务数据。

本模块只记「该会话最近读过外部内容」这一事实（**只记布尔标记，不记内容**），
由 :mod:`mcp_server.tool_approval_gate` 在后续工具调用前查：命中则把 MEDIUM 写
工具升级为人工审批（HIGH/CRITICAL 本来就拦）。不在本模块做任何 IO。

## 作用域（为什么带 user_id）

键优先用「验签用户 + 会话头」组合 ``u:{user_id}:s:{session}``：

- 会话头（``X-Fachuan-Session``）是调用方自报的，但**模型改不了 HTTP 头**
  （只有 agent 进程按启动时的 env 设）；带上验签 user_id 后，A 拿 B 的会话 UUID
  也只会写到 ``u:A:s:B``，污染不了 B 自己的 ``u:B:s:B``。
- 无 user_id 时退到 ``s:{session}`` / ``r:{run}`` / ``stdio``（stdio 单进程兜底）。

## 存储与边界（已知限制）

**只存进程内 dict**（``_LOCAL_TAINT``，带单调时钟 TTL）：

- 共享 MCP 是**单进程**（:8011，全部律师共用），进程内判定即全局真相，零 IO，
  不会把同步 Redis 读塞进 MCP 事件循环；
- 多 worker / 蓝绿切换时各进程独立，切换后旧标记丢失（下一次外部读取会重新置位；
  攻击者无法触发切换）；
- TTL :data:`UNTRUSTED_TAINT_TTL_SECONDS`（30 分钟）：覆盖「读 → 模型思考 →
  调写工具」的正常间隔，又不至于无限期挂账。
"""

from __future__ import annotations

import threading
import time

#: 标记键前缀（仅用于可读性与日志，不落任何存储）。
TAINT_KEY_PREFIX = "agent:untrusted:read:"
#: 标记存活时间：30 分钟（一次外部读取的影响窗口）。
UNTRUSTED_TAINT_TTL_SECONDS = 1800
#: 进程内 dict 的清理阈值（超过它时顺手清过期，避免只增不减）。
_LOCAL_PRUNE_THRESHOLD = 4096

#: ``key -> 过期时间戳（monotonic）``。
_LOCAL_TAINT: dict[str, float] = {}
#: 门闩 **CS**：键读写在事件循环线程，清理可能在别的线程；成本可忽略。
_LOCK = threading.Lock()


def taint_scope(*, session_id: str = "", user_id: int | None = None, run_id: str = "") -> str:
    """标记的作用域键（不含前缀）。调用方负责只传当前请求的标识。

    优先级：``(user_id, session_id)`` → ``session_id`` → ``user_id`` → ``run_id``
    → ``stdio``。带验签 user_id 的目的是防跨用户污染（见模块 docstring）。
    """
    clean_session = (session_id or "").strip()
    clean_run = (run_id or "").strip()
    if user_id is not None and clean_session:
        return f"u:{int(user_id)}:s:{clean_session}"
    if clean_session:
        return f"s:{clean_session}"
    if user_id is not None:
        return f"u:{int(user_id)}"
    if clean_run:
        return f"r:{clean_run}"
    return "stdio"


def taint_key(scope: str) -> str:
    return f"{TAINT_KEY_PREFIX}{scope}"


def _prune_locked(now: float) -> None:
    if len(_LOCAL_TAINT) < _LOCAL_PRUNE_THRESHOLD:
        return
    expired = [key for key, deadline in _LOCAL_TAINT.items() if deadline <= now]
    for key in expired:
        _LOCAL_TAINT.pop(key, None)


def mark_untrusted_read(*, scope: str) -> None:
    """标记该作用域已读取过外部内容（重置 TTL）。"""
    now = time.monotonic()
    with _LOCK:
        _prune_locked(now)
        _LOCAL_TAINT[taint_key(scope)] = now + UNTRUSTED_TAINT_TTL_SECONDS


def is_untrusted_tainted(*, scope: str) -> bool:
    """该作用域是否在 TTL 内读过外部内容。纯内存，无 IO。"""
    key = taint_key(scope)
    now = time.monotonic()
    with _LOCK:
        deadline = _LOCAL_TAINT.get(key)
        if deadline is None:
            return False
        if deadline > now:
            return True
        _LOCAL_TAINT.pop(key, None)
        return False


def clear_untrusted_taint(*, scope: str | None = None) -> None:
    """清掉标记（``scope=None`` 清全部）。测试与运维用；生产路径不主动清。"""
    with _LOCK:
        if scope is None:
            _LOCAL_TAINT.clear()
        else:
            _LOCAL_TAINT.pop(taint_key(scope), None)


def reset_for_tests() -> None:
    """测试助手：清空进程内标记。"""
    clear_untrusted_taint()


__all__ = [
    "TAINT_KEY_PREFIX",
    "UNTRUSTED_TAINT_TTL_SECONDS",
    "clear_untrusted_taint",
    "is_untrusted_tainted",
    "mark_untrusted_read",
    "reset_for_tests",
    "taint_key",
    "taint_scope",
]
