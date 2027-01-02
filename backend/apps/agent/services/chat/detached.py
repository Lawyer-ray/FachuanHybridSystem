"""断线续跑：客户端走了，这一轮仍在后台跑完并落库。

## 为什么需要它

SSE 连接一断（关页面、切网络、按停止），``stream_chat`` 就停在它的 ``yield``
点收到 ``GeneratorExit``：原实现顺手 ``aclose()`` 后端事件流，等于**把还在跑
的那一轮掐死**。已经生成到一半的回答只剩「断开那一刻的增量」——律师刷新会话
看到的是一段被截断的话，模型刚才干完的工具活（检索、比对）也全丢了。而真实
语义应该是：「用户不看了」不等于「这轮白跑」：token 已经花掉、工具已经调过，
把结果落进历史，用户回来就能看到完整回答。

所以断开时不再 abort 后端，而是把**仍活着的事件流**交给一个后台任务继续消费到
自然结束，正常落库助手正文 / 工具消息 / ``AgentRun``（``status=ok``，助手消息
metadata 标 ``detached: true``）。

## 行为变更：点「停止」也会跑完

前端「点停止」在传输层就是断连，本轮**不区分**两种断开：按下停止后该轮仍会
在后台跑完并落库，只是不再有实时推送（前端需要刷新历史才看到）。真要做到
「停止 = 真停」，得让前端在断开前先显式调 abort 端点（本轮不做）。

## 边界：多栏断连**没有**任何一栏能保证续跑（2026-11-29 更正）

上面两节描述的是**单栏**：``stream_chat`` 直接被 SSE 循环迭代，断连时转发流还活着，
交接成立。**多栏（``multi.py``，N ≥ 2）不是这样**：``_close_round`` 先对每条 lane task
``task.cancel()``，取消落在栏 task 的 ``agen.__anext__()`` 里，``CancelledError`` 顺着
:meth:`DetachedTurn.watch` 包出来的转发流把包装流和后端流一起打死；
:func:`stream_is_live` 因此返回 ``False``，:meth:`hand_off` 根本不会被调用。
多栏断连 = **该轮到此结束**：每栏半截正文照样落库，标 ``truncated`` +
``finish_reason=cancelled`` + ``AgentRun.status=CANCELLED`` / ``error_kind=detached_cancelled``。

要让多栏也真能续跑，取消不能打穿 ``agen.__anext__()``（得把「取帧」拆成独立一条腿、
并把生成器所有权正式转交后台任务）——**没做**。所以任何「多栏断连后主栏会在后台
跑完」的措辞都是过期承诺，改前先读 ``multi.py`` 的「断连」一节。

## 落库规则只有一份

``DetachedTurn`` 既是主路径（``stream_chat`` 的 SSE 循环）的记账器，也是
detached 任务的记账器：事件记账、工具/压缩消息落库、助手正文与 ``AgentRun``
的收尾全在它身上。两条路径各抄一份必然漂移——metadata 键名、截断标记、
``memo`` 的写入时机，任何一处不一致，用户「断开时看到的」与「刷新后看到的」
就会不一样，且没有任何报错。

## 收发分离

``watch()`` 把后端事件流包成「先记账再转发」的异步生成器，SSE 循环只负责转发。
断开时**这一层包装**被交给后台任务继续迭代（它内部持有的后端流还是活的），
主路径从此不再碰它——两个任务同时迭代同一个生成器是禁止的，交接点在这里。

## 泄漏防线

- :data:`DETACHED_TIMEOUT_S`：detached 任务最长活 30 分钟，超时即取消并关流
  （半截回答照样落库，``status=error`` + ``truncated``）。没有这道闸，一次
  卡死的上游就是一条永久挂着的任务。
- 外部取消（uvicorn 优雅退出 / worker 回收 / ``asyncio.run`` 收尾）同理：半截
  回答落库为 ``error_kind=detached_cancelled`` + ``truncated``，**不能**记成
  ``ok``——那是每次部署都会发生的事，记错之后库里再也分不出「跑完的」与
  「被腰斩的」。
- 关流即释放：后端生成器的 ``finally`` 注销 ``live_sessions`` 登记、归还进程池
  槽位；这里再兜一次（只在登记的还是本轮那个句柄时才删，避免误删后来者）。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.utils import timezone

from apps.core.infrastructure.db_workers import parallel_db
from apps.core.infrastructure.pooled_http import release_request_slot

from ...backends import BackendError, StreamFrame
from ...models import AgentMessage, AgentSession
from ...pi.rpc_client import PiError
from ..live_sessions import get_live_registry, unregister_live_route
from ..memory_tasks import enqueue_extraction
from . import persist
from .citations import CitationCollector

logger = logging.getLogger(__name__)

#: detached 任务的最长存活时间（秒）。超时即取消并关流（半截回答照样落库）。
#:
#: 为什么是 30 分钟而不是几分钟：一轮里可能有多次工具调用 + 模型循环，长任务
#: 本来就慢；这里防的是**泄漏**（上游卡死、进程不回应），不是「跑太久」。取值
#: 与网关单轮的超时上限同一量级，不会误杀正常的长回答。
DETACHED_TIMEOUT_S = 1800.0

#: 超时被取消时记进 ``AgentRun.error_kind`` 的短码（与 ``stream.py`` 的几个
#: 短码同口径：只做聚合，不给律师看原文）。
DETACHED_TIMEOUT_KIND = "detached_timeout"
#: 续跑期间后端抛错时记进 ``AgentRun.error_kind`` 的短码。
DETACHED_ERROR_KIND = "detached_error"
#: 续跑被**外部取消**（进程退出 / worker 回收 / ``asyncio.run`` 收尾）时记进
#: ``AgentRun.error_kind`` 的短码。
#:
#: 为什么必须有这个码：``follow_ok`` 的初值是 ``True``，外部取消若只是上抛，
#: 收尾仍会把半截回答写成 ``finish_reason=ok`` / ``status=OK`` 且没有 ``truncated``
#: ——部署时每一次优雅退出都会发生，事后从库里完全看不出这一轮被腰斩。
DETACHED_CANCELLED_KIND = "detached_cancelled"

#: 续跑期间可以安全吞掉的异常（**不含** ``asyncio.CancelledError``：它必须上抛）。
#:
#: 为什么不用裸 ``except Exception``：仓库有棘轮门禁（棘轮只许下调），而且「什么都吞」
#: 会把 KeyboardInterrupt 之外的编程错误一起埋掉。这里枚举的是实打实会发生的四类：
#: 后端实现自己的错误族（:class:`BackendError`）、pi 子进程（:class:`PiError`）、
#: 进程/网络/文件（``OSError``），以及工具结果解析常见的内建错（``ValueError`` /
#: ``KeyError`` / ``TypeError``）与事件循环态错误（``RuntimeError``）。
_DETACHED_ERRORS: tuple[type[BaseException], ...] = (
    BackendError,
    PiError,
    OSError,
    RuntimeError,
    ValueError,
    KeyError,
    TypeError,
)

#: 收尾落库（``finish`` / ``_pull_backend_result``）可预期的异常族。
#:
#: 收尾失败必须留日志，不能再被 ``contextlib.suppress(Exception)`` 吞掉；
#: 未知异常不在此列，会照常上抛并由 :func:`_forget` 记日志。
_FINISH_ERRORS: tuple[type[BaseException], ...] = (
    *_DETACHED_ERRORS,
    AttributeError,
    DatabaseError,
    ImportError,
    LookupError,
    ValidationError,
)

#: 仍在跑的 detached 任务（强引用，防止 GC 提前回收；同时是「有没有泄漏」的
#: 观测面）。任务结束自己摘除。
_running: set[asyncio.Task[None]] = set()

#: 仍在跑的任务 → 它记账的那个 :class:`DetachedTurn`（唯一用途是**读**：
#: :func:`running_turns` 要从任务反查「这是哪个会话的第几轮、已经吐了多少字」）。
#:
#: 为什么要单开一张表：``_running`` 里只有 ``asyncio.Task``，任务本身不暴露
#: 这些事实；而订阅方（``GET /sessions/{id}/background``）一个字段也不能缺。
#: 本表**不参与调度**：删掉它 detached 续跑逐字不变，只是「后台还有什么在跑」
#: 这个视图会空。登记点因此只有 :meth:`DetachedTurn.hand_off` 一处、摘除在
#: :func:`_forget` 一处，不散在业务分支里。
_running_turns: dict[asyncio.Task[None], DetachedTurn] = {}


def running_tasks() -> frozenset[asyncio.Task[None]]:
    """当前仍在跑的 detached 任务快照（测试等待 / 运维观测用）。"""
    return frozenset(_running)


def running_turns() -> list[dict[str, Any]]:
    """当前仍在跑的 detached 轮次快照（只读；「后台还有什么在跑」的数据源）。

    Returns:
        ``[{run_id, session_id, agent, turn, started_at, answer_chars}]``，按开跑
        时刻升序（先开始的在前），最多与 ``_running`` 同量级。``started_at`` 是
        ISO 字符串（墙钟，可直接展示），``agent`` 是后端 kind，``turn`` 是轮次号，
        ``answer_chars`` 是已流出正文长度（粗粒度进度）。

    只在**当前进程**内有效：detached 任务与它锁在同一个事件循环里，跨进程的
    后台工作（django-q 子任务 / 任务式会话）由 ``services/background.py`` 另取。
    """
    found: list[tuple[float, dict[str, Any]]] = []
    for task in _running:
        turn = _running_turns.get(task)
        if turn is None:
            continue
        found.append(
            (
                turn.started,
                {
                    "run_id": turn.run_id,
                    "session_id": turn.session_id,
                    "agent": turn.agent_kind,
                    "turn": turn.turn_no,
                    "started_at": turn.started_at.isoformat(),
                    "answer_chars": turn.answer_chars,
                },
            )
        )
    found.sort(key=lambda pair: pair[0])
    return [item for _started, item in found]


class DetachedTurn:
    """一轮对话的事件记账 + 收尾落库（SSE 主路径与 detached 任务**共用**）。

    Args:
        session: 本轮会话。
        backend: 跑这一轮的后端实例（收尾事实按 ``run_id`` 存在它身上）。
        run_id: 本轮运行 id（``{session}:{kind}:{turn}``）。
        turn_no: 本轮轮次号（助手消息与 ``AgentRun`` 同值）。
        started: 本轮开始的 ``time.monotonic()``（时长口径与主路径一致）。
        user_id: 发起人（``AgentRun.user``）。
        model: 本轮**显式指定**的模型；后端回报真实模型后由 :meth:`finish` 覆盖。
        persist_assistant: 是否由本对象把助手正文写进 ``AgentMessage``（双答路径
            的次答传 ``False``：正文由调用方带 ``agent_kind`` 落库）。
        memo: 与 ``persist_assistant=False`` 配套的可变容器（``dual.StreamMemo``）。
    """

    def __init__(
        self,
        *,
        session: AgentSession,
        backend: Any,
        run_id: str,
        turn_no: int,
        started: float,
        user_id: int | None = None,
        model: str | None = None,
        persist_assistant: bool = True,
        memo: Any | None = None,
        lane_id: str | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> None:
        self.session = session
        self.session_id = str(session.session_id)
        self.backend = backend
        self.backend_kind = str(getattr(backend, "kind", "") or "")
        self.agent_kind = (lane_id or self.backend_kind).strip()
        self.extra_metadata = dict(extra_metadata or {})
        self.run_id = run_id
        self.turn_no = turn_no
        self.started = started
        self.user_id = user_id
        self.model = model
        self.persist_assistant = persist_assistant
        self.memo = memo

        # 记账状态（原先是 ``stream_chat`` 的局部变量，搬进来才能跨任务交接）
        self.parts: list[str] = []
        self.output_tokens = 0
        self.input_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.tool_calls = 0
        self.first_token_at: float | None = None
        self.citations = CitationCollector()
        self.work: dict[str, Any] | None = None

        # 终态（主路径的 except 分支 / detached 任务的异常处理都会写）
        self.follow_ok = True
        self.error_kind = ""

        # 交接状态
        self.detached = False
        #: 本轮落库的助手消息主键（主路径的 ``done.message_id`` 要用；
        #: 已交接给后台任务时恒 ``None``——那一轮没有客户端在等 done）。
        self.assistant_message_id: int | None = None
        self.task: asyncio.Task[None] | None = None
        #: 交接时抓到的 ``live_sessions`` 句柄（后端没登记 / 拿不到就是 ``None``）。
        self._live_handle: Any | None = None

    # ── 主路径用的转发流 ──────────────────────────────────────────────

    def watch(self, stream: AsyncGenerator[StreamFrame, None]) -> AsyncGenerator[StreamFrame, None]:
        """把后端事件流包成「先记账再转发」的流；SSE 循环只转发它产出的帧。

        返回的生成器就是**交接对象**：客户端断开时把它交给 :meth:`hand_off`，
        后台任务接着迭代同一个生成器（后端流还在它手里，仍是活的）。
        """
        return self._watched(stream)

    async def _watched(self, stream: AsyncGenerator[StreamFrame, None]) -> AsyncGenerator[StreamFrame, None]:
        try:
            async for event in stream:
                if event is None:
                    # 「本 tick 无事件」的让位信号要原样透传：SSE 循环借它把外部
                    # 总线里的审批事件推进来（漏掉它，审批卡会等到下一个真事件）。
                    yield None
                    continue
                extras = await self._absorb(event)
                yield event
                for extra in extras:
                    yield extra
        finally:
            # 后端那侧的收尾（注销 live session / 归还池槽）在它自己的 finally 里；
            # 这里只保证「本包装被关掉」时后端也被关掉。自然结束时是空操作。
            with contextlib.suppress(Exception):
                await stream.aclose()

    async def _absorb(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """记一帧账并按帧落库，返回需要**紧随其后**转发的附加帧（本轮新引用）。

        入参刻意收窄成 ``dict``：调用方 ``_watched`` 已经排掉了 ``None`` 让位 tick，
        这里再声明 ``StreamFrame``（``dict | None``）会让每个 ``event.get`` 都要
        先做一次类型收窄，mypy 的全量门（0 错）过不去。
        """
        kind = event.get("type")
        if kind == "delta":
            # delta 先入账再转发：生成器停在 yield 点被打断时，已送达的最后一段
            # 增量必须已经在落库缓冲里（原 ``stream_chat`` 的同款理由）。
            self.parts.append(str(event.get("content") or ""))
            self._mark_first_token()
        elif kind == "thinking":
            self._mark_first_token()
        elif kind == "usage":
            # pi 的精确计数：一轮里工具循环会产出多段 assistant，逐段累加
            self.output_tokens += int(event.get("output_tokens") or 0)
            self.input_tokens += int(event.get("input_tokens") or 0)
            self.cache_read_tokens += int(event.get("cache_read_tokens") or 0)
            self.cache_write_tokens += int(event.get("cache_write_tokens") or 0)
        elif kind == "tool_call":
            self.tool_calls += 1
        elif kind == "compaction" and event.get("phase") == "end":
            # 自动压缩完成：Django 消息表是回放权威，必须留痕；否则律师重开会话
            # 只看到 AI「失忆」，没有任何解释。
            await persist._persist_compaction_message(self.session, "自动压缩上下文")
        elif kind == "activity" and event.get("status") == "work" and self.backend_kind == "pydantic-ai":
            self.work = event.get("work")
        elif kind == "citations" and self.backend_kind == "pydantic-ai":
            self.citations.accept(event["citations"])
        elif kind == "tool_result":
            # 工具结果也带 agent_kind：双答时两栏的证据必须能对回各自的栏
            await persist._persist_tool_message(self.session, event, self.agent_kind, turn_no=self.turn_no)
            # 检索类工具结果 → 本轮新增引用（一次工具调用一帧，只带新增）。
            # ``is_error`` 的结果不产引用：失败调用的 result 是错误文案，里面不会
            # 有命中，强行解析只会造出没有来源的角标。
            if not event.get("is_error") and self.backend_kind != "pydantic-ai":
                new_refs = self.citations.ingest(
                    tool_name=str(event.get("name") or ""),
                    result=event.get("result"),
                )
                if new_refs:
                    return [
                        {
                            "type": "citations",
                            "citations": self.citations.wire(new_refs),
                            "agent": self.agent_kind,
                            "run_id": self.run_id,
                        }
                    ]
        return []

    def _mark_first_token(self) -> None:
        """记首个 token 的时刻（TTFT 的分子；``delta`` 与 ``thinking`` 谁先到算谁）。"""
        if self.first_token_at is None:
            self.first_token_at = time.monotonic()

    # ── 只读派生（「后台还有什么在跑」视图用，不参与本轮任何行为） ──────────

    @property
    def started_at(self) -> datetime:
        """本轮开始的**墙钟**时刻。

        ``started`` 是 ``time.monotonic()``（算时长用），不能直接给用户看，也不能
        落库；这里按「现在 - 已跑时长」换算回墙钟。不新存一个 ``datetime`` 字段
        的原因：那样两处时间戳迟早会不一致（一处忘更新就是错的进度）。
        """
        return timezone.now() - timedelta(seconds=time.monotonic() - self.started)

    @property
    def answer_chars(self) -> int:
        """已流出的正文长度（「后台跑到哪了」的粗粒度进度；不含 thinking / 工具结果）。"""
        return len("".join(self.parts))

    # ── 断开交接 ──────────────────────────────────────────────────────

    def hand_off(self, events: AsyncGenerator[StreamFrame, None]) -> None:
        """客户端断开：把仍活着的转发流交给后台任务跑完（本函数不 await）。

        Args:
            events: :meth:`watch` 产出、正被 SSE 循环迭代的那个生成器。调用方
                必须保证此后不再迭代它（主路径的 ``async for`` 已经抛出，天然满足）。

        双答路径的次答（``persist_assistant=False``）**不该被交接**：续跑跑完的
        那一段正文没有读者（落库权在调用方，``memo`` 才有人看），却照样占一个
        池槽 + 真实 token——``stream_chat`` 因此给这些栏传 ``detachable=False``。
        这里仍兜底把**已经流出的正文**快照进 ``memo``：万一有人交接了带 ``memo``
        的栏，调用方的断连补落库至少还能拿到半截，而不是「一行都没有」。

        多栏的主栏（``detachable=True``）同上：取消已经把转发流打死了，调用方的
        :func:`stream_is_live` 先拦住，根本走不到这里（见模块说明的「边界」）。
        """
        self.detached = True
        if self.memo is not None:
            self.memo.parts = list(self.parts)
        self.task = asyncio.create_task(
            persist.run_background_db(self._run, events), name=f"agent-detached:{self.run_id}"
        )
        _running.add(self.task)
        _running_turns[self.task] = self
        self.task.add_done_callback(_forget)
        # 延迟导入：running_registry 在模块级读本模块的 DETACHED_TIMEOUT_S，
        # 模块级互相 import 会成环。
        from ..running_registry import register_turn

        # 跨 worker 可见（本进程快照只有本 worker 读得到，见 running_registry）
        register_turn(self.run_id, self.session_id, self.agent_kind, self.turn_no, self.started_at.isoformat())
        logger.info(
            "客户端已断开，本轮转后台续跑 session=%s run=%s 已流出 %s 段",
            self.session.pk,
            self.run_id,
            len(self.parts),
        )

    async def _run(self, events: AsyncGenerator[StreamFrame, None]) -> None:
        """后台消费到自然结束（或超时），然后正常收尾落库。"""
        drained_ok = False
        try:
            self._live_handle = await self._live_snapshot()
            await asyncio.wait_for(self._drain(events), timeout=DETACHED_TIMEOUT_S)
            drained_ok = True
        except TimeoutError:
            # 半截回答照样落库（status=error + truncated），只是不再等下去
            self.follow_ok = False
            self.error_kind = DETACHED_TIMEOUT_KIND
            logger.warning(
                "detached 续跑超时 %ss，已取消 session=%s run=%s", DETACHED_TIMEOUT_S, self.session.pk, self.run_id
            )
        except asyncio.CancelledError:
            # 进程退出等外部取消：不再往下跑，但收尾仍走 finally。
            #
            # **必须在这里改口供**：收尾固定传 ``cancelled=False``（这一轮不是
            # 用户按的停止），截断标记只认 ``follow_ok``。不动 ``follow_ok``
            # 的话，半截回答会被记成 ``finish_reason=ok`` / ``status=OK`` /
            # 无 ``truncated``——部署时每次优雅退出都会发生。
            self.follow_ok = False
            self.error_kind = DETACHED_CANCELLED_KIND
            raise
        except _DETACHED_ERRORS:
            # 后端在续跑期间出错：只留日志。此时 SSE 生成器早已关闭，没有任何
            # 通道能告诉用户——**不要**往外抛，否则事件循环会刷
            # "Task exception was never retrieved"。
            self.follow_ok = False
            self.error_kind = DETACHED_ERROR_KIND
            logger.exception("detached 续跑失败（只留日志）session=%s run=%s", self.session.pk, self.run_id)
        finally:
            if not drained_ok:
                # 未列入 ``_DETACHED_ERRORS`` 的异常（httpx.HTTPError / AttributeError /
                # ValidationError…）会绕过上面的 except 直接进 finally：不在这里改口供，
                # finish 会按 follow_ok 初值 True 把半截回答记成 ok / 无 truncated。
                if not self.error_kind:
                    self.error_kind = DETACHED_ERROR_KIND
                    logger.warning(
                        "detached 续跑异常结束（只留日志）session=%s run=%s",
                        self.session.pk,
                        self.run_id,
                        exc_info=True,
                    )
                self.follow_ok = False
            try:
                with contextlib.suppress(Exception):
                    await events.aclose()
                with contextlib.suppress(Exception):
                    await self._release_live()
            finally:
                # 取消也可能落在关流/注销期间，仍要保住已经收到的回答。
                try:
                    await self.finish(cancelled=False, follow_ok=self.follow_ok, error_kind=self.error_kind)
                except _FINISH_ERRORS:
                    logger.exception("detached 收尾落库失败 session=%s run=%s", self.session.pk, self.run_id)

    async def _drain(self, events: AsyncGenerator[StreamFrame, None]) -> None:
        """把转发流抽干（记账与逐帧落库都在流内部完成，这里只负责推进）。"""
        # 循环变量用裸 `_`：`_event` 会被 CodeQL 报 py/unused-loop-variable
        # （不认为下划线前缀等于「故意不用」），裸 `_` 是公认的丢弃写法。
        async for _ in events:
            # 断连后不再有 ASGI send 帧为工具消息归还连接。
            await release_request_slot()

    async def _live_snapshot(self) -> Any | None:
        """抓本轮的 ``live_sessions`` 句柄（拿不到返回 ``None``，不报错）。"""
        try:
            return await get_live_registry().get(self.session_id)
        except (OSError, RuntimeError, AttributeError, LookupError):
            logger.warning("detached 读取 live_sessions 失败（不影响续跑）session=%s", self.session_id, exc_info=True)
            return None

    async def _release_live(self) -> None:
        """兜底注销 ``live_sessions`` 登记（正常路径由后端 finally 自己注销）。

        只删**交接时抓到的那个句柄**：期间可能有新的一轮登记进来，按 session
        直接清会把它误删（后端下一次插话就找不到进程）。
        """
        if self._live_handle is None:
            return
        registry = get_live_registry()
        await registry.unregister(self.session_id, self._live_handle)
        unregister_live_route(self.session_id)

    # ── 收尾落库 ──────────────────────────────────────────────────────

    def owns_finish(self) -> bool:
        """这次收尾该不该由调用方执行（交接后只有 detached 任务自己可以落库）。"""
        return not self.detached or asyncio.current_task() is self.task

    async def finish(
        self,
        *,
        cancelled: bool,
        follow_ok: bool,
        error_kind: str,
    ) -> tuple[str | None, int | None, int | None]:
        """收尾：取后端收尾事实 → 落 ``AgentRun`` → 落助手正文 → 记忆抽取入队。

        主路径（``stream_chat`` 的 ``finally``）与 detached 任务都走这一个函数：
        落库规则只此一份（metadata 键、截断标记、shield 语义、``memo`` 写入时机）。

        Returns:
            ``(实际模型, 上下文已用, 上下文窗口)``——主路径的 ``done`` 帧要用
            后者，所以由收尾把这三项交回去（拿不到就是 ``None``，不编造 0）。
        """
        if not self.owns_finish():
            # 已交接给后台任务：主路径只让路。这里再写一遍会造出**第二条**
            # 「被截断」的助手消息，历史里同一轮就有两份回答。
            return self.model, None, None

        # 先在原 task 判定落库权，再整体保护记账和正文；不能只 shield 最后一次
        # acreate，否则在写 AgentRun 时被取消就丢了正文。续跑已有自己的 ORM 线程。
        if cancelled:
            await release_request_slot()
            return await persist.await_cleanup(persist.run_background_db(self._save, cancelled, follow_ok, error_kind))
        return await persist.await_cleanup(self._save(cancelled, follow_ok, error_kind))

    async def _save(
        self, cancelled: bool, follow_ok: bool, error_kind: str
    ) -> tuple[str | None, int | None, int | None]:
        used_model, context_used, context_total = await self._pull_backend_result()

        # 运行记录落库（成功 / 取消 / 出错三态都记）。
        # 只记成功等于把最贵的失败藏起来：用户按停止时模型可能已跑了大半
        # token，网关超时重试三次也是真金白银。
        await persist._record_run(
            session=self.session,
            user_id=self.user_id,
            model=used_model,
            # 这一轮**实际**用的后端（不是会话默认的那个）：多答一轮会同时落 N
            # 条记录，缺了它账上只能按模型名反猜哪条属于哪一栏。
            agent_kind=self.agent_kind,
            cancelled=cancelled,
            error_kind=error_kind,
            turn_no=self.turn_no,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            tool_calls=self.tool_calls,
            duration_ms=int((time.monotonic() - self.started) * 1000),
            context_used_tokens=context_used,
            context_total_tokens=context_total,
        )

        # 助手文本落库放在收尾：取消/出错路径已流出的部分回答同样要保住。
        assistant_text = "".join(self.parts).strip()
        assistant_metadata: dict[str, Any] = {}
        if not assistant_text and self.work and (self.work.get("artifacts") or self.work.get("renewal")):
            assistant_text = "已保留本轮工作记录，请查看下方详情。"
        if assistant_text:
            assistant_metadata = {"model": used_model or "", **self.extra_metadata}
            if self.work:
                assistant_metadata["work"] = self.work
            if self.output_tokens > 0:
                assistant_metadata["output_tokens"] = self.output_tokens
            if cancelled or not follow_ok:
                assistant_metadata["truncated"] = True
            if self.detached:
                # 「用户没看，这一轮是后台跑完的」：前端/运维据此区分「用户看着
                # 跑完」与「断了之后补上的」，别把后者算成延迟劣化。
                assistant_metadata["detached"] = True
            # "这轮怎么结束的"落库：历史回放（重开会话 / 第二天再看）拿不到 SSE，
            # 只有这一份记录。前端 ``turn-actions.canContinue`` 靠它判断「能不能
            # 继续生成」，旧实现只能看 ``truncated``，而「降级」与「取消」在
            # ``truncated`` 里长得一模一样。
            #
            # 值是 ``FinishReason``（与 ``done.finish_reason`` 同一枚举）：
            # ``cancelled`` 只可能出现在这里——客户端断开时生成器已被关闭，
            # 根本没有通道发 ``done``（见 ``sse_types.WIRE_UNREACHABLE``）。
            #
            # 多答路径（``multi.py``）会在整轮结束后用**轮级**结论覆盖这个值：
            # 单栏视角说 ok 的那一栏，可能同轮的另一栏已经炸了（轮级 = degraded）。
            assistant_metadata["finish_reason"] = lane_finish_reason(cancelled=cancelled, follow_ok=follow_ok)
            # 分栏用量落库：``turnStatsByLane`` 原本只在内存、每轮清空，于是
            # 「哪一栏更贵更慢」这个多答的核心卖点刷新就没了。键是后端 kind
            # （多答时每栏各存自己那条消息，单栏也存一条）。
            assistant_metadata["usage_by_lane"] = {
                self.agent_kind: {
                    "output": self.output_tokens,
                    "input": self.input_tokens,
                    "cache_read": self.cache_read_tokens,
                    "cache_write": self.cache_write_tokens,
                }
            }
            # TTFT：拿不到（后端一个 token 事件都没发：出错 / 秒退）就不写这个键，
            # **不编造 0**——0ms 首字是一个不可能的数，写进去会污染性能对比。
            if self.first_token_at is not None:
                assistant_metadata["ttft_ms"] = max(0, int((self.first_token_at - self.started) * 1000))
            # 本轮全部引用落库：历史回放（刷新 / 第二天再看）拿不到 SSE 的
            # ``citations`` 帧，只有这份 metadata 能重建正文里的角标与来源卡。
            if self.citations.all:
                assistant_metadata["citations"] = self.citations.wire()
        if self.memo is not None:
            # 交回调用方落库（persist_assistant=False）：正文与 metadata 都要给，
            # 否则调用方只能自己重算一遍 token 与截断标记，两处必然漂移。
            self.memo.parts = list(self.parts) if self.parts else ([assistant_text] if assistant_text else [])
            self.memo.metadata = assistant_metadata
        if assistant_text and not self.persist_assistant:
            logger.debug("助手正文交由调用方落库 session=%s run=%s", self.session_id, self.run_id)
        elif assistant_text:
            try:
                message = await AgentMessage.objects.acreate(
                    session=self.session,
                    role=AgentMessage.Role.ASSISTANT,
                    content=assistant_text,
                    metadata=assistant_metadata,
                    # 单后端轮次也标注来源：历史回放要靠它区分双答轮次的两栏与
                    # 普通轮次的一条（空串 = 引入本字段前的旧数据）。
                    agent_kind=self.agent_kind,
                    turn_no=self.turn_no,
                )
                self.assistant_message_id = message.pk
                if self.memo is not None:
                    # 主键交回调用方：多答要用它把**轮级** finish_reason 写进这一行。
                    self.memo.message_id = message.pk
            except DatabaseError:
                logger.warning("助手消息落库失败", exc_info=True)

        # 会话收尾后异步抽取个人记忆（→ pending，等律师确认）。
        #
        # 为什么在这里而不是 pi 扩展里：本系统每请求起一个 pi 进程、用完即关，
        # 取消路径走 ``abort_running=True``，``session_shutdown`` 不保证干净触发；
        # 且 pi core 等 shutdown handler 无超时，同步调 LLM 会把关闭拖死。
        # 取消的运行同样入队：用户按停止不代表前面说的偏好不值得记。
        try:
            await parallel_db(enqueue_extraction)(self.session_id)
        except (DatabaseError, OSError, RuntimeError, ValueError):
            logger.warning("记忆抽取入队失败（不影响对话）", exc_info=True)

        return used_model, context_used, context_total

    async def _pull_backend_result(self) -> tuple[str | None, int | None, int | None]:
        """按 ``run_id`` 向后端取收尾事实（实际模型 / 上下文水位）。

        异步生成器的 return 值取不到，而后端在 done 之前就已把它写好。后端没
        实现 ``result_for`` 时保持缺省值（模型 = 本轮显式指定的那个，可能
        ``None``；水位 ``None``），不编造数据。
        """
        result_for = getattr(self.backend, "result_for", None)
        try:
            result = result_for(self.run_id) if result_for is not None else None
        except _FINISH_ERRORS:
            # 后端取收尾事实的代码抛错不能拖垮整次收尾（否则 AgentRun 与助手正文
            # 都不会落库）：降级为缺省值并留 warning。
            logger.warning("读取后端收尾事实失败（降级为缺省值）run=%s", self.run_id, exc_info=True)
            result = None
        if result is None:
            return self.model, None, None
        # 实际用的模型与水位都要回写：SessionOut 如实回报（客户端不再传模型），
        # done 事件与 AgentRun 也要用同一个值（两处不一致会让成本对不上账）。
        used_model = result.model
        if used_model and used_model != self.session.llm_model:
            try:
                await AgentSession.objects.filter(pk=self.session.pk).aupdate(llm_model=used_model)
            except DatabaseError:
                logger.warning("回写会话模型失败（不影响收尾）session=%s", self.session_id, exc_info=True)
        return used_model, result.context_used, result.context_total


def lane_finish_reason(*, cancelled: bool, follow_ok: bool) -> Any:
    """单栏视角的「这轮怎么结束的」——**唯一**实现在 ``stream.py``。

    ``cancelled`` 只在落库 metadata 里出现：客户端断开时生成器已被关闭，没有
    通道发 ``done``（见 ``sse_types.WIRE_UNREACHABLE``）。
    """
    from .stream import _lane_finish_reason  # 延迟导入：stream 在模块级 import 本模块

    return _lane_finish_reason(cancelled=cancelled, follow_ok=follow_ok)


def stream_is_live(events: AsyncGenerator[StreamFrame, None]) -> bool:
    """这条转发流还能不能被接手迭代（:meth:`DetachedTurn.hand_off` 的前置条件）。

    判据是 ``ag_frame``：生成器跑完或 ``aclose()`` 之后它变成 ``None``，此后再
    ``__anext__()`` 只会立刻抛出 ``StopAsyncIteration``。

    为什么必须判：多栏断连时 ``_close_round`` 取消每一栏的 task，取消落在栏 task
    的 ``agen.__anext__()`` 里，``CancelledError`` 顺着 :meth:`DetachedTurn.watch`
    的包装流把**包装流和后端流一起打死**。照旧交接的话后台 ``_drain`` 抽一个死
    生成器，0 帧秒退，收尾却按 ``follow_ok`` 的初值把半截正文写成
    ``finish_reason=ok`` / ``AgentRun.status=OK`` 且没有 ``truncated``——库里再也
    分不出「跑完的」与「被腰斩的」。
    """
    # ``AsyncGenerator`` 协议没声明 ``ag_frame``（CPython 的 async_generator 类型才有）；
    # 「已结束」的判据就是它变成 None，所以按属性取。
    return getattr(events, "ag_frame", None) is not None


def _forget(task: asyncio.Task[None]) -> None:
    """detached 任务结束：摘除强引用；异常只留日志（已无响应通道可报）。"""
    _running.discard(task)
    turn = _running_turns.pop(task, None)
    if turn is not None:
        from ..running_registry import unregister_turn  # 延迟导入：见 hand_off 的说明

        unregister_turn(turn.run_id)
    if task.cancelled():
        logger.info("detached 任务被取消")
        return
    exc = task.exception()
    if exc is not None:
        logger.warning("detached 任务异常结束", exc_info=exc)
