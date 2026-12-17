"""服务端 API 响应非阻塞捕获钩子（挂在 ``UTF8JSONRenderer.render``）。

关键工程约束：
1. **零阻塞 / 兼容 ASGI**：``UTF8JSONRenderer.render`` 在 async Ninja 视图里跑在事件循环线程上，
   不能直接调同步 ORM（会抛 ``SynchronousOnlyOperation``），也不能拖慢业务 P95 延迟。
   因此用进程内有界队列（``queue.Queue(maxsize=2048)``）+ 单后台守护线程异步落库，
   主路径入队耗时仅数微秒；队列满则丢弃并告警，永不影响业务响应。
2. **防自我观测死循环**：调用 ``is_agent_request(request.META)``，命中 MCP/Agent 凭证直接跳过。
3. **测试隔离**：在 pytest 环境下默认关闭后台线程捕获（除非调用方显式传 ``sync=True``
   或设置 ``FACHUAN_INSIGHT_CAPTURE=force``），防止守护线程持有测试库连接干扰 teardown。
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from typing import Any

from django.db import Error, close_old_connections

from ..domain.summarizers import (
    classify_http_kind,
    extract_route_context,
    is_agent_request,
    is_ignored_api_path,
    summarize_api_payload,
)
from .activity_service import record_server_event_payload

logger = logging.getLogger(__name__)

CAPTURE_ENV = "FACHUAN_INSIGHT_CAPTURE"
_MAX_QUEUE_SIZE = 2048

_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=_MAX_QUEUE_SIZE)
_worker_lock = threading.Lock()
_worker_started = False


def capture_enabled() -> bool:
    """判定服务端自动采集是否开启。"""
    raw = os.environ.get(CAPTURE_ENV, "").strip().lower()
    if raw in {"0", "false", "off", "no"}:
        return False
    if raw == "force":
        return True
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    return True


def _extract_lawyer_id(request: Any) -> int | None:
    auth = getattr(request, "auth", None)
    auth_pk = getattr(auth, "pk", None) or getattr(auth, "id", None)
    if isinstance(auth_pk, int) and auth_pk > 0:
        return auth_pk
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        user_pk = getattr(user, "pk", None) or getattr(user, "id", None)
        if isinstance(user_pk, int) and user_pk > 0:
            return user_pk
    return None


def _ensure_worker_started() -> None:
    global _worker_started
    if _worker_started:
        return
    with _worker_lock:
        if _worker_started:
            return
        thread = threading.Thread(target=_drain_loop, name="insight-activity-writer", daemon=True)
        thread.start()
        _worker_started = True


def _drain_loop() -> None:
    """后台守护线程：消费内存队列并落库，写库失败仅记 warning/debug。"""
    global _worker_started
    try:
        while True:
            payload = _queue.get()
            try:
                close_old_connections()
                record_server_event_payload(payload)
            except Error:
                # 覆盖 DatabaseError 与 InterfaceError 等所有 django.db.Error（连接被切断/已关闭）
                logger.debug("insight 写入 ActivityEvent 失败（忽略）route=%s", payload.get("route"), exc_info=True)
            except (ValueError, TypeError, RuntimeError, KeyError):
                logger.warning("insight 写入 ActivityEvent 异常（忽略）route=%s", payload.get("route"), exc_info=True)
            finally:
                close_old_connections()
                _queue.task_done()
    finally:
        # 线程退出时复位标志，下一次入队会经 _ensure_worker_started 重新拉起写线程
        with _worker_lock:
            _worker_started = False


def build_server_event_payload(
    request: Any,
    data: Any,
    response_status: int,
) -> dict[str, Any] | None:
    """从请求与原生响应对象组装待落库的归一化事件字典；应跳过时返回 ``None``。"""
    if request is None:
        return None
    path = str(getattr(request, "path", "") or "")
    method = str(getattr(request, "method", "") or "GET").upper()
    if is_ignored_api_path(path, method):
        return None
    meta = getattr(request, "META", None) or {}
    if is_agent_request(meta):
        return None
    lawyer_id = _extract_lawyer_id(request)
    if lawyer_id is None:
        return None

    summary = summarize_api_payload(path, data, status_code=response_status)
    query_params = getattr(request, "GET", None)
    route_ctx = extract_route_context(path, method, summary, query_params=query_params)
    tab_id = str(meta.get("HTTP_X_FACHUAN_TAB_ID", "") or "").strip()[:64]

    return {
        "lawyer_id": lawyer_id,
        "kind": classify_http_kind(method, response_status),
        "tab_id": tab_id,
        "route": path[:255],
        "method": method[:12],
        "action": route_ctx.action,
        "target_type": route_ctx.target_type,
        "target_id": route_ctx.target_id,
        "case_id": route_ctx.case_id,
        "contract_id": route_ctx.contract_id,
        "status_code": int(response_status),
        "dwell_ms": None,
        "summary": summary,
    }


def capture_api_response(
    request: Any,
    data: Any,
    response_status: int,
    *,
    sync: bool = False,
) -> bool:
    """供 ``UTF8JSONRenderer.render`` 调用的入口。返回是否成功入队/入库。"""
    if not sync and not capture_enabled():
        return False
    try:
        payload = build_server_event_payload(request, data, response_status)
    except (ValueError, TypeError, AttributeError, KeyError):
        logger.debug("insight 提取 API 响应摘要失败（忽略）", exc_info=True)
        return False
    if payload is None:
        return False

    if sync:
        record_server_event_payload(payload)
        return True

    _ensure_worker_started()
    try:
        _queue.put_nowait(payload)
        return True
    except queue.Full:
        logger.warning("insight 事件写入队列已满（%d），丢弃 route=%s", _MAX_QUEUE_SIZE, payload["route"])
        return False
