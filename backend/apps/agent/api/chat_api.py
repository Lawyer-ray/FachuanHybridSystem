"""Agent 对话 API —— SSE 流式发消息、断线回放、运行中插话/追加/撤回。

端点前缀：``/api/v1/agent``（对话子域）。事件契约见 ``apps.agent.sse_types``。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import StreamingHttpResponse
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.core.infrastructure.throttling import get_rate_limit_config, rate_limit
from apps.core.security.auth import JWTOrSessionAuth

from ..errors import SessionNotFoundError, TooManyAgentsError, frame_for, project_message
from ..models import AgentMessage
from ..pi.rpc_client import PiError
from ..schemas import ClearQueueOut, MessageIn, MessageOut, SteerIn, SteerOut
from ..services.chat.regenerate import (
    MODE_CONTINUE,
    MODE_REGENERATE,
    REPLAY_MODES,
    SynthesisNotReplayableError,
    continuation_prompt,
    mark_superseded,
    resolve_target,
    unmark_superseded,
)
from ..services.chat_service import (
    MAX_ANSWERS,
    SessionNotLiveError,
    clear_queue_session,
    follow_up_session,
    normalize_agents,
    steer_session,
    stream_chat,
    stream_multi,
)
from ..services.control_token import CONTROL_TOKEN_HEADER, verify_control_assertion
from ..services.event_bus import record_frame, replay_events
from ..services.live_sessions import (
    INTERNAL_USER_HEADER,
    forward_abort_to_worker,
    forward_clear_queue_to_worker,
    forward_follow_up_to_worker,
    forward_steer_to_worker,
    get_live_registry,
    get_live_worker,
    internal_token_ok,
)
from ..services.message_rating import RATING_METADATA_KEY, set_message_rating
from ..services.session_service import get_session as get_session_record
from ..services.session_service import list_messages as list_message_records
from ._helpers import _user_id

logger = logging.getLogger(__name__)

router = Router(tags=["Agent 对话"], auth=JWTOrSessionAuth())

#: 控制端点用 ``auth=None`` 关掉 Ninja 自动鉴权后，手动复用同一套 JWT/session
#: 鉴权（含 session 的 CSRF 校验）——多一条内部 token 通路不等于把 JWT 拿掉。
_USER_AUTH = JWTOrSessionAuth()

#: 发消息限流（P1-8a）：每用户 20 次/分钟；RATE_LIMIT['AGENT_SEND_*'] 可覆盖
_AGENT_SEND_RATE_LIMIT = get_rate_limit_config("AGENT_SEND", fallback_requests=20, fallback_window=60)

#: 后端回执中表示「没送达」的 disposition：``success`` 必须相应为 False，
#: 否则前端只看 HTTP 200 会把丢弃/拒绝当成已入队。
_UNDELIVERED_DISPOSITIONS = frozenset({"dropped", "queue_full"})


@dataclass(frozen=True)
class _Caller:
    """控制请求的调用者：登录用户，或另一个 worker 代表用户做的内部转发。"""

    user_id: int | None
    internal: bool


def _internal_control_assertion(request: Any) -> str:
    """读内部转发会话绑定断言头（缺失返回空串）。"""
    headers = getattr(request, "headers", None)
    if headers is None:
        return ""
    value = headers.get(CONTROL_TOKEN_HEADER)
    return "" if value is None else str(value).strip()


async def _resolve_caller(request: Any, *, session_id: str, action: str) -> _Caller:
    """解析 steer / follow-up / abort / clear-queue 的调用者。

    这些端点用 ``auth=None``（参照 ``approval_api.py`` 的内部回调写法）绕开 Ninja
    自动鉴权，因此这里必须把两条通路都验完：

    - ``X-Internal-Token``（worker 间转发，与审批回调同源）：还要求
      ``X-Internal-User-Id`` 带上原用户 id，**并且**要求
      ``X-Internal-Control-Token`` 是一枚由 ``DJANGO_SECRET_KEY`` 签名、绑定
      ``(session_id, user_id, action)`` 的短期断言（见
      ``services/control_token.py``）。只凭共享密钥 + 自报用户 id 不能冒充
      他人操作会话（A-13）：共享密钥已不再注入 pi 子进程，断言还绑定到具体
      会话与动作，换会话/换动作/换用户全部拒绝。下方仍按该用户做会话归属过滤。
    - 其余请求交给 ``JWTOrSessionAuth``；认证不过返回 401。**必须走
      ``sync_to_async``**：JWT 校验与 session 认证都会查库，直接在异步视图里
      调用会触发 Django 的 ``SynchronousOnlyOperation``（Ninja 自己的鉴权也是
      用线程跑同步回调的）。
    """
    if internal_token_ok(request):
        headers = getattr(request, "headers", None)
        raw = headers.get(INTERNAL_USER_HEADER) if headers is not None else None
        if raw is None:
            raise HttpError(403, "内部转发缺少用户标识")
        raw = str(raw).strip()
        if raw and not raw.isdigit():
            raise HttpError(403, "内部转发用户标识非法")
        user_id = int(raw) if raw else None
        assertion = _internal_control_assertion(request)
        if not verify_control_assertion(assertion, session_id=session_id, user_id=user_id, action=action):
            logger.warning(
                "内部转发控制断言校验失败 session=%s action=%s user=%s",
                session_id,
                action,
                user_id,
            )
            raise HttpError(403, "内部转发缺少有效的会话绑定断言")
        return _Caller(user_id=user_id, internal=True)
    user = await sync_to_async(_USER_AUTH, thread_sensitive=True)(request)
    if user is None:
        raise HttpError(401, "未认证")
    return _Caller(user_id=int(user.pk), internal=False)


def _steer_out(disposition: str) -> SteerOut:
    """按 disposition 生成回执：``dropped`` / ``queue_full`` 不是成功。"""
    return SteerOut(success=disposition not in _UNDELIVERED_DISPOSITIONS, disposition=disposition)


def _send_rate_key(request: Any) -> str:
    """限流键按用户（JWT 的 auth 或 session 的 user），匿名回退 IP 由基类兜底。"""
    user = getattr(request, "auth", None) or getattr(request, "user", None)
    pk = getattr(user, "pk", None)
    return f"agent_send:user:{pk if pk is not None else 'anon'}"


def _sse(payload: dict[str, Any]) -> bytes:
    seq = payload.pop("_seq", None)
    id_line = f"id: {seq}\n" if seq else ""
    return f"{id_line}data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


#: chat SSE 在「等审批 / 长工具调用」期间没有业务帧，靠周期性 SSE 注释保活。
#: 与 Apple `LiveCopilotAPI` 的约定一致：后端每 20s 一帧，客户端 idle timeout 75s
#: （3.75× 间隔）才有容错余量。环境变量覆盖必须 > 0 且有限，否则回退默认值。
CHAT_SSE_KEEPALIVE_SECONDS_ENV = "CHAT_SSE_KEEPALIVE_SECONDS"
DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS = 20.0
SSE_KEEPALIVE_FRAME = b": keepalive\n\n"


def chat_sse_keepalive_seconds() -> float:
    """解析 keepalive 间隔（秒）：``CHAT_SSE_KEEPALIVE_SECONDS`` 可覆盖，非法值回退默认。"""
    raw = os.environ.get(CHAT_SSE_KEEPALIVE_SECONDS_ENV, "").strip()
    if not raw:
        return DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning("CHAT_SSE_KEEPALIVE_SECONDS=%r 非法，回退默认 %.1fs", raw, DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS)
        return DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS
    if not math.isfinite(value) or value <= 0:
        logger.warning(
            "CHAT_SSE_KEEPALIVE_SECONDS=%r 必须 > 0，回退默认 %.1fs", raw, DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS
        )
        return DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS
    return value


async def with_keepalive(source: AsyncIterable[Any], interval: float) -> AsyncGenerator[Any, None]:
    """给异步帧源包一层「静默超过 ``interval`` 秒就吐 ``: keepalive`` 注释帧」的包装器。

    语义与 ``apps.agent.backends.ticks.with_ticks`` 同源，但产出的是 SSE 注释而不是
    ``None``：

    - 正常帧原样透传（bytes 仍是 bytes，str 仍是 str，不转换、不重排、不重复）；
    - 只有等待下一帧超过 ``interval`` 时插入 ``: keepalive\n\n``，不打断、不重建
      挂起的那次取帧（取消它会把内层生成器打死）；
    - 内层异常原样上抛；正常结束 / 取消 / ``GeneratorExit`` 都会收掉取帧并关闭内层
      生成器，不泄漏 task。

    为什么用「单条 pump task + 按需取帧」而不是每帧一个 ``ensure_future(source.__anext__())``：
    内层编排链里的 ``async with``（pydantic-ai / MCP / SDK 的 anyio cancel scope）与
    ``ContextVar`` 有 task 亲和性，跨 task 反复进入/退出会抛
    ``RuntimeError: Attempted to exit cancel scope in a different task`` 或
    ``Token was created in a different Context``。整条流始终在同一个 pump task 里迭代，
    只在调用方要下一帧时才拉取（不预取），保持与直接 ``async for`` 相同的时序与断开语义。
    """
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("keepalive interval must be a positive finite number")
    iterator = aiter(source)
    # 调用方 → pump 的「要下一帧」信号；结果队列上限 1（每次请求恰好回一帧/结束）。
    # 队列名避开 ``requests``：bandit B113 会把 ``x.get()`` 误判成 requests 库未设 timeout。
    pull_signals: asyncio.Queue[None] = asyncio.Queue()
    results: asyncio.Queue[Any] = asyncio.Queue(maxsize=1)

    async def pump() -> None:
        try:
            while True:
                await pull_signals.get()
                try:
                    item = await iterator.__anext__()
                except StopAsyncIteration:
                    return
                await results.put(item)
        finally:
            aclose = getattr(iterator, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()

    pump_task = asyncio.create_task(pump())
    result_getter: asyncio.Task[Any] | None = None
    keepalive_frame: bytes | str = SSE_KEEPALIVE_FRAME
    try:
        while True:
            if result_getter is None:
                pull_signals.put_nowait(None)
                result_getter = asyncio.create_task(results.get())
            getter = result_getter
            done, _ = await asyncio.wait({pump_task, getter}, timeout=interval, return_when=asyncio.FIRST_COMPLETED)
            if getter in done:
                item = getter.result()
                result_getter = None
                # 帧类型与源保持一致：bytes 源吐 bytes，str 源吐 str（以首帧为准）。
                if isinstance(item, str):
                    keepalive_frame = ": keepalive\n\n"
                yield item
                continue
            if pump_task in done:
                exc = pump_task.exception()
                if exc is not None:
                    raise exc
                return
            # SSE 注释行：EventSource 与 Apple SSEClient 都按规范忽略，不产生 UI 事件。
            # getter 保持挂起——超时只插注释，不取消、不重复取同一帧。
            yield keepalive_frame
    finally:
        if result_getter is not None:
            result_getter.cancel()
            with contextlib.suppress(BaseException):
                await result_getter
        if not pump_task.done():
            pump_task.cancel()
        with contextlib.suppress(BaseException):
            await pump_task


def _sse_response(content: Any) -> StreamingHttpResponse:
    """构造 SSE 响应并统一补反代头：nginx 默认 proxy_buffering 会把流攒批（TTFB 变秒级）。

    异步内容自动包 :func:`with_keepalive`：审批等待（300/900s）与长工具调用期间
    中间代理/移动网络无字节可读会掐断长连接，周期性 ``: keepalive`` 让每一跳都能
    把连接判活（同步迭代器只用于立即结束的错误回执，不包）。
    """
    if hasattr(content, "__aiter__"):
        content = with_keepalive(content, chat_sse_keepalive_seconds())
    response = StreamingHttpResponse(content, content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


#: 需要 ``id:`` 行（并因此入 Stream 供断线回放）的控制帧。
#:
#: delta / thinking / tool_call / tool_result / usage / unknown 是 token 级或过程
#: 帧：逐帧写 Redis Stream 会把内存撑爆，而正文本身靠 ``done.message_id`` + 历史
#: 刷新就能恢复。所以「入 Stream = 能断线回放」只对控制帧开放。
_CONTROL_FRAME_TYPES = frozenset(
    {
        "meta",
        "activity",
        "approval_request",
        "question_request",
        "ui_action",
        "ui_snapshot_request",
        "compaction",
        "citations",
        "error",
        "done",
    }
)


#: 重生成流里需要转成 SSE error 帧的异常族：``stream_chat`` 自己已把可预期
#: 失败投成 error 帧，这里兜住剩余异常，保证失败后仍能回滚 ``superseded`` 标记。
_REGENERATE_STREAM_ERRORS: tuple[type[BaseException], ...] = (
    DatabaseError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)


def _stamped(session_id: str, event: dict[str, Any]) -> dict[str, Any]:
    """给控制帧打上 Stream 帧号（``_seq``），``_sse`` 据此发 ``id:`` 行。

    帧号由 :func:`event_bus.record_frame` 生成，与 Stream entry id 同源——前端的
    ``last_event_id`` 游标才能在 ``replay_events`` 里对上。旧实现只有 ``_sse`` 的
    ``pop("_seq")`` 分支而全仓无人写这个键，等于 SSE 永不发 ``id:``。

    Redis 不可用时 ``record_frame`` 返回 ``None``：不打号、不发 ``id:``，前端不维护
    游标，重连退回历史刷新——与引入游标之前的客户端行为一致。
    """
    if event.get("type") not in _CONTROL_FRAME_TYPES:
        return event
    seq = record_frame(session_id, event)
    if seq is not None:
        event["_seq"] = seq
    return event


def _live_session_error(exc: Exception) -> HttpError:
    """把 service 层异常转成前端能理解的 HTTP 错误。"""
    if isinstance(exc, PiError):
        # pi 拒绝：通常是本轮已 settle（ran 完），插话无对象
        return HttpError(409, "对话已结束，无法插话")
    return HttpError(409, "会话当前没有运行中的对话")


def _message_out(message: AgentMessage) -> MessageOut:
    return MessageOut(
        message_id=message.pk,
        role=message.role,
        content=message.content,
        tool_name=message.tool_name,
        # 空串 = 引入双答之前的旧数据：前端渲染时当 pi 处理（历史口径）
        agent_kind=getattr(message, "agent_kind", "") or "",
        # 反馈存在 metadata 里（撤销=删键），回放时提升为顶层字段：
        # 空串 = 未评分 / 已撤销
        rating=str((message.metadata or {}).get(RATING_METADATA_KEY, "")),
        created_at=message.created_at.isoformat(),
        metadata=message.metadata or {},
    )


@router.get("/sessions/{session_id}/messages", response=list[MessageOut])
async def list_messages(
    request: Any, session_id: str, limit: int = 200, before_id: int | None = None
) -> list[MessageOut]:  # pragma: no cover
    """会话消息历史（旧→新），前端重开会话时据此回放转录。

    ``before_id``：游标分页——取该消息 id 之前的 ``limit`` 条（加载更早），
    不传为最新一页。返回条数等于 limit 时大概率还有更早消息，由前端
    用最后一条的 message_id 作为下一页游标。

    与 POST /messages（send_message）同路径，必须登记在同一路由器，
    否则 Ninja 会按子路由各自建 URL pattern，GET 先匹配导致 POST 405。
    """
    messages = await list_message_records(
        session_id=session_id, user_id=_user_id(request), limit=limit, before_id=before_id
    )
    if messages is None:
        raise HttpError(404, "会话不存在")
    return [_message_out(m) for m in messages]


@router.get("/sessions/{session_id}/events/replay")
async def replay_sse_events(
    request: Any, session_id: str, last_event_id: int = 0
) -> list[dict[str, Any]]:  # pragma: no cover
    """P2-1 SSE 断线重连：回放 last_event_id 之后的事件。

    前端断线重连时先调此端点取缺失事件再续 SSE。Redis 不可用返回空。

    S16-01（2026-11-23 二轮审计）：原实现直接 `replay_events(session_id, ...)`，
    **没有任何行级校验** —— 任意登录用户拿到 session_id 就能读走他人会话的事件流
    （含提问原文与工具入参）。与同文件其它端点对齐：一律先按 `user_id` 取会话，
    取不到按 404 处理（不泄露会话是否存在）。
    """
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        raise HttpError(404, "会话不存在")
    # replay_events 走同步 Redis XRANGE：放进线程，避免阻塞事件循环。
    return await asyncio.to_thread(replay_events, session_id, last_event_id)


#: 「打回重写」评审意见拼接进 prompt 的字符上限（防整份评审淹没原提问）。
REVIEW_FEEDBACK_LIMIT = 4000


class RegenerateIn(Schema):
    """重生成 / 续写的请求体。

    ``from_message_id`` 可以是这一轮里的**任意一条**（提问 / 回答 / 工具行）：
    服务端按"同一轮"定位，不要求前端先算出是哪一栏。
    """

    #: 被操作的那条消息（点哪一栏就传哪一条）
    from_message_id: int
    #: ``regenerate`` = 重跑同一提问；``continue`` = 接着被中断的前缀继续写
    mode: str = "regenerate"
    #: 显式指定栏（只允许 1 个；不传则沿用它自己的 agent_kind）
    agents: list[str] | None = None
    #: 「打回重写」带上的该栏未通过评审意见（`[rubric_id] explanation` 列表）；
    #: 仅 `mode == regenerate` 且非空时拼到原提问后面，其它路径逐字不变。
    review_feedback: str = ""


@router.post("/sessions/{session_id}/regenerate")
@rate_limit(
    requests=_AGENT_SEND_RATE_LIMIT[0],
    window=_AGENT_SEND_RATE_LIMIT[1],
    key_func=_send_rate_key,
)
async def regenerate_message(request: Any, session_id: str, payload: RegenerateIn) -> Any:  # pragma: no cover
    """重生成 / 续写（SSE，与发消息同形）。

    **不新落用户消息**：复用原提问（``user_message_recorded=True``），轮次号也不增
    （``turn=target.turn_no``）——否则同一个问题会变成两轮，「第几轮」这个口径当场废掉。

    开流前先把这一轮同栏的旧回答标 ``metadata.superseded``（幂等），列表接口据此
    隐藏它们；消息行本身不删，审计仍能回溯「AI 当时说过什么」。
    """
    user_id = _user_id(request)
    lanes = [lane.strip() for lane in (payload.agents or []) if lane.strip()]
    if len(lanes) > 1:
        return _sse_response(
            iter([_sse(project_message("regenerate_multi_lane", message="重生成一次只能跑一栏，请点具体那一栏"))])
        )
    if payload.mode not in REPLAY_MODES:
        return _sse_response(
            iter([_sse(project_message("regenerate_bad_mode", message=f"未知的重放模式：{payload.mode}"))])
        )

    async def generator() -> AsyncIterator[bytes]:
        current = await get_session_record(session_id=session_id, user_id=user_id)
        if current is None:
            yield _sse(frame_for(SessionNotFoundError, detail={"session_id": session_id}))
            return
        try:
            target = await resolve_target(
                session=current,
                from_message_id=payload.from_message_id,
                mode=payload.mode,
                lane=lanes[0] if lanes else "",
            )
        except LookupError:
            # 定位失败是**可操作**的错误，但**不能把异常文本放进响应**（同上：CodeQL
            # 判 stack-trace-exposure）。这里按分支给固定文案，细节进日志。
            logger.info("重生成：消息不存在（session=%s msg=%s）", session_id, payload.from_message_id)
            yield _sse(project_message("regenerate_target_missing", message="找不到这条消息或它对应的提问"))
            return
        except SynthesisNotReplayableError:
            logger.info("重生成：目标是综合结论（session=%s msg=%s）", session_id, payload.from_message_id)
            yield _sse(project_message("regenerate_synthesis", message="综合结论请在综合工具条里点「重新生成」"))
            return
        except ValueError:
            logger.info("重生成：请求不可执行（session=%s msg=%s）", session_id, payload.from_message_id)
            yield _sse(project_message("regenerate_target_invalid", message="续写需要一条已有正文的回答"))
            return

        marked = await mark_superseded(session=current, turn_no=target.turn_no, lane=target.lane)
        # 清掉 pydantic-ai 结构化历史热缓存与跨进程缓存，避免重生成时把刚刚标作废的旧回答再喂回模型
        from asgiref.sync import sync_to_async

        from ..backends.pydantic_ai_history import clear_session_history

        await sync_to_async(clear_session_history, thread_sensitive=False)(session_id)
        logger.info(
            "重生成：session=%s turn=%s lane=%s mode=%s superseded=%s",
            session_id,
            target.turn_no,
            target.lane or "(无栏)",
            target.mode,
            len(marked),
        )
        prompt = continuation_prompt(target.prompt, target.prefix) if target.mode == MODE_CONTINUE else target.prompt
        # 打回重写：只跑该栏，把未通过 rubric 的意见拼进 prompt 让它按意见重写；
        # 截断到上限，避免整份评审淹没原提问（模型只会抓住最后几句话）。
        feedback = payload.review_feedback.strip()
        if target.mode == MODE_REGENERATE and feedback:
            prompt = f"{target.prompt}\n\n[评审意见·请按此重写本栏回答]\n{feedback[:REVIEW_FEEDBACK_LIMIT]}"
        completed = False
        regen_extra_meta: dict[str, Any] = {}
        if target.lane_label:
            regen_extra_meta["lane_label"] = target.lane_label
        if target.bot_id:
            regen_extra_meta["bot_id"] = target.bot_id
        if target.backend_kind:
            regen_extra_meta["backend_kind"] = target.backend_kind
        try:
            async for event in stream_chat(
                session=current,
                user_message=prompt,
                user_id=user_id,
                agent_kind=target.backend_kind or target.lane,
                lane_id=target.lane or None,
                model=target.model or None,
                knowledge_base_ids=target.kb_ids or None,
                extra_metadata=regen_extra_meta or None,
                # 复用原提问：不落用户消息、不重算标题
                user_message_recorded=True,
                # 同轮：新回答挂在原来的轮次下，不制造新的一轮
                turn=target.turn_no,
            ):
                if event.get("type") == "done":
                    completed = True
                # _stamped 的 record_frame 走同步 Redis：放进线程，避免阻塞事件循环。
                yield _sse(await asyncio.to_thread(_stamped, session_id, event))
        except SessionNotLiveError:
            # 与 ``send_message`` 同一条红线：**异常文本不进响应**。
            # 只要异常对象参与构造响应，CodeQL 的 py/stack-trace-exposure 就判 error
            # （本仓库已被拦过三次）；堆栈与分类由 logger 留档，律师只需要一句结论。
            logger.warning("重生成：会话已不在运行中（session=%s）", session_id, exc_info=True)
            yield _sse(project_message("session_not_live", message="本轮已结束，无法继续写入"))
        except PiError:
            logger.warning("重生成：模型进程异常（session=%s）", session_id, exc_info=True)
            yield _sse(project_message("pi_error", message="模型调用失败，请稍后重试"))
        except _REGENERATE_STREAM_ERRORS:
            logger.exception("重生成：流处理异常（session=%s）", session_id)
            yield _sse(project_message("stream_failed", message="流处理异常，请稍后重试"))
        if not completed and marked:
            # stream_chat 失败（prepare_context/auth_failed、PiError、未预期异常）不会
            # 产出新回答；不撤销 superseded 会让旧回答被列表永久隐藏而新回答不存在。
            await unmark_superseded(marked)
            logger.info(
                "重生成未产出新回答，已回滚 superseded 标记 session=%s turn=%s lane=%s rolled_back=%s",
                session_id,
                target.turn_no,
                target.lane or "(无栏)",
                len(marked),
            )

    return _sse_response(generator())


@router.post("/sessions/{session_id}/messages")
@rate_limit(
    requests=_AGENT_SEND_RATE_LIMIT[0],
    window=_AGENT_SEND_RATE_LIMIT[1],
    key_func=_send_rate_key,
)
async def send_message(  # pragma: no cover
    request: Any,
    session_id: str,
    payload: MessageIn,
) -> Any:
    """发消息并流式返回（SSE）。限流：每用户 20 次/分钟（RATE_LIMIT['AGENT_SEND_*'] 可覆盖）。"""
    user_id = _user_id(request)
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        return _sse_response(
            # 必须传可迭代对象：直接传 bytes 会被逐字节迭代成 int，
            # 前端收到的是一串十进制数字
            iter([_sse(frame_for(SessionNotFoundError, detail={"session_id": session_id}))])
        )

    async def generator() -> AsyncIterator[bytes]:
        # 会话对象在流式阶段重新取：ORM 实例带着数据库连接状态，
        # 跨到 StreamingHttpResponse 的异步迭代阶段可能已失效。
        current = await get_session_record(session_id=session_id, user_id=user_id)
        if current is None:
            yield _sse(frame_for(SessionNotFoundError, detail={"session_id": session_id}))
            return
        # 本轮参与方：``agents`` 显式优先，否则退回旧前端的 ``dual`` 开关。
        #
        # 编排层不认识具体 kind —— 加第 4、5 个 agent 时这里不需要改，注册进来
        # 就能选。两种请求体形态（``["pi"]`` / ``[{kind,model}]``）在这里归一成
        # ``AgentSpec``，下游只见一种形状（含每栏模型）。
        specs = normalize_agents(payload.agents)

        if len(specs) > MAX_ANSWERS:
            # 不静默截断：静默截断会让用户以为选中的都跑了，实际少跑了几个还看不出来。
            # ``detail`` 带上两个数：前端能直接说「最多 4 栏，你选了 6 栏」，
            # 不用从中文文案里再抠数字。
            yield _sse(
                frame_for(
                    TooManyAgentsError,
                    message=f"一次最多同时问 {MAX_ANSWERS} 个 agent，本轮收到 {len(specs)} 个",
                    detail={"requested": len(specs), "max": MAX_ANSWERS},
                )
            )
            return

        # 单栏直接走 stream_chat（少绕一层，且 done 的形态只有一处定义）。
        if len(specs) == 1:
            events = stream_chat(
                session=current,
                user_message=payload.message,
                user_id=user_id,
                agent_kind=specs[0].kind,
                model=specs[0].model,
                thinking_level=specs[0].thinking_level,
                # 同一次发送的重试复用同一个键：重复提交不建新一轮（见
                # ``record_user_message``）；空串 = 老客户端，不去重。
                idempotency_key=payload.idempotency_key,
            )
        elif specs or payload.dual:
            # ``specs=None`` + ``dual`` 走「会话默认 + 次选」（老客户端只发
            # ``dual: true``，见 ``multi.resolve_specs`` 的回落口径）。
            events = stream_multi(
                session=current,
                user_message=payload.message,
                user_id=user_id,
                specs=specs or None,
                idempotency_key=payload.idempotency_key,
            )
        else:
            events = stream_chat(
                session=current,
                user_message=payload.message,
                user_id=user_id,
                idempotency_key=payload.idempotency_key,
            )
        try:
            async for event in events:
                # _stamped 的 record_frame 走同步 Redis：放进线程，避免阻塞事件循环。
                yield _sse(await asyncio.to_thread(_stamped, session_id, event))
        except Exception as exc:
            # 走到这里说明异常穿过了整层编排（stream / multi 自己已把可预期错误
            # 转成 error 帧）——仍用投影而不是手写：来的是 ``LookupError``
            # （未知后端）还是上游 SDK 错误，前端需要那个 ``code`` 才能给出
            # 「换一栏」还是「稍后重试」的可执行建议。
            logger.exception("SSE 生成器异常")
            # 用 ``project_message``（吃**字符串**）而不是 ``errors.project``（吃异常对象）：
            # 只要异常对象参与构造响应，CodeQL 的 py/stack-trace-exposure 就判成
            # "堆栈可能进响应"（error 级，实测两次都被拦）；而这条路径也不需要细分类——
            # 能走到这里说明异常已穿过 stream/multi 的全部兜底，对律师只有一个结论：
            # 这一轮没跑成，稍后重试。分类与堆栈由上面的 logger.exception 完整留档。
            yield _sse(project_message("stream_failed", message="流处理异常，请稍后重试"))

    return _sse_response(generator())


@router.post("/sessions/{session_id}/steer", auth=None, response=SteerOut)
async def steer_running_session(  # pragma: no cover
    request: Any,
    session_id: str,
    payload: SteerIn,
) -> Any:
    """运行中插话：在当前 assistant turn 的工具调用之后、下次模型调用之前生效。

    P2-3 跨 Worker：Redis 路由表发现会话在其他 worker → HTTP 转发。
    用于「agent 写到一半发现要改方向」，不必停止重发。

    ``auth=None`` 不是去掉鉴权：:func:`_resolve_caller` 仍验 JWT/session，
    worker 转发则走 ``X-Internal-Token`` + ``X-Internal-User-Id``。
    """
    caller = await _resolve_caller(request, session_id=session_id, action="steer")
    session = await get_session_record(session_id=session_id, user_id=caller.user_id)
    if session is None:
        raise HttpError(404, "会话不存在")
    if not payload.message.strip():
        raise HttpError(400, "插话内容不能为空")

    # P2-3：跨 worker 转发。内部请求不再二次转发：路由表可能陈旧，
    # A→B→A 的回环会把 5s 超时叠起来；落到哪个进程就在哪个进程处理。
    if not caller.internal:
        target = await asyncio.to_thread(get_live_worker, session_id)
        if target:
            forwarded = await forward_steer_to_worker(session_id, payload.message, target, user_id=caller.user_id)
            if forwarded is not None:
                return SteerOut(**forwarded)

    try:
        # user_id 必传：插话里的 ``/skill:`` 要走 ``resolve_for_user`` 展开，
        # 不传就只能认内置技能（律师点名的个人/所内技能静默不生效）。
        disposition = await steer_session(session_id=session_id, message=payload.message, user_id=caller.user_id)
    except (SessionNotLiveError, PiError) as exc:
        raise _live_session_error(exc) from exc
    return _steer_out(disposition)


@router.post("/sessions/{session_id}/follow-up", auth=None, response=SteerOut)
async def follow_up_running_session(  # pragma: no cover
    request: Any,
    session_id: str,
    payload: SteerIn,
) -> Any:
    """追加一轮：agent 干完当前所有活后再跑这条（支持跨 worker 转发）。"""
    caller = await _resolve_caller(request, session_id=session_id, action="follow-up")
    session = await get_session_record(session_id=session_id, user_id=caller.user_id)
    if session is None:
        raise HttpError(404, "会话不存在")
    if not payload.message.strip():
        raise HttpError(400, "追加内容不能为空")

    if not caller.internal:
        target = await asyncio.to_thread(get_live_worker, session_id)
        if target:
            forwarded = await forward_follow_up_to_worker(session_id, payload.message, target, user_id=caller.user_id)
            if forwarded is not None:
                return SteerOut(**forwarded)

    try:
        disposition = await follow_up_session(session_id=session_id, message=payload.message, user_id=caller.user_id)
    except (SessionNotLiveError, PiError) as exc:
        raise _live_session_error(exc) from exc
    return _steer_out(disposition)


class AbortOut(Schema):
    """中止回执。``disposition``：``aborted``（已送达）/ ``not_running``（刚好已结束）。"""

    success: bool
    disposition: str


@router.post("/sessions/{session_id}/abort", auth=None, response=AbortOut)
async def abort_running_session(request: Any, session_id: str) -> Any:  # pragma: no cover
    """中止当前运行（用户点「停止」的服务端入口）。

    此前「停止」只断开 SSE，后端按 detached 继续跑完（见 ``chat/detached.py``）。
    这里调 :meth:`LiveBackendHandle.abort` 把取消送到真正在跑的后端；
    ``asyncio.CancelledError`` 由编排层按 ``cancelled`` 收尾，不是失败——
    ``abort()`` 只发取消信号、不 await 被取消的 ``run_task``，所以取消不会
    变成这个 HTTP 请求的 500。
    """
    caller = await _resolve_caller(request, session_id=session_id, action="abort")
    session = await get_session_record(session_id=session_id, user_id=caller.user_id)
    if session is None:
        raise HttpError(404, "会话不存在")

    if not caller.internal:
        target = await asyncio.to_thread(get_live_worker, session_id)
        if target:
            forwarded = await forward_abort_to_worker(session_id, target, user_id=caller.user_id)
            if forwarded is not None:
                return AbortOut(**forwarded)

    handle = await get_live_registry().get(session_id)
    if handle is None:
        raise HttpError(409, "会话当前没有运行中的对话")
    aborted = await handle.abort()
    return AbortOut(success=aborted, disposition="aborted" if aborted else "not_running")


@router.delete("/sessions/{session_id}/queue", auth=None, response=ClearQueueOut)
async def clear_session_queue(request: Any, session_id: str) -> Any:  # pragma: no cover
    """撤回已排队但尚未生效的插话 / 追加消息（「撤销」按钮，支持跨 worker 转发）。"""
    caller = await _resolve_caller(request, session_id=session_id, action="queue")
    session = await get_session_record(session_id=session_id, user_id=caller.user_id)
    if session is None:
        raise HttpError(404, "会话不存在")

    if not caller.internal:
        target = await asyncio.to_thread(get_live_worker, session_id)
        if target:
            forwarded = await forward_clear_queue_to_worker(session_id, target, user_id=caller.user_id)
            if forwarded is not None:
                return ClearQueueOut(**forwarded)

    messages = await clear_queue_session(session_id=session_id)
    return ClearQueueOut(success=True, messages=messages)


class MessageRatingIn(Schema):
    """律师对一条消息的反馈：``up`` / ``down``；``none`` = 撤销（删键）。"""

    rating: Literal["up", "down", "none"]


class MessageRatingOut(Schema):
    """反馈回执。``rating`` 是落库后的值，空串 = 已撤销（``metadata`` 里无该键）。"""

    message_id: int
    rating: str = ""


@router.post("/messages/{message_id}/rating", response=MessageRatingOut)
async def rate_message(request: Any, message_id: int, payload: MessageRatingIn) -> Any:
    """给一条已落库的消息点赞 / 点踩（``none`` 撤销）。

    归属看**消息所属会话**：别人的会话一律 404，不是 403——403 等于承认
    「这条消息存在」，是无成本的存在性探测。
    """
    message = await set_message_rating(message_id=message_id, user_id=_user_id(request), rating=payload.rating)
    if message is None:
        raise HttpError(404, "消息不存在")
    return MessageRatingOut(message_id=message.pk, rating=str((message.metadata or {}).get(RATING_METADATA_KEY, "")))
