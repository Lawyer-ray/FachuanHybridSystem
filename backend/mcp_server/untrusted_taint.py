"""会话级「已读取过外部内容」标记（B-INJ-11 遗留：读外部内容后写工具强制审批）。

## 为什么需要

B-INJ-11 第一轮把 ``fetch_url`` / ``web_search`` / 收件箱 / 法院短信 / 附件正文**
包上 ``content_policy`` + 每次随机 nonce 包裹 —— 那是软约束（模型是否遵守取决于
系统提示）。剩下的硬缺口是**同一会话里「先读后写」**：被提示注入的外部正文诱导
模型在后续调写工具（``create_case_log`` / ``update_case`` 等 MEDIUM，原先静默
执行）把注入内容落成业务数据。

本模块只记「该会话最近读过外部内容」这一事实（**只记布尔标记，不记内容**），
由 :mod:`mcp_server.tool_approval_gate` 在后续工具调用前查：命中则把 MEDIUM 写
工具升级为人工审批（HIGH/CRITICAL 本来就拦）。

## 作用域（为什么带 user_id）

键优先用「验签用户 + 会话头」组合 ``u:{user_id}:s:{session}``：

- 会话头（``X-Fachuan-Session``）是调用方自报的，但**模型改不了 HTTP 头**
  （只有 agent 进程按启动时的 env 设）；带上验签 user_id 后，A 拿 B 的会话 UUID
  也只会写到 ``u:A:s:B``，污染不了 B 自己的 ``u:B:s:B``。
- 无 user_id 时退到 ``s:{session}`` / ``r:{run}`` / ``stdio``（stdio 单进程兜底）。

## 存储与边界（Redis 优先 + 进程内 fallback）

- **Redis 优先**：配置了 Redis 缓存后端时，标记写入**裸 Redis 键**
  ``agent:untrusted:read:<scope>``（``SETEX`` 带 TTL），绕过 Django cache 的键
  加工（同 :mod:`mcp_server.cancellation` 的做法，直接用原生客户端）。多 worker /
  蓝绿切换共享同一份标记：一个 worker 读了外部内容，另一个 worker 调 MEDIUM 写
  工具仍会升级审批。值只写 ``"1"``（布尔事实，不落任何外部内容）。
- **进程内 fallback**：未配 Redis（LocMem / 单测）时行为与改造前完全一致——进程
  内 dict（``_LOCAL_TAINT``，单调时钟 TTL）；Redis 取值/写入/清理抛异常时也退回
  进程内 dict（fail-open 到原行为），并只记一次 warning 避免刷屏。
- TTL :data:`UNTRUSTED_TAINT_TTL_SECONDS`（30 分钟）：覆盖「读 → 模型思考 →
  调写工具」的正常间隔，又不至于无限期挂账。
- 攻击者无法触发切换/重启；无 Redis 的单进程部署攻击面与改造前相同（切换后旧
  标记丢失，下一次外部读取会重新置位）。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger(__name__)

#: 标记键前缀（也是 Redis 裸键前缀，便于可读性与日志）。
TAINT_KEY_PREFIX = "agent:untrusted:read:"
#: 标记存活时间：30 分钟（一次外部读取的影响窗口）。
UNTRUSTED_TAINT_TTL_SECONDS = 1800
#: 进程内 dict 的清理阈值（超过它时顺手清过期，避免只增不减）。
_LOCAL_PRUNE_THRESHOLD = 4096

#: ``key -> 过期时间戳（monotonic）``。
_LOCAL_TAINT: dict[str, float] = {}
#: 门闩 **CS**：键读写在事件循环线程，清理可能在别的线程；成本可忽略。
_LOCK = threading.Lock()
#: Redis 降级 warning 只打一次（不刷屏）；Redis 恢复后复位。
_REDIS_FALLBACK_WARNED = False


def _warn_redis_fallback(action: str, exc: BaseException | None = None) -> None:
    """Redis 操作失败后的降级告警：每个降级周期只打一条 warning。"""
    global _REDIS_FALLBACK_WARNED
    with _LOCK:
        first = not _REDIS_FALLBACK_WARNED
        _REDIS_FALLBACK_WARNED = True
    if first:
        logger.warning("taint 标记 Redis %s 失败，退回进程内 dict：%s", action, exc, exc_info=exc)


def _note_redis_ok() -> None:
    """Redis 操作成功后复位降级告警标记（下次故障可再报一次）。"""
    global _REDIS_FALLBACK_WARNED
    if not _REDIS_FALLBACK_WARNED:
        return
    with _LOCK:
        _REDIS_FALLBACK_WARNED = False


def _redis_client() -> Any:
    """取**原生** Redis 客户端；未配 Redis（LocMem）或后端不可用时返回 ``None``。

    键必须与写入方（以及各 worker）完全一致，所以绕过 Django cache 的键加工
    （见模块 docstring）。取法沿用 :func:`mcp_server.cancellation._redis_client`
    （Django 5/6 的内建 ``RedisCache`` 与 ``django-redis`` 的 ``get_client(write=True)``
    两种兼容形态），区别只是不可用时返回 ``None`` 而不是抛错。
    """
    try:
        from django.conf import settings
        from django.core.cache import cache

        backend = str(((getattr(settings, "CACHES", None) or {}).get("default") or {}).get("BACKEND", ""))
        if "redis" not in backend.lower():
            return None
        inner = getattr(cache, "_cache", None)
        get_client = getattr(inner, "get_client", None)
        if callable(get_client):
            client = get_client(None, write=True)
            if client is not None and hasattr(client, "set"):
                return client
        legacy = getattr(cache, "client", None)
        if legacy is not None and hasattr(legacy, "get_client"):
            client = legacy.get_client(write=True)
            if client is not None and hasattr(client, "set"):
                return client
    except CACHE_ERRORS:
        logger.debug("取原生 Redis 客户端失败：taint 标记退回进程内", exc_info=True)
    return None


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


def _mark_local(key: str) -> None:
    now = time.monotonic()
    with _LOCK:
        _prune_locked(now)
        _LOCAL_TAINT[key] = now + UNTRUSTED_TAINT_TTL_SECONDS


def _is_local_tainted(key: str) -> bool:
    now = time.monotonic()
    with _LOCK:
        deadline = _LOCAL_TAINT.get(key)
        if deadline is None:
            return False
        if deadline > now:
            return True
        _LOCAL_TAINT.pop(key, None)
        return False


def mark_untrusted_read(*, scope: str) -> None:
    """标记该作用域已读取过外部内容（重置 TTL）。

    Redis 可用时写裸键 ``SETEX key ttl "1"``（跨 worker 共享），同时在本进程留
    一份本地影子供 Redis 短暂异常时退化；Redis 不可用或写失败时只写进程内 dict。
    """
    key = taint_key(scope)
    client = _redis_client()
    if client is not None:
        try:
            client.setex(key, UNTRUSTED_TAINT_TTL_SECONDS, "1")
        except CACHE_ERRORS as exc:
            _warn_redis_fallback("setex", exc)
        else:
            _note_redis_ok()
            _mark_local(key)
            return
    _mark_local(key)


def is_untrusted_tainted(*, scope: str) -> bool:
    """该作用域是否在 TTL 内读过外部内容。Redis 优先；无 Redis/异常时查进程内。"""
    key = taint_key(scope)
    client = _redis_client()
    if client is not None:
        try:
            value = client.get(key)
        except CACHE_ERRORS as exc:
            _warn_redis_fallback("get", exc)
        else:
            _note_redis_ok()
            if value:
                return True
            # Redis 没有键时仍回看本地影子：write 时 Redis 抛异常（只写了本地）也能
            # fail-open 到原进程内行为；清理由 clear_untrusted_taint 同步清两处。
    return _is_local_tainted(key)


def clear_untrusted_taint(*, scope: str | None = None) -> None:
    """清掉标记（``scope=None`` 清全部）。测试与运维用；生产路径不主动清。"""
    with _LOCK:
        if scope is None:
            _LOCAL_TAINT.clear()
        else:
            _LOCAL_TAINT.pop(taint_key(scope), None)
    client = _redis_client()
    if client is None:
        return
    try:
        if scope is not None:
            client.delete(taint_key(scope))
        else:
            pattern = taint_key("*")
            scan_iter = getattr(client, "scan_iter", None)
            if callable(scan_iter):
                keys = list(scan_iter(match=pattern))
            else:
                keys = list(client.keys(pattern))
            for key in keys:
                client.delete(key)
    except CACHE_ERRORS as exc:
        _warn_redis_fallback("delete", exc)
    else:
        _note_redis_ok()


def reset_for_tests() -> None:
    """测试助手：清空进程内标记与 Redis 标记。"""
    global _REDIS_FALLBACK_WARNED
    clear_untrusted_taint()
    with _LOCK:
        _REDIS_FALLBACK_WARNED = False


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
