"""端侧受控 Local MCP 工具回执 API（MAC-15）。

端点前缀：``/api/v1/agent``（与 UI 动作 / 快照同域）。服务端派发一帧 SSE
``device_tool_call`` 后，由客户端在律师显式确认后执行**三个本地白名单工具**之一，
再把结果 POST 到 ``/agent/device-tool-results/{call_id}`` 唤醒当前轮次。

## 三条安全边界（每一道都是 fail-closed）

1. **工具名白名单**：``tool_name`` 必须命中 :data:`ALLOWED_DEVICE_TOOL_NAMES`（与服务端
   ``sse_types`` 帧上的三类工具同源）。白名单外的名字在契约层直接 422，绝不转发给等待方
   ——端侧永远不会收到未声明的工具名。
2. **归属校验**：``call_id → session_id`` 由派发方写入（跨 worker 写 Redis，同进程也保留
   一份内存映射），回执到达时查会话属于当前登录用户；未知 / 过期 / 他人会话一律拒绝。
   口径与 ``ui_api._rejection_reason`` 一致（A-14 回归：无 Redis 时不得跳过归属校验）。
3. **输出清洗与截断**：客户端已截断过一次，服务端仍按不可信输入复检——先去控制字符、
   再过 ``scrub_for_storage`` 脱敏，最后按 :data:`MAX_OUTPUT_CHARS` 截断（含截断标记）。
   服务端不信任客户端送来的大小，避免 Prompt Injection 借超长本机输出挤爆模型上下文。

## 等待机制（与 ``services/ui_action/snapshot.py`` 同构）

- 同进程快路径：``_FUTURES`` 里的 ``asyncio.Future``；
- 跨 worker：Redis 键 ``agent:devicetool:result:{call_id}``（``cache.add`` 幂等，不覆盖第一份）；
- 等待窗口 :data:`RESULT_TTL` = 300 秒：比 UI 动作回执的 60 秒长，因为这里要先等律师
  点确认、再在本机执行目录扫描 / OCR，可能分钟级。超时不是错误——调用方按「没拿到」
  继续，回执仍被记录（``accepted=true / success=false``）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Literal

from ninja import Router, Schema
from pydantic import field_validator, model_validator

from apps.core.security.auth import JWTOrSessionAuth
from apps.core.security.scrub import scrub_for_storage, scrub_text

from ..services.event_bus import redis_cache_enabled
from ..services.session_service import get_session
from ._helpers import _current_user

logger = logging.getLogger(__name__)

router = Router(tags=["Agent UI 动作"], auth=JWTOrSessionAuth())

#: 端侧编译期白名单的三类工具（与 ``LocalDeviceToolExecutor.swift`` 的 ``LocalDeviceTool`` 一一对应）。
ALLOWED_DEVICE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "local_folder_list_and_grep",
        "local_vision_ocr_extract",
        "local_docx_export_with_template",
    }
)

#: 单次工具输出的服务端字符上限（含截断标记）；客户端 ``LocalDeviceToolExecutor.maxOutputCharacters`` 同值。
MAX_OUTPUT_CHARS = 4000
#: 截断标记（计入上限）。
TRUNCATION_MARKER = "…[已截断]"

#: ``call_id`` 进缓存键与日志行：只收字母/数字/下划线/短横，最长 64。
_CALL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
#: 去除控制字符但保留换行/制表符（目录列表与 OCR 文本是多行的）。
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

RESULT_KEY_PREFIX = "agent:devicetool:result:"
SESSION_KEY_PREFIX = "agent:devicetool:session:"
#: 等待窗口与回执/归属键的寿命（秒）。律师确认 + 本机执行可能分钟级。
RESULT_TTL = 300
#: 跨 worker 轮询间隔（秒），与快照同口径。
POLL_INTERVAL = 0.05
DEFAULT_WAIT_SECONDS = 300.0

#: 缓存类可重试异常（与 snapshot/ack 同口径；不写宽 except，仓库有棘轮门禁）。
_CACHE_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)

#: 进程内等待表：``call_id → Future``（同 worker 快路径，跨 worker 走共享缓存）。
_FUTURES: dict[str, asyncio.Future[dict[str, Any]]] = {}
#: 无共享缓存时的进程内归属映射：``call_id → (写入时刻, session_id)``。
_DISPATCH_SESSIONS: dict[str, tuple[float, str]] = {}


# ── 输出清洗与截断 ──────────────────────────────────────────────


def _clean_text(text: str) -> str:
    """不可信文本 → 可安全进模型上下文的文本（去控制字符 → 凭据脱敏）。"""
    return scrub_text(_CONTROL_RE.sub("", text or ""))


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """按总长（含标记）截断；短文本原样返回。"""
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(TRUNCATION_MARKER))
    return text[:keep] + TRUNCATION_MARKER


def _normalize_output(value: Any) -> str | dict[str, Any] | list[Any]:
    """把客户端回传的 ``output`` 归一成「脱敏后且不超上限」的字符串或结构化对象。

    结构化对象在序列化后超限时降级为截断后的 JSON 字符串（保留前缀信息，不静默丢整份）。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return _truncate(_clean_text(value))
    scrubbed = scrub_for_storage(value)
    try:
        encoded = json.dumps(scrubbed, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return _truncate(_clean_text(str(value)))
    if len(encoded) <= MAX_OUTPUT_CHARS and isinstance(scrubbed, (dict, list)):
        return scrubbed
    return _truncate(_clean_text(encoded))


class DeviceToolResultIn(Schema):
    """客户端回传的一次本地白名单工具执行结果（``POST /agent/device-tool-results/{call_id}``）。

    ``status`` 用 ``Literal`` 而不是自由字符串：它是等待方（工具返回值）的分支输入，
    ``ok`` 才允许对律师说「已完成」。``output`` 接受字符串或 JSON 结构，服务端按
    :func:`_normalize_output` 统一脱敏并截断。``call_id`` 在 body 里可选（路径是权威值），
    但两者都给且不一致时端点直接拒收。
    """

    call_id: str = ""
    tool_name: str
    status: Literal["ok", "error", "denied"]
    output: str | dict[str, Any] | list[Any] | None = None
    duration_ms: int = 0

    @field_validator("tool_name")
    @classmethod
    def _check_tool_name(cls, value: str) -> str:
        name = (value or "").strip()
        if name not in ALLOWED_DEVICE_TOOL_NAMES:
            raise ValueError("tool_name 不在端侧白名单内")
        return name

    @field_validator("call_id")
    @classmethod
    def _check_call_id(cls, value: str) -> str:
        if value and not _CALL_ID_RE.match(value):
            raise ValueError("call_id 不合法（限字母/数字/下划线/短横，≤64）")
        return value

    @field_validator("duration_ms")
    @classmethod
    def _clamp_duration(cls, value: int) -> int:
        return min(max(0, int(value)), 86_400_000)

    @model_validator(mode="after")
    def _clean_output(self) -> DeviceToolResultIn:
        self.output = _normalize_output(self.output)
        return self


# ── 等待者与归属映射 ────────────────────────────────────────────


def _write_result(call_id: str, payload: dict[str, Any]) -> bool:
    """写共享缓存（跨 worker 唯一通道）；``add`` 的「只有第一个写入者成功」即幂等判据。"""
    if not redis_cache_enabled():
        return False
    # 延迟 import：本模块要能在没有 Django settings 的进程里被 import。
    from django.core.cache import cache

    try:
        raw = json.dumps(payload, ensure_ascii=False)
        return bool(cache.add(f"{RESULT_KEY_PREFIX}{call_id}", raw, RESULT_TTL))
    except _CACHE_ERRORS:
        logger.warning("写本地工具结果失败（跨 worker 等待者将读不到）: %s", call_id, exc_info=True)
        return False


def _read_result(call_id: str) -> dict[str, Any] | None:
    """读别的进程写下的结果（本进程没有等待者时才用得上）；读不到/非法一律 ``None``。"""
    if not redis_cache_enabled():
        return None
    from django.core.cache import cache

    try:
        payload = json.loads(cache.get(f"{RESULT_KEY_PREFIX}{call_id}") or "null")
    except _CACHE_ERRORS:
        logger.warning("读取本地工具结果失败（跨 worker 等待者读不到）: %s", call_id, exc_info=True)
        return None
    return payload if isinstance(payload, dict) else None


def _prune_dispatch_sessions(now: float) -> None:
    """丢掉过期的进程内归属（TTL 与回执同寿命），避免常驻进程无限长大。"""
    for key in list(_DISPATCH_SESSIONS):
        stamp, _session_id = _DISPATCH_SESSIONS[key]
        if now - stamp >= RESULT_TTL:
            _DISPATCH_SESSIONS.pop(key, None)


def mark_dispatch_session(call_id: str, session_id: str) -> None:
    """记下 ``call_id`` 属于哪个会话（派发前调；跨 worker 写 Redis + 本地副本）。"""
    if not call_id:
        return
    _DISPATCH_SESSIONS[call_id] = (time.monotonic(), session_id)
    _prune_dispatch_sessions(time.monotonic())
    if not redis_cache_enabled():
        return
    from django.core.cache import cache

    try:
        cache.set(f"{SESSION_KEY_PREFIX}{call_id}", session_id, RESULT_TTL)
    except _CACHE_ERRORS:
        logger.warning("记录本地工具归属失败（上行回执将无法校验归属）: %s", call_id, exc_info=True)


def dispatch_session(call_id: str) -> str | None:
    """``mark_dispatch_session`` 写下的会话 id；过期或没记过返回 ``None``。"""
    if not call_id:
        return None
    if redis_cache_enabled():
        from django.core.cache import cache

        try:
            raw = cache.get(f"{SESSION_KEY_PREFIX}{call_id}")
        except _CACHE_ERRORS:
            logger.warning("读取本地工具归属失败（上行回执将按「无法校验」处理）: %s", call_id, exc_info=True)
            raw = None
        if raw:
            return str(raw)
    row = _DISPATCH_SESSIONS.get(call_id)
    if row is None:
        return None
    stamp, session_id = row
    if time.monotonic() - stamp >= RESULT_TTL:
        _DISPATCH_SESSIONS.pop(call_id, None)
        return None
    return session_id


async def register_device_tool_call(call_id: str, session_id: str) -> asyncio.Future[dict[str, Any]]:
    """派发 ``device_tool_call`` **之前**登记等待者与归属（顺序反了快速回执会落空）。"""
    mark_dispatch_session(call_id, session_id)
    future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    _FUTURES[call_id] = future
    return future


async def resolve_device_tool_result(call_id: str, payload: dict[str, Any]) -> bool:
    """本机结果的唯一入口：本进程唤醒 + 写共享缓存；**幂等**（不覆盖第一份）。"""
    future = _FUTURES.get(call_id)
    woken = future is not None and not future.done()
    if future is not None and woken:
        future.set_result(payload)
    stored = _write_result(call_id, payload)
    return woken or stored


async def wait_device_tool_result(call_id: str, timeout: float = DEFAULT_WAIT_SECONDS) -> dict[str, Any] | None:
    """等本机结果；超时返回 ``None``（不抛异常——调用方按「未返回」继续）。"""
    future = _FUTURES.get(call_id)
    if future is None:
        return None
    try:
        if timeout <= 0:
            return None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if future.done():
                return future.result()
            remote = _read_result(call_id)
            if remote is not None:
                return remote
            await asyncio.sleep(POLL_INTERVAL)
        return future.result() if future.done() else None
    finally:
        _FUTURES.pop(call_id, None)


def discard_device_tool_call(call_id: str) -> None:
    """派发失败收工：摘掉等待对象与进程内归属，避免常驻进程残留。"""
    _FUTURES.pop(call_id, None)
    _DISPATCH_SESSIONS.pop(call_id, None)


async def _rejection_reason(user: Any, call_id: str) -> str | None:
    """归属校验：返回拒绝理由，``None`` = 放行（口径同 ``ui_api._rejection_reason``）。"""
    session_id = dispatch_session(call_id)
    if session_id is None:
        if not redis_cache_enabled():
            logger.warning("无共享缓存且无进程内归属，拒绝本地工具结果 call_id=%s user=%s", call_id, user.pk)
            return "无法校验这份本地工具结果的归属（call_id 未知或已过期）"
        logger.warning("本地工具结果的 call_id 未知或已过期 call_id=%s user=%s", call_id, user.pk)
        return f"call_id 未知或已过期（{RESULT_TTL} 秒窗口）"
    session = await get_session(session_id=session_id, user_id=int(user.pk))
    if session is None:
        logger.warning("本地工具结果归属校验失败 call_id=%s session=%s user=%s", call_id, session_id, user.pk)
        return "无权提交这份本地工具结果"
    return None


@router.post("/device-tool-results/{call_id}")
async def submit_device_tool_result(request: Any, call_id: str, payload: DeviceToolResultIn) -> dict[str, Any]:
    """客户端回传一次端侧白名单工具的执行结果（仅会话所有者）。

    ``success=False`` 不是失败：等待方可能已经超时（律师确认慢了一步），结果仍记在
    缓存里但模型已按「没拿到」继续——前端不要把它弹成失败重试。
    """
    user = _current_user(request)
    if user is None:
        return {"accepted": False, "success": False, "error": "未登录，本地工具结果未记录"}
    if not _CALL_ID_RE.match(call_id or ""):
        return {"accepted": False, "success": False, "error": "call_id 不合法（限字母/数字/下划线/短横，≤64）"}
    if payload.call_id and payload.call_id != call_id:
        return {"accepted": False, "success": False, "error": "call_id 与路径不一致"}
    rejection = await _rejection_reason(user, call_id)
    if rejection is not None:
        return {"accepted": False, "success": False, "error": rejection}
    # 显式逐键拼出交给等待方的载荷：不透传 payload 全量，防止契约新增字段悄悄进模型上下文。
    result_payload = {
        "call_id": call_id,
        "tool_name": payload.tool_name,
        "status": payload.status,
        "output": payload.output,
        "duration_ms": payload.duration_ms,
    }
    found = await resolve_device_tool_result(call_id, result_payload)
    return {
        "accepted": True,
        "success": found,
        "note": "" if found else "结果已记录，但等待方已超时（模型已按未返回继续）",
    }
