"""DeepSeek Harness 后端：把「同步 SDK 跑一轮 → 吐 SSE 事件」接成 ``AgentBackend``。

## 本模块管什么

从 ``_HarnessPool.acquire(...)`` 到本轮最后一个事件。三处必须自己造的东西：

1. **同步 → 异步桥**：SDK 是同步阻塞的（``Session.run()`` 一直到本轮结束才返回），
   增量事件只能从 ``on_notification`` 回调拿。编排层是 async 的，所以要把回调
   桥成 ``AsyncGenerator``（见 :class:`_NotificationBridge`）。
2. **事件翻译**：dsh 的 notification → ``sse_types.py`` 的 12 种契约事件
   （见 :meth:`DshBackend._translate`）。
3. **审批接收（未接线，见下）**：``approval_requests=True`` 后 runtime 会把
   ``approval/request`` 塞进 ``client.next_request()`` 的队列，必须有人持续抽走
   并 reply，否则运行时会一直等（见 :class:`_ApprovalPump`）。本栏**不传**这个
   开关，泵也不启动。

**不接管**（留在编排层 ``services/chat/stream.py``）：铸造用户凭证、落库、
事件总线订阅、用户文案翻译。边界与 ``pi_backend`` 完全一致，理由见 ``base.py``。

## 审批：本栏没有人工审批闸门（事实，不是待办）

``approval_requests`` **从未传 ``True``**（``dsh_config.sdk_kwargs()`` 里没有这个
键），所以 runtime 不会把 ``approval/request`` 发给我们，allow/deny 由 dsh
runtime **自带的 answerer** 决定。本栏因此**没有**人工审批闸门，前端也不该为
dsh 渲染审批卡（``capabilities.approval`` 如实声明 ``False``，见下）。

高危调用的**强制闸门在 MCP 服务端**（``tool_approval_gate``）：它拦在工具真正
执行的那一侧，与用哪个 agent 后端无关，dsh / pi 都绕不过去。

:class:`_ApprovalPump` 只在 :data:`_APPROVAL_WIRED` 为真时才 ``start()``。它里面
那条「收到审批请求即回 ``rejected``」的分支当前**收不到任何请求**——那是接线
完成后的落点，不是运行中的兜底。翻常量前必须同时把 ``approval_requests=True``
传进 ``DeepSeekHarnessConfig``，理由与挂死风险见 :data:`_APPROVAL_WIRED`。

泵启用后，非审批类请求（``user-question/ask`` 等）必须 ``respond_error`` 清掉：
不回的请求会让运行时永远挂起（实测表现为整轮卡到超时）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from asgiref.sync import sync_to_async

from ..errors import project_message
from .base import BackendCapabilities, BackendError, BackendErrorKind, RunContext, SkillDelivery, StreamFrame
from .concurrency_gate import ConcurrencyGate

# 纯翻译函数住在 ``dsh_translate.py``（无 IO、无 self、无实例状态）。这里按**原名**
# re-export：``tests/ci/unit/agent/test_dsh_backend.py`` 与 ``test_agent_error_codes.py``
# 从本模块 import 这些名字，搬动不该改调用路径。依赖方向只有本模块 → dsh_translate。
from .dsh_translate import (
    _log_unmapped,
    _tool_call_arguments,
    _tool_result_text,
    _translate_assistant_message,
    _translate_usage,
)

logger = logging.getLogger(__name__)

# 顶层 import 而不是延迟 import：本模块只能被 ``builtin.ensure_registered``
# **在 SDK 可用时**才导入（那里做 try/ImportError 判断）。若这里再延迟 import，
# 每次发事件都要多一次 ``import`` 查字典，且「SDK 没装」的失败点会从 import
# 边界漂到 stream 里——那时已经建好会话、铸好凭证，回滚代价大得多。
from deepseek_harness import DeepSeekHarness, DeepSeekHarnessConfig
from deepseek_harness.errors import JsonRpcError, SdkProtocolError
from deepseek_harness.models import Notification

from .result_store import BoundedResultStore

#: 审批接线是否完成。``False`` = 本栏**没有人工审批闸门**：``approval_requests``
#: 从未传 ``True``，runtime 不发 ``approval/request`` 给我们，allow/deny 由 runtime
#: 自带的 answerer 决定；高危调用的强制闸门在 MCP 服务端（``tool_approval_gate``）。
#: 所以 :class:`_ApprovalPump` 不 ``start()``，它那条 ``rejected`` 分支收不到请求。
#:
#: **翻成 ``True`` 时必须同一次改动里把 ``approval_requests=True`` 传进
#: ``DeepSeekHarnessConfig``**（``dsh_config.DshProviderConfig.sdk_kwargs()``，
#: 本文件之外）：只开泵不传开关，泵阻塞等一个永远不来的请求；只传开关不开泵，
#: runtime 侧 ``await`` 答案**没有超时**，整轮会**永久挂死**（不是超时报错）。
#: 同时要把 :meth:`_ApprovalPump._handle` 里的 stub 换成 ``request_approval()``
#: 调用并补测试。
_APPROVAL_WIRED = False

#: 本模块会主动 reply 的请求方法；其余方法一律 ``respond_error`` 掉，绝不静默丢弃
#: （见模块 docstring）。
_APPROVAL_METHODS = frozenset({"approval/request"})

#: 无用户可见内容、但**属于已知语义**的通知方法（不该透传成 ``unknown``）。
#: ``session.status`` 是会话忙碌/空闲切换，``session.query.completed`` 是一次查询
#: 的收尾——两者的信息已由 ``run()`` 的返回值表达，再产事件只会让前端多出空 activity。
_SILENT_METHODS = frozenset({"session.status", "session.query.completed"})

#: 同上，按 ``session.event`` 里的 ``event.type`` 判定。
#:
#: 两类：
#: 1. ``agent/inbox/spliced`` —— 本轮 prompt 的入队回执（见 ``api.py`` 的
#:    ``_is_inbox_receipt``），没有正文。
#: 2. **生命周期事件** —— 实测一次普通对话会带 5 条这样的事件
#:    （``turn/start`` / ``step/start`` / ``step/end`` / ``user/message`` /
#:    ``request/header``）。它们对前端没有任何意义（``streaming.ts`` 落到
#:    ``default`` 分支丢弃），但在双答里会**翻倍占带宽**，还会在日志里刷成
#:    ``unknown`` 噪音、掩盖真正未翻译的新事件类型。
#:
#: 这里刻意用白名单而不是「凡不认识的都不发」：新事件类型如果是**内容**
#: （譬如 dsh 以后加了增量 token），必须能漏出来被我们看见并补翻译，
#: 而不是被静默吞掉。
_SILENT_EVENT_TYPES = frozenset(
    {
        "agent/inbox/spliced",
        "turn/start",
        # 注意：turn/end **不在此列** —— 它在下面有专门分支（reason.kind=="error"
        # 要报成 error），放进静默集合会让人误以为「结束一律不转发」，而实际上
        # 那个分支在静默检查**之前**就已 return，根本走不到这里。
        "step/start",
        "step/end",
        "user/message",
        "request/header",
        "request/context",
        "system/message",
    }
)

#: 默认容量：同时能跑的 dsh 轮次（线程池）/ 本进程持有的子进程（池）/ 全机并发
#: 闸门。dsh 一轮就是一个常驻子进程，线程只是「阻塞等待」，不占 CPU；默认取 8
#: 与 pi 侧进程池默认（4）同量级留余量。
_DEFAULT_MAX_RUNNING = 8

#: 容量环境变量。多 worker 部署共用同一个 Redis 闸门时，它同时是**全机**上限。
MAX_RUNNING_ENV = "FACHUAN_DSH_MAX_RUNNING"

#: 全机并发闸门的名字（Redis 键 ``fachuan:concurrency:dsh_harness``）。
_GATE_NAME = "dsh_harness"


def _max_running_from_env() -> int:
    """读 ``FACHUAN_DSH_MAX_RUNNING``；缺失 / 非整数 / 小于 1 回落默认值。

    刻意**每次调用现读**而不是模块级常量：常量在 import 时就冻死了，测试没法覆盖，
    运维改 env 也要记得 reload 才生效。读一次 env 只是一次字典查表。
    """
    raw = (os.environ.get(MAX_RUNNING_ENV, "") or "").strip()
    if not raw:
        return _DEFAULT_MAX_RUNNING
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r 不是整数，回落默认 %d", MAX_RUNNING_ENV, raw, _DEFAULT_MAX_RUNNING)
        return _DEFAULT_MAX_RUNNING
    return max(1, value)


#: 一轮结束后等待队列排空的超时（秒）。SDK 在 ``RunResult`` 返回前已经把本轮
#: 的通知全部投递给 ``on_notification``，但 ``call_soon_threadsafe`` 的投递与
#: 生成器侧的 ``await queue.get()`` 之间有一次线程切换，给一点余量。
_DRAIN_TIMEOUT_SECONDS = 2.0

#: 单轮运行结束的哨兵：放进事件队列表示「run 已返回（或抛异常）」。
_DONE = object()

#: 工具结果文本的截断上限（字）。与 ``pi/bridge.py`` 的 ``_RESULT_PREVIEW_LIMIT``
#: 同值是**必须**而不是巧合：``services/chat/citations.py`` 的
#: ``_salvage_prefix_objects`` 按「结果前 2000 字」写了解析兜底（半截 JSON 只解码
#: 完整的前缀对象，绝不接受半个对象）。两条通道截断长度一旦不同，同一份
#: ``search_cases`` 结果会一边出引用、一边一条都出不来。
_TOOL_RESULT_PREVIEW_LIMIT = 2000


@dataclass(frozen=True)
class DshRunResult:
    """一轮跑完后交回编排层的事实（与 ``PiRunResult`` 同构，便于编排层统一处理）。

    ``model`` 只有解析成功才有值；``context_used`` / ``context_total`` **恒为
    ``None``**：dsh SDK 仍未暴露会话水位/上下文窗口统计（``Session`` 只有
    ``run`` / ``get_working_directory``，runtime 里那句 ``stats not available``
    就是它自己的话）。编造 0 会让前端显示「上下文已满」，所以如实留空。
    **成本不在这里**：token 用量已从 ``assistant/message`` 的 ``data.usage`` 逐次
    上报（见 :meth:`DshBackend._translate_usage`），那是每次模型调用的用量，不是
    会话水位——两者别再混为一谈。
    """

    model: str | None
    context_used: int | None = None
    context_total: int | None = None


class _HarnessPool:
    """``(user_id, session_id)`` → ``DeepSeekHarness`` 的进程内池。

    ## 为什么不能全局单例

    ``DeepSeekHarness`` 持有一个 runtime 子进程与一份 ``DSH_HOME``。全局单例意味着
    所有律师共用一个子进程与一个 home 目录：

    - 串号：某个会话的 ``session_id`` 在同一进程里跨用户可见；
    - 阻塞互斥：``Session.run()`` 是同步阻塞的，一个长回合会把别人的请求排在后面。

    pi 的 ``pool.py`` 注释里踩过同一个坑（进程内状态按会话隔离），这里不重犯。

    ## 为什么键里要有 ``user_id``

    仅按 ``session_id`` 索引时，两个不同用户拿同一个 session_id（历史数据回填、
    前端构造）会共享子进程与 dsh home。加上 ``user_id`` 后这种碰撞只会退化为
    「多开一个进程」，不会串号。

    ## 上限（两层，缺一不可）

    :func:`_max_running_from_env`（env ``FACHUAN_DSH_MAX_RUNNING``，默认 8）同时是
    三者：线程池的 ``max_workers``、本类的 ``max_size``、:class:`ConcurrencyGate`
    的容量。``max_size`` 只管**本进程**的在飞子进程（含后台关闭中的），闸门把同一
    上限铺到**整个集群**（Redis ZSET 租约；无 Redis 时退化为进程内信号量）——
    少了它，多 worker 部署下每个 worker 各 8 个子进程，全机就没有上限了。
    子进程比线程贵得多（每个是一份 node runtime），所以超出即拒绝（``BUSY``），
    不排队——排队会把用户拖到超时都看不到反馈，而 dsh 只是可选后端，快速失败让
    用户切回 pi 体验更好。

    ## 池位与闸门配额一一对应

    每个成功 ``acquire`` 占住一格闸门，只有三种出口会还回去：``release`` 成功 pop
    掉一个 harness、``reset`` 清池、以及 acquire 自己失败时的回滚。泄漏一格就等于
    后面所有请求白拿 ``BUSY``，所以三条出口全部写在本类里、不交给调用方。
    """

    def __init__(self, max_size: int | None = None) -> None:
        self._max_size = max(1, max_size if max_size is not None else _max_running_from_env())
        self._gate = ConcurrencyGate(_GATE_NAME, self._max_size)
        self._harnesses: dict[tuple[int | None, str], DeepSeekHarness] = {}
        #: 已 pop 但仍在后台关闭中的 harness（同 key 再次 acquire 时等它关完再开新的）。
        self._closing: dict[tuple[int | None, str], threading.Thread] = {}
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._harnesses)

    @staticmethod
    def key_for(ctx: RunContext) -> tuple[int | None, str]:
        """池键：``(user_id, 纯 dsh session id)``。

        session id 用 ``str(ctx.session.session_id)`` 而不是 ``ctx.run_id``：
        ``run_id`` 是 ``{session_id}:{kind}:{seq}`` 的**编排层寻址键**，dsh 要的是
        纯 session id（同一个 Django 会话多轮必须落到同一个 dsh 会话，否则每轮
        都从零开始、上下文全丢）。
        """
        return (ctx.user_id, str(ctx.session.session_id))

    def acquire(self, ctx: RunContext, config: DeepSeekHarnessConfig) -> DeepSeekHarness:
        """取（或新建并启动）本会话的 harness。

        Raises:
            BackendError: ``BUSY``（全机闸门已满 / 同会话在跑 / 池满）/
                ``UNAVAILABLE``（runtime 起不来）。

        为什么启动放在池里而不是 ``stream`` 里：``start()`` 失败就是「后端不可用」，
        这个分类属于池的生命周期，应该在拿到 harness 之前就分好。

        闸门**先于**池内查重占位：跨 worker 的容量上限是绝对上限，本进程已满时
        再去碰 Redis 没意义；而只要这一格最终没换成 harness（同会话在跑 / 池满 /
        启动失败 / 被取消），``finally`` 都会把它还回去。
        """
        if not self._gate.try_acquire():
            raise BackendError(
                BackendErrorKind.BUSY,
                f"dsh 执行位已满（全机并发上限 {self._gate.size}），请稍后重试",
                retryable=True,
            )
        opened = False
        try:
            harness = self._open_harness(self.key_for(ctx), config)
            opened = True
            return harness
        finally:
            if not opened:
                self._gate.release()

    def _open_harness(self, key: tuple[int | None, str], config: DeepSeekHarnessConfig) -> DeepSeekHarness:
        """在已占到的闸门配额里查重 / 占池位 / 启动 harness。"""
        while True:
            with self._lock:
                existing = self._harnesses.get(key)
                if existing is not None:
                    # 同 (user_id, session_id) 已在跑一轮：dsh Session 不支持并发
                    # （capabilities.concurrent_in_session=False），共用 harness 时
                    # 先结束者 release 会关掉另一轮仍在用的子进程。快速失败。
                    raise BackendError(
                        BackendErrorKind.BUSY,
                        "同一 dsh 会话上一轮仍在运行，请稍后重试",
                        retryable=True,
                    )
                closing = self._closing.get(key)
                if closing is None:
                    if len(self._harnesses) + len(self._closing) >= self._max_size:
                        raise BackendError(
                            BackendErrorKind.BUSY,
                            f"dsh 执行位已满（{self._max_size}），请稍后重试",
                            retryable=True,
                        )
                    # 占位后再启动：启动可能耗时数秒，期间不能放第二个请求进来建第二份。
                    harness = DeepSeekHarness(config)
                    self._harnesses[key] = harness
                    break
            # 上一轮的 harness 正在后台关闭：等它关完再开新的（acquire 在 executor
            # 线程里跑，join 不会卡事件循环）。
            closing.join()
        try:
            harness.start()
        except Exception as exc:
            # 启动失败必须把占位删掉，否则这一格永远被一个死对象占着，
            # 后续同会话请求都会拿到它并立刻再失败一次。
            with self._lock:
                if self._harnesses.get(key) is harness:
                    self._harnesses.pop(key, None)
            raise BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE, retryable=False) from exc
        return harness

    def release(self, ctx: RunContext) -> None:
        """移除本会话的 harness，并在后台线程关闭它（尽力而为）。

        关闭常驻 node 子进程可能耗时数百毫秒，不能同步阻塞事件循环（会卡住该
        worker 全部并发 SSE 流）。失败只记日志：关闭失败不该覆盖本轮已经吐给用户
        的内容，也不该把成功的一轮记成失败。残留子进程由 runtime 自身 shutdown 兜底。
        """
        key = self.key_for(ctx)
        with self._lock:
            harness = self._harnesses.pop(key, None)
            if harness is None:
                # 没占过池位（未知会话 / 重复释放）：也就没占过闸门，不能还。
                return
            closer = threading.Thread(
                target=self._close_in_background,
                args=(key, harness),
                name="dsh-harness-close",
                daemon=True,
            )
            self._closing[key] = closer
        # 池位与闸门配额一一对应：pop 掉一个 harness 就还一格。后台关闭期间
        # ``_closing`` 仍计入 max_size（本进程不会超），Redis 上那一格提前几百毫秒
        # 归还，最坏只是短暂少算一个正在退出的子进程。
        self._gate.release()
        closer.start()

    def _close_in_background(self, key: tuple[int | None, str], harness: DeepSeekHarness) -> None:
        try:
            harness.close()
        except Exception:
            logger.warning("关闭 dsh harness 失败 session=%s（忽略）", key[1], exc_info=True)
        finally:
            with self._lock:
                if self._closing.get(key) is threading.current_thread():
                    self._closing.pop(key, None)

    def reset(self) -> None:
        """清空池（测试收尾 / 进程退出用）。"""
        with self._lock:
            harnesses = list(self._harnesses.values())
            self._harnesses.clear()
            closing = list(self._closing.values())
        for harness in harnesses:
            # 清池即还配额：池里每一格都对应一格闸门（见 acquire / release）。
            self._gate.release()
            try:
                harness.close()
            except Exception:
                logger.debug("关闭 dsh harness 失败（忽略）", exc_info=True)
        for thread in closing:
            thread.join()


_pool = _HarnessPool()


def get_pool() -> _HarnessPool:
    """进程级池单例。"""
    return _pool


class _NotificationBridge:
    """把同步的 ``on_notification`` 回调桥成 ``asyncio.Queue``。

    ## 为什么是这个形状

    ``on_notification`` 在 SDK 的**调用线程**（也就是我们跑 ``run()`` 的线程）上
    同步调用，而消费方在事件循环里。跨线程往 ``asyncio.Queue`` 放东西必须走
    ``loop.call_soon_threadsafe``——直接 ``queue.put_nowait`` 在无锁竞争时「大多
    数时候」能工作，但那正是最难查的 bug（事件偶发丢失、表现为少一段正文）。

    ## 结束与异常

    - 运行正常结束时投递哨兵 :data:`_DONE`；
    - 运行抛异常时投递异常对象，由消费方转 ``BackendError``；
    - 投递用 ``put_nowait`` 不设上限：通知量与本轮 token 数同量级，设上限后
      ``put_nowait`` 会抛 ``QueueFull`` 而**吞掉事件**，比内存占用更糟。
    """

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._queue: asyncio.Queue[Any] = asyncio.Queue()

    def put(self, item: Any) -> None:
        """线程安全投递（可从 SDK 回调线程调用）。"""
        self.put_finalizer(self._queue.put_nowait, item)

    def put_finalizer(self, callback: Any, *args: Any) -> None:
        """线程安全地把任意回调排进事件循环（结束信号走这里）。

        ``RuntimeError`` 必须吞：事件循环已关闭时（客户端断开后我们主动收尾）
        再投递没有任何人会消费，静默丢弃是正确行为——抛出去会打死 SDK 的调用
        线程，连带 ``run()`` 永远不返回。
        """
        try:
            self._loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:
            logger.debug("dsh 事件循环已关闭，丢弃一条事件")

    async def get(self) -> Any:
        """取一条；返回 :data:`_DONE` 表示运行已结束。"""
        return await self._queue.get()

    def empty(self) -> bool:
        """队列是否已排空（只在事件循环线程里调用）。"""
        return self._queue.empty()

    def drain_pending(self) -> list[Any]:
        """非阻塞取走当前队列里的全部条目（收尾用，避免提前 break 时丢事件）。"""
        items: list[Any] = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                return items


class _ApprovalPump:
    """持续抽 ``client.next_request()`` 并 reply 的后台线程。

    ## 为什么必须是独立线程

    ``next_request()`` 在内部 ``queue.Queue`` 上阻塞等待。``approval_requests=True``
    让 runtime 把审批请求发给我们而不是走它自己的 answerer，**没人抽就会一直挂**：
    表现是模型停在那里不动、直到超时。所以必须在 ``run()`` 之外另起一条线程。

    ## 本栏不启动它

    ``_APPROVAL_WIRED`` 为 ``False``（本栏没有人工审批闸门），``start()`` 不会被
    调用：runtime 走自己的 answerer，``approval/request`` 不会被塞进
    ``next_request()`` 队列。所以 :meth:`_handle` 里那条「回 ``rejected``」的分支
    **收不到请求**，它只是接线完成后的落点。高危调用的强制闸门在 MCP 服务端
    （``tool_approval_gate``），不在这里。

    非审批类请求（``user-question/ask`` 等）回 ``respond_error``：不回的请求会让
    运行时永远等下去，而 ``respond_error`` 至少让模型拿到一个明确失败。

    ## 生命周期

    ``start()`` 起线程，``stop()`` 置停止标志并关闭 harness——**必须关 harness 才能
    让 ``next_request()`` 抛出**（它靠 ``_fail_waiters`` 往队列里塞 ``TransportClosedError``
    结束阻塞），所以 ``stop()`` 的顺序是「先置标志、再 close」。
    """

    def __init__(self, harness: DeepSeekHarness, kind: str) -> None:
        self._harness = harness
        self._kind = kind
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="dsh-approval-pump", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """置停止标志；**不 close harness**（关闭由池负责，顺序见类 docstring）。"""
        self._stop.set()

    def _loop(self) -> None:
        client = self._harness.client
        while not self._stop.is_set():
            try:
                request = client.next_request()
            except Exception:
                # runtime 关闭 / 传输断开：正常收尾路径，不是错误。
                logger.debug("dsh 请求队列已关闭，审批泵退出", exc_info=True)
                return
            if self._stop.is_set():
                return
            try:
                self._handle(request)
            except Exception:
                # 处理单条失败不能让泵死掉：泵死了后续审批全挂。
                logger.warning("处理 dsh 请求失败 method=%s", getattr(request, "method", "?"), exc_info=True)

    def _handle(self, request: Any) -> None:
        method = str(getattr(request, "method", "") or "")
        payload = getattr(request, "payload", {}) or {}
        if method in _APPROVAL_METHODS:
            tool_name = str(payload.get("toolName") or "")
            logger.warning(
                "dsh 审批未接入，按拒绝处理（fail-closed） tool=%s session=%s request=%s",
                tool_name,
                payload.get("sessionId"),
                getattr(request, "id", "?"),
            )
            # 【已知未接入】审批目前是 fail-closed：一律拒绝，不弹审批卡。
            #
            # 这不是遗漏，是**有意的待接入状态**：用户已确认「等 dsh SDK 自带审批
            # 能力后再接」。当前行为方向是安全的（高危工具被拒绝而非放行），
            # 只是体验缺口——律师看到的是「被拒绝」而不是审批弹窗。
            #
            # 接入位置就在下一行：把 rejected 换成调 Django 的 request_approval()，
            # 再把结果映射回 dsh 的决定。注意跨线程调 ORM 要用 sync_to_async。
            self._harness.client.respond(request.id, {"outcome": "rejected"})
            return

        _log_unmapped(method, dict(payload) if isinstance(payload, dict) else {})
        # 必须显式回错：不回的话 runtime 会一直等这个请求。
        self._harness.client.respond_error(
            request.id,
            code=-32601,
            message=f"unsupported method: {method}",
        )


def _acquire_without_proxy(pool: Any, ctx: RunContext, sdk_config: Any) -> Any:
    """在「代理变量已拿掉」的环境里取 harness。

    单独一个模块级函数而不是内联 lambda：它要在线程里跑（``sync_to_async``），
    而上下文管理器必须在**同一线程**内进出——写成闭包容易被误当成可重入。
    """
    # 延迟 import：dsh_config 会读 LLMProvider（同步 ORM），而本模块在
    # 「SDK 没装」时也要能被 import（builtin 用 ImportError 判定可否注册）。
    from .dsh_config import without_proxy_env

    with without_proxy_env():
        return pool.acquire(ctx, sdk_config)


def _reject_unsupported_run_options(ctx: RunContext) -> None:
    """dsh 做不到的三个运行选项：显式报错，不静默忽略。

    - ``isolated``：dsh 按 ``session_id`` 在磁盘上续接会话（``resume_session``），换临时
      id 又会在 dsh home 里留下一份删不掉的历史（SDK 没有删除会话的接口）。
    - ``system_prompt``：SDK 的 ``run`` / ``start_session`` 没有按轮替换 system prompt 的
      参数，能改的只有 ``dsh_config`` 按 harness 进程写的启动配置（进程按会话复用）。
    - ``max_turns``：SDK 没有按轮的上限参数。

    宁可让调用方（如综合结论）拿到可读错误去换 agent，也不要污染会话历史或让规则不生效。
    """
    unsupported = [
        name
        for name, value in (
            ("isolated", ctx.isolated),
            ("system_prompt", ctx.system_prompt is not None),
            ("max_turns", ctx.max_turns is not None),
        )
        if value
    ]
    if unsupported:
        raise BackendError(
            BackendErrorKind.UNAVAILABLE,
            f"dsh 不支持本轮运行选项：{', '.join(unsupported)}；请换用 pi / openai-agents / antigravity",
        )


class DshBackend:
    """DeepSeek Harness 运行时（常驻子进程池化，同步 SDK 桥成异步事件流）。

    能力声明见 ``capabilities``：``steer`` 为 ``False``，因为 SDK 的 ``Session``
    只暴露 ``run`` / ``get_working_directory``，没有 steer / abort 的公开方法。
    声明 ``True`` 会让前端渲染出插话输入框，而用户敲进去的话会被直接丢弃——
    比禁用更糟（见 ``base.py`` 的 ``steer`` 字段注释）。

    ``concurrent_in_session`` 为 ``False``：同一个 dsh session id 上没有并发保护，
    两个 run 同时打到同一个 session 会让上下文交错。保守声明，与 pi 一致。
    """

    kind = "dsh"
    capabilities = BackendCapabilities(
        streaming=True,
        tool_calls=True,
        # **能力声明必须等于现实**：本栏**没有人工审批闸门**——``approval_requests``
        # 从未传 ``True``，runtime 不发 ``approval/request`` 给我们（allow/deny 由
        # runtime 自带 answerer 决定），律师看不到任何审批卡。所以如实声明
        # ``False``（``base.py`` 的 ``approval`` 字段注释：「``False`` 的后端在高危
        # 动作上没有人工闸门，启用前必须先由合规确认」）。原先写死 ``True``，
        # ``/backends`` 把它透给前端，前端据此以为切到 dsh 仍有四级审批闸门。
        #
        # 高危调用的**强制闸门在 MCP 服务端**（``tool_approval_gate``），拦在工具
        # 真正执行的那一侧，与本声明无关（dsh / pi 都绕不过去）。
        #
        # 绑到 ``_APPROVAL_WIRED`` 而不是写死 False：真正接上审批时只改一个常量，
        # 声明自动跟上——不留「代码接了、声明忘了改」的第二处。
        approval=_APPROVAL_WIRED,
        compaction=True,
        steer=False,
        concurrent_in_session=False,
        # **硬锁 TOOL_ONLY，禁注入**：本栏没有人工审批闸门（``approval=False``，
        # ``_APPROVAL_WIRED`` 恒 False），索引块会把「有哪些专项规范」告诉模型、
        # 诱导它自主动作，而高危调用无人可拦。维持关闭直至 ``approval=True``。
        # 见 ``HANDOFF-P1.md`` §7.1。
        skill_delivery=SkillDelivery.TOOL_ONLY,
    )

    #: 按 ``run_id`` 归集的收尾事实。键控而不是单值——注册表里是单例，
    #: 实例属性会在并发会话间互相覆盖（pi 的 ``PiBackend`` 同因同解）。
    _results: dict[str, DshRunResult]

    #: ``tool_call_id`` → 工具名。``tool/result`` 事件里**没有**工具名（实测只有
    #: ``message.toolCallId`` / ``message.source.callId``），名字只能从先到的
    #: ``tool/call`` 记下来再配对（``openai_agents_backend._tool_names`` 同一手法）。
    #: 键是模型侧生成的 ``callId``（``chatcmpl-tool-<hex>``，全局唯一），所以本栏在
    #: 注册表单例下跨会话共用也是安全的；取用即 ``pop``，不留长期条目。
    _tool_names: dict[str, str]

    #: ``_tool_names`` 的容量上限：结果事件缺失/取消时 entry 不会 pop，常驻单例
    #: 长期累计会无界；超限按插入顺序淘汰最旧条目。
    _MAX_TRACKED_TOOL_CALLS = 1024

    def __init__(self, pool: _HarnessPool | None = None) -> None:
        self._results = BoundedResultStore()
        self._tool_names = {}
        self._pool = pool if pool is not None else get_pool()
        self._executor = ThreadPoolExecutor(max_workers=_max_running_from_env(), thread_name_prefix="dsh-run")

    def result_for(self, run_id: str) -> DshRunResult | None:
        """取某一轮的收尾事实；未跑过 / 本轮异常时为 ``None``。"""
        return self._results.get(run_id)

    def stream(self, ctx: RunContext) -> AsyncGenerator[StreamFrame, None]:
        """跑一轮，产出一轮全部 SSE 事件。

        事件体已带 ``agent="dsh"`` 与 ``run_id=ctx.run_id``；``meta`` / ``done``
        由编排层发（与 pi 一致）。其余细节见 :meth:`_stream`。

        Raises:
            BackendError: 配置不可用 / 池满 / SDK 异常，均在边界处转换。
                ``asyncio.CancelledError`` 原样上抛（用户按停止不是错误）。
        """
        return self._stream(ctx)

    # ── 主流程 ───────────────────────────────────────────────────────────

    async def _stream(self, ctx: RunContext) -> AsyncGenerator[StreamFrame, None]:
        session_id = str(ctx.session.session_id)
        _reject_unsupported_run_options(ctx)
        # 解析 provider 走同步 ORM：必须放线程里。放主线程会抛
        # SynchronousOnlyOperation（并被兜底 except 吞成「未知错误」）。
        config = await self._resolve_config(ctx)
        model = config.model

        harness = await self._acquire(ctx, config)
        approval_pump = _ApprovalPump(harness, self.kind)
        if _APPROVAL_WIRED:
            approval_pump.start()

        bridge = _NotificationBridge(asyncio.get_running_loop())
        run_done = asyncio.Event()
        run_error: list[BaseException] = []
        # run_id 先声明：取消路径的日志要用它归因（两个 agent 同题并行时，
        # 只有 session_id 分不清是哪一条流被中止了）。
        run_id = ctx.run_id

        def _on_notification(notification: Notification) -> None:
            """SDK 回调（运行线程上同步调用）：只做投递，不做任何 IO/ORM。"""
            payload = dict(notification.payload or {})
            bridge.put((notification.method, payload))

        def _run_blocking() -> None:
            try:
                # **不能直接用 ``harness.run(session_id=...)``**：SDK 的实现是
                # ``self.start_session(session_id).run(...)``，而 ``start_session``
                # 对已存在的会话会抛
                #   ``JsonRpcError: session "<uuid>" already exists``。
                # dsh 把会话持久化在 ``$DSH_HOME/sessions`` 下，所以同一
                # ``AgentSession`` 的**第二轮对话必炸**（真实事故 2026-11-19）。
                #
                # 正确路径：先 ``resume_session``（恢复磁盘上的历史），再在
                # 那个 Session 上 ``run``；只有全新会话才 ``start_session``。
                # 这也是「多轮上下文由 dsh 自己管」的落地方式——我们只给 id，
                # 历史由它从自己的 home 读回来。
                try:
                    harness.resume_session(session_id).run(ctx.prompt, on_notification=_on_notification)
                except (SdkProtocolError, JsonRpcError) as resume_exc:
                    # 首轮 / home 被清过：resume 失败是**预期**的，转新建。
                    # 其它异常（传输断了、runtime 崩了）不该被这里吞掉——
                    # 那会把「后端不可用」误报成「新建会话」，更难排查。
                    if "already exists" in str(resume_exc):
                        raise
                    logger.debug("dsh 会话 %s 尚无持久化历史，转新建（%s）", session_id, type(resume_exc).__name__)
                    harness.start_session(session_id).run(ctx.prompt, on_notification=_on_notification)
            except BaseException as exc:
                # 捕 ``BaseException`` 而不是 ``Exception``：运行线程里的任何逃逸异常
                # 都会让 ``run()`` 永远不返回而消费侧无限等待，捕范围越宽越安全。
                # ``CancelledError`` 不会出现在这条线程上（它不跑协程）。
                run_error.append(exc)
            finally:
                bridge.put(_DONE)
                bridge.put_finalizer(run_done.set)

        try:
            self._results.pop(run_id, None)
            future = self._executor.submit(_run_blocking)
            try:
                async for frame in self._consume(bridge, run_done, run_error, ctx, model):
                    yield frame
            except asyncio.CancelledError:
                # 取消：尽力让线程里的 run 尽快退出。SDK 没有 abort 接口，能做的是
                # 关闭 harness（子进程收到 shutdown 后 reader 线程报错，run 里阻塞的
                # 订阅者随之抛 TransportClosedError）。这里**不等**它跑完——
                # 关闭可能耗时几百毫秒，等它会把「用户按停止」变成「点了没反应」。
                logger.info(
                    "dsh 本轮被取消 session=%s run=%s，尝试关闭 harness 让运行线程退出",
                    session_id,
                    run_id,
                )
                self._pool.release(ctx)
                raise
            finally:
                approval_pump.stop()
                # 取消路径之外，future 应该已结束；加 done_callback 兜住「生成器
                # 提前 break 但线程还在跑」的情况，避免线程泄漏到进程退出。
                future.add_done_callback(self._log_thread_failure)
                if not future.done():
                    logger.warning("dsh 运行线程未在本轮结束时退出 session=%s run=%s", session_id, run_id)
        finally:
            # 正常结束也释放：dsh 是常驻子进程，不释放会一直占着内存与池位。
            # 放在最后而不是 ``async for`` 后：``done`` 事件之后编排层不会再拉
            # 生成器，只有 ``finally`` 保证释放一定发生。
            self._pool.release(ctx)

    async def _resolve_config(self, ctx: RunContext) -> Any:
        """解析本轮 dsh 配置；不可用时报可读错误而不是静默用默认值。

        ``user_token`` 必须在这里传进去：业务工具的 MCP patch 里那行
        ``Authorization: Bearer <token>`` 只能用**本轮律师**的票（``:8011`` 强制
        每个请求带它，且刻意不回退服务账号）。``user_id`` 只决定 dsh home 归属，
        不能拿来换代币。

        为什么不在 ``_acquire`` 里补写 patch：配置在进池前就定了（``patches``
        是 ``DeepSeekHarnessConfig`` 的构造参数），事后补写文件不会被已经拼好的
        ``--patch`` 命令行看到——那是「文件写对了但没生效」的静默故障。

        ``api_key`` 传 ``ctx.api_key``：编排层按轮次给每栏分配 key（见
        ``key_scheduler``），这里转交给 ``build_config``；为空时它仍走原轮转口径。
        """
        from . import dsh_config as config_module

        try:
            config = await sync_to_async(config_module.build_config, thread_sensitive=True)(
                user_id=ctx.user_id,
                model_hint=ctx.model,
                user_token=ctx.user_token,
                # 会话标识：MCP 服务端审批闸门靠它把审批卡投到正确会话。
                session_id=str(ctx.session.session_id),
                api_key=ctx.api_key,
            )
        except Exception as exc:
            # 读库失败（连接断了 / 迁移没跑）：这是后端基础设施问题，不是配置缺失。
            raise BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE) from exc
        if config is None:
            # 明确告诉用户「没有可用的平台配置」，而不是让 dsh 用自己的默认 provider
            # ——那会用错的 key、打到官方端点，账目与结果都不可信。
            raise BackendError(
                BackendErrorKind.UNAVAILABLE,
                "未配置可用的 AI 平台（base_url / api_key），dsh 无法启动；请联系管理员",
            )
        return config

    async def _acquire(self, ctx: RunContext, config: Any) -> DeepSeekHarness:
        """取池里的 harness（同步启动放线程，避免卡住事件循环数秒）。

        **子进程启动必须包在 `without_proxy_env()` 里**：律所大模型网关是内网
        地址，而开发机的 `HTTPS_PROXY` 指向本地 Clash；dsh SDK 用
        `os.environ.copy()` 构造子进程环境（只能加不能删），不拿掉代理变量的话
        请求会被送到代理 → 代理无法回源内网 → 网关侧 **502 no body**。

        实测（正式验收）：同一 key + base_url，直连 `chat/completions` 正常回答，
        走代理则 502 且重试 5 次后返回空。
        与 `pi/rpc_client.py` 的 `_clean_env` 是同一个坑、同一种解法。
        """
        sdk_config = DeepSeekHarnessConfig(**config.sdk_kwargs())
        # 本轮显式思考档位（None = 平台默认，sdk_kwargs() 不传即保持 SDK 默认）。
        if ctx.thinking_level:
            sdk_config.reasoning_effort = ctx.thinking_level
        # 用**本模块自己的 executor**（`_executor`，thread_name_prefix="dsh-run"），
        # 不用 ``sync_to_async(..., thread_sensitive=False)``。
        #
        # 理由（本仓 `test_db_pool_default_off` 的审计要求）：
        # 起 dsh 子进程是**秒级长任务**且**完全不碰 DB**，thread_sensitive=False
        # 会把这类长任务塞进全局共享线程池，挤占其它 sync_to_async 的槽位
        # （历史上就因此引发过 PoolTimeout）。审计用例的建议正是「长任务改用
        # 显式 executor」——这里照做，同时让 `thread_sensitive=False` 的总量
        # 保持基线不变（新增必须被看见，但能不新增就不新增）。
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(self._executor, _acquire_without_proxy, self._pool, ctx, sdk_config)
        try:
            return await future
        except asyncio.CancelledError:
            # 线程池任务不可取消，会继续把 harness 建好放进池；不挂回收的话
            # 这次取消永久占住一个池槽与一个 node 子进程。
            def _release_orphan(done: Any) -> None:
                if done.cancelled() or done.exception() is not None:
                    return
                self._pool.release(ctx)

            future.add_done_callback(_release_orphan)
            raise

    # ── 事件消费与翻译 ───────────────────────────────────────────────────

    async def _consume(
        self,
        bridge: _NotificationBridge,
        run_done: asyncio.Event,
        run_error: list[BaseException],
        ctx: RunContext,
        model: str,
    ) -> AsyncGenerator[StreamFrame, None]:
        """从队列取通知并产出 SSE 事件，直到运行结束。

        ``done`` 由编排层统一发（``stream.py`` 最后那个 ``yield done``），本层
        不重复发——协议要求「一轮只一个 done」，两个来源必然有一个要猜。
        """
        while True:
            if run_done.is_set() and bridge.empty():
                # 运行已返回且队列排空：真结束。若队列里还留着事件（SDK 先投递通知、
                # 再让 run 返回），下面继续按普通条目消费，末段正文不会丢。
                break
            try:
                item = await asyncio.wait_for(bridge.get(), timeout=_DRAIN_TIMEOUT_SECONDS)
            except TimeoutError:
                if run_done.is_set():
                    break
                # 本轮暂时没有新事件：让出一个 tick，编排层借这个间隙把外部总线里
                # 的审批事件推进来（与 pi 的 ``yield None`` 语义一致）。
                yield None
                continue
            if item is _DONE:
                break
            method, payload = item
            for frame in self._translate(method, payload):
                yield {**frame, "agent": self.kind, "run_id": ctx.run_id}
        # 运行抛了异常：即使事件流已结束也要让编排层知道（否则前端看到的是
        # 「正常结束但答了一半」）。抛在循环之后而不是每次取到事件就抛，是为了
        # 让 run 失败前已投递的事件先送到前端——用户至少看到失败前的进度。
        if run_error:
            raise self._wrap_error(run_error[0])
        # 收尾事实必须在消费结束时（含 done 之前）就位：编排层靠它回写
        # ``AgentSession.llm_model`` 与 ``AgentRun.model``，留空会让成本归因
        # 丢掉模型维度。水位恒为 None（SDK 未暴露，见 ``DshRunResult``）。
        # 不依赖「是否产出过帧」：正常结束但只有静默生命周期事件/空正文时也要有。
        self._results[ctx.run_id] = DshRunResult(model=model)

    def _translate(self, method: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """把一条 dsh 通知翻成 0..n 个 SSE 事件。

        ## 已知的 dsh 事件形态（从 SDK 源码确认，非实测）

        ``api.py`` 的 ``_RunActivity.record`` 只在 ``method == "session.event"`` 且
        ``payload["sessionId"] == 本会话`` 时把 ``payload["event"]`` 收进
        ``RunResult.events``；``final_response()`` / ``finish_reason()`` 则按
        ``event["type"]`` 读取：

        - ``assistant/message`` → ``event["data"]["message"]["content"]`` 里的
          ``{"type": "text", "text": ...}`` 块（或 ``data.content``）
        - ``turn/end`` → ``event["data"]["reason"]["kind"]``
        - ``tool/call`` → ``event["data"]`` 里的 ``callId`` / ``name`` /
          ``arguments``（工具调用开始，见 :meth:`_translate_tool_call`）
        - ``agent/inbox/spliced`` → 本轮 prompt 的入队回执

        以下两条是**真机实测**（2026-11-21，dsh SDK 0.2.2rc2，一次 8 次工具调用
        的联网检索轮）确认的，形状逐字来自日志而非源码：

        - ``tool/result`` → ``event["data"]["message"]`` 里 ``toolCallId`` /
          ``content``（text 块数组）/ ``isError`` / ``source.callId``（结果，见
          :meth:`_translate_tool_result`）
        - ``assistant/message`` 的 ``event["data"]["usage"]`` →
          ``{inputTokens, outputTokens, totalTokens, cacheReadTokens}``（每次模型
          调用一份，见 :meth:`_translate_usage`）

        所以本函数的主路径是「先拆 ``session.event`` 外壳，再看 ``event.type``」。

        ## 正文增量 vs 整段

        SDK 源码**没有**暴露逐 token 的增量事件名（``assistant/message`` 看起来是
        整条消息）。因此本版本对 ``assistant/message`` 按「整段 delta」下发：一次
        ``run`` 里若有多个 assistant 消息（工具循环），会产出多个 ``delta``，前端
        拼接后与全文一致。``capabilities.streaming=True`` 的语义是「产出 delta 事件」
        ——这一点成立（只是粒度粗），前端仍能逐条追加而不是等全部结束。

        **待真实 key 跑一次后按实际事件名收敛**：若存在 ``assistant/delta`` 之类的
        增量事件，加一个分支即可，无需改本函数的骨架。
        """
        event: dict[str, Any] | None = None
        if method == "session.event":
            raw_event = payload.get("event")
            if isinstance(raw_event, dict):
                event = raw_event
        if event is not None:
            event_type = str(event.get("type") or "")
            raw_data = event.get("data")
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            frames = self._translate_event(event_type, data)
            if frames is not None:
                return frames
            # 认得 ``session.event`` 外壳但不认得 ``event.type``：透传而不是静默吞。
            _log_unmapped(method, event)
            return [{"type": "unknown", "raw": {"method": method, "event": event}}]

        if method in _SILENT_METHODS:
            # 生命周期类通知没有事件体：运行开始/结束/入队回执，由 ``run()`` 的
            # 返回与哨兵表达。产事件会让前端多出无内容的 activity。
            return []
        if method in _APPROVAL_METHODS:
            # 审批请求走 ``next_request`` 通道（见 ``_ApprovalPump``），不走通知流。
            # 走到这里说明 runtime 版本变了，记日志即可（不能静默）。
            _log_unmapped(method, payload)
            return []
        _log_unmapped(method, payload)
        return [{"type": "unknown", "raw": {"method": method, "payload": payload}}]

    def _translate_event(self, event_type: str, data: dict[str, Any]) -> list[dict[str, Any]] | None:
        """按 ``event["type"]`` 分派；返回 ``None`` 表示**不认识的类型**。

        为什么要区分「认识但无事件」和「不认识」：两者都产出空列表的话，调用方
        无法判断该不该透传 ``unknown``——`turn/end` 正常结束（空）与全新事件类型
        （该透传）会混成一类，前者会被当成未知事件刷到前端。

        每个分支的注释说明「为什么这么取字段」——字段名来自 SDK 源码里的
        ``final_response`` / ``finish_reason``，不是猜的。
        """
        if event_type == "assistant/message":
            return _translate_assistant_message(data)
        if event_type == "tool/call":
            # 工具调用开始。不翻这一条，前端只看得到正文：不知道调了哪个工具、
            # 参数是什么（审批卡、引用、修订画布全靠工具名+参数）。
            return self._translate_tool_call(data)
        if event_type == "tool/result":
            # 工具结果。不翻这一条，前端只看得到「调了什么」，看不到「查到了什么」：
            # 检索证据链断在调用那一侧，``services/chat/citations`` 也拿不到结果，
            # 于是一条引用都产不出（实测：一轮 8 次 ``tool_call``、0 条
            # ``tool_result``）。
            return self._translate_tool_result(data)
        if event_type == "turn/end":
            # 本轮结束。``reason.kind`` 为 ``"error"`` 时是模型侧失败（SDK 的
            # ``finish_reason``），要报成 error 而不是静默结束——否则用户看到的是
            # 「答了一半就没了」且没有任何解释。
            reason = data.get("reason") if isinstance(data.get("reason"), dict) else {}
            kind = str((reason or {}).get("kind") or "")
            if kind == "error":
                # 投影而不是手写：SDK 只给一句话，但这句话可能就是 429 / 上下文
                # 超限 / 网关超时。手写帧时前端拿不到 ``code``，只能把「等 60 秒
                # 就好」读成「这一栏坏了」——多答时尤其惨，律师会以为那个后端废了。
                return [project_message(str((reason or {}).get("message") or "dsh 本轮以 error 结束"))]
            return []
        if event_type in _SILENT_EVENT_TYPES:
            # 入队回执等：有事件体但无用户可见内容。
            return []
        return None

    def _translate_tool_call(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """``tool/call`` 运行事件 → ``tool_call``（帧字段对齐 ``sse_types``）。

        字段名来自 dsh ``session/src/types.ts`` 的 run 事件：``callId`` / ``name`` /
        ``arguments``（**raw JSON 字符串**，由 :func:`_tool_call_arguments` 解码）。

        缺 ``callId`` 或 ``name`` 就跳过：``tool_call_id`` 是前端把 ``tool_result``
        配回本次调用的键，发一个空 id 会把结果记到别人头上。

        顺手把 ``callId → name`` 记进 :attr:`_tool_names`：``tool/result`` 事件里
        没有工具名，只能在这里配对（见 :meth:`_translate_tool_result`）。
        """
        call_id = str(data.get("callId") or data.get("id") or "")
        name = str(data.get("name") or "")
        if not (call_id and name):
            return []
        if len(self._tool_names) >= self._MAX_TRACKED_TOOL_CALLS:
            self._tool_names.pop(next(iter(self._tool_names)), None)
        self._tool_names[call_id] = name
        return [
            {
                "type": "tool_call",
                "tool_call_id": call_id,
                "name": name,
                "arguments": _tool_call_arguments(data.get("arguments")),
            }
        ]

    def _translate_tool_result(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """``tool/result`` 运行事件 → ``tool_result``（帧字段对齐 ``sse_types``）。

        字段形状逐字来自**真机实测**（SDK 0.2.2rc2）：

        ::

            data = {
                "turn": 1, "step": 1,
                "message": {
                    "role": "tool",
                    "toolCallId": "chatcmpl-tool-ace9ce68ca3c6acb",
                    "source": {"kind": "tool", "callId": "chatcmpl-tool-ace9..."},
                    "content": [{"type": "text", "text": "{...检索结果 JSON...}"}],
                    "isError": False,
                    "id": "4aa5ee36-bb0e-410f-b963-bfd718e53819",
                },
            }

        三个只能从这里读出来的事实：

        1. **``tool_call_id`` 与 ``tool/call`` 的 ``callId`` 同源**：实测 8 次调用
           8 条结果，``message.toolCallId`` 与 ``message.source.callId`` 恒等且逐条
           命中前面 ``tool/call`` 的 ``callId``（前端的 ``applyToolResult`` 就靠这个
           键把结果配回那一行）。两处任一存在即可用，不必猜形状。
        2. **没有工具名**：名字只能从 :attr:`_tool_names`（``tool/call`` 记下的
           配对表）里取。取不到就给空串——``tool_result.name`` 是必填字符串，前端
           靠 ``tool_call_id`` 配对，不依赖这个名字。
        3. **失败是 ``isError`` 布尔**（不是异常/错误体）：直接映到 ``is_error``，
           前端才会把那次调用标红。失败但无错误正文时补一句可读文案，不要发一条
           空白结果——“空白”和“没权限”在律师眼里是两回事。

        结果文本截断到 :data:`_TOOL_RESULT_PREVIEW_LIMIT`：一轮检索的原文动辄
        6KB，不截会把 SSE 带宽吃满（且 ``citations`` 的兜底解析本来就只认前 2000 字）。
        """
        # 显式窄化而不是内联三元：``dict.get()`` 的返回类型带 ``None``，mypy 在
        # 内联写法下无法把 ``message`` 收窄成 dict（``Item "None" ... has no attribute``）。
        raw_message = data.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else data
        raw_source = message.get("source")
        source: dict[str, Any] = raw_source if isinstance(raw_source, dict) else {}
        call_id = str(message.get("toolCallId") or source.get("callId") or "")
        if not call_id:
            # 空 id 会把结果记到别人头上（同 ``_translate_tool_call`` 的理由），
            # 宁可不发这一帧。
            return []
        name = self._tool_names.pop(call_id, "")
        is_error = bool(message.get("isError"))
        text = _tool_result_text(message.get("content"))
        if not text and is_error:
            text = "工具执行失败（dsh 未返回错误详情）"
        return [
            {
                "type": "tool_result",
                "tool_call_id": call_id,
                "name": name,
                "result": text[:_TOOL_RESULT_PREVIEW_LIMIT],
                "is_error": is_error,
            }
        ]

    @staticmethod
    def _wrap_error(exc: BaseException) -> BackendError:
        """把 SDK / 传输异常转成 ``BackendError``（分类见 ``base.py`` 的映射表口径）。

        分类依据只能是消息：dsh 的 ``HarnessError`` 层次（``TransportClosedError`` /
        ``JsonRpcError`` / ``SdkProtocolError``）都只带文本。按关键词分四类，
        与 pi 的做法一致——粗糙但比「一律未知」好：``AUTH`` / ``CONTEXT_OVERFLOW``
        不会被提示成「请稍后重试」。
        """
        if isinstance(exc, BackendError):
            return exc
        text = str(exc) or exc.__class__.__name__
        lowered = text.lower()
        if "api key" in lowered or "401" in lowered or "403" in lowered or "unauthorized" in lowered:
            return BackendError.wrap(exc, BackendErrorKind.AUTH)
        if "429" in lowered or "rate limit" in lowered:
            return BackendError.wrap(exc, BackendErrorKind.RATE_LIMITED, retryable=True)
        if "context" in lowered and ("window" in lowered or "length" in lowered or "overflow" in lowered):
            return BackendError.wrap(exc, BackendErrorKind.CONTEXT_OVERFLOW)
        if isinstance(exc, FileNotFoundError):
            # runtime 可执行文件缺失（未装 deepseek-harness-runtime-bin）。
            return BackendError.wrap(exc, BackendErrorKind.UNAVAILABLE)
        return BackendError.wrap(exc, BackendErrorKind.UNKNOWN)

    @staticmethod
    def _log_thread_failure(future: Any) -> None:
        """线程池任务的兜底日志：吞掉的异常会让「运行没跑完」无迹可查。"""
        try:
            exc = future.exception()
        except asyncio.CancelledError:
            return
        if exc is not None:
            logger.warning("dsh 运行线程异常（本轮已按失败上报）", exc_info=exc)
