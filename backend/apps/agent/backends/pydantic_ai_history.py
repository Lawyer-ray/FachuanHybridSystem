"""pydantic-ai 结构化多轮历史与中文法律上下文压缩（``compaction=True``）。

## 为什么不只靠编排层 ``render_transcript``

编排层在无 pi session 时会把历史压成一段纯文本 transcript 附在 ``ctx.prompt`` 前：
1. 丢失原生 ``ToolCallPart`` / ``ToolReturnPart`` 协议边界；
2. 每轮前缀文本整体漂移，难以命中网关的 prompt cache；
3. 24,000 字符硬截断在长尽调/长合同审改中容易丢掉关键案号、金额与期限锚点。

本模块提供两层衔接：
- **热会话缓存**（进程内有界 LRU，按 ``session_id`` 存上轮 ``result.all_messages()``）：
  直接保留原生结构化消息列表，多轮前缀字节级稳定，最大化命中网关缓存；
- **冷启动 DB 回填**（进程重启 / 跨 worker 时读 ``AgentMessage`` 还原结构化消息，
  剥离 ``render_transcript`` 外壳避免重复注入历史）；
- **中文法律域自动压缩**（``LegalCompactionCapability`` 挂在 ``before_model_request``）：
  估算上下文超阈值时发 ``compaction(start)`` → 调无工具/关思考的摘要模型按法律锚点
  （当事人、案号、标的额、关键期限、已核实法条与工具事实、未决事项）压缩旧轮次、
  完整保留最近若干轮且绝不拆断 ``tool_call``/``tool_return`` 对 → 发 ``compaction(end)``；
  摘要调用失败时回退确定性裁剪，绝不拖垮当前对话。
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.db.models import Q

from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger(__name__)

#: 跨进程结构化历史缓存键前缀与 TTL（2 小时）。
HISTORY_CACHE_PREFIX = "pydantic_ai:history:"
HISTORY_CACHE_TTL_SECONDS = 2 * 3600

#: 单会话 JSON 载荷的上下限；真实上限按上下文预算派生（见 :func:`history_cache_max_bytes`）。
#:
#: 512 KiB 是历史遗留的硬编码口径：``ModelMessagesTypeAdapter.dump_json`` 会把 CJK 转义成
#: ``\uXXXX``（6 字节/字），512 KiB 只装得下十来万 token 的中文历史。1M 预算下的长合同审改
#: 走到第 3～4 轮就超限，跨进程缓存整份被丢 → 请求飘到别的 worker 只能回 DB 重掘，
#: 律师看到的是「它忘了前面说过什么」。所以上限跟着预算伸缩，而不是拍一个常数。
HISTORY_CACHE_MIN_BYTES = 512 * 1024
HISTORY_CACHE_MAX_BYTES = 4 * 1024 * 1024

#: 1 token 折算成 JSON 字节数（保守侧）。
#:
#: 中文约 1.2 token/字、JSON 转义后 6 字节/字 ≈ 5 字节/token；取 4 是给结构字段
#: （``parts``/``tool_call_id``/时间戳）留余量。宁可少缓存几轮，也不要在 Redis 里
#: 存一份转义后反而装不下的历史。
HISTORY_CACHE_BYTES_PER_TOKEN = 4

#: 跨进程缓存读写降级异常元组（模块级拼合，满足 mypy 静态检查）。
_SHARED_CACHE_ERRORS: tuple[type[BaseException], ...] = CACHE_ERRORS + (ValueError, TypeError)

#: 单张多模态图片在上下文估算中的折算 token 数（对应高分辨率视觉块约 1500 tokens）。
_BINARY_PART_ESTIMATED_TOKENS = 1500

#: 中日韩及全角标点正则（用于区分 CJK 与 ASCII 的 token 密度）。
_CJK_CHAR_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")

#: 与 ``services/history.render_transcript`` 对齐的外壳标记，用于剥离重复 transcript。
_TRANSCRIPT_HEADER = "以下是与法穿 AI 法律助手的历史对话记录（供延续上下文）"
_LATEST_USER_MARKER = "\n\n【最新用户消息】\n"

#: 进程内结构化历史最大缓存会话数（防长驻进程无界增长）。
MAX_CACHED_SESSIONS = 128

#: 进程内结构化历史的总字节水位（所有会话合计）与其环境变量开关。
#:
#: ``MAX_CACHED_SESSIONS`` 只管条数、不管每条多大：一份 40 条的冷启动回填历史乘 128 个
#: 会话，长驻 worker 的 RSS 会被历史撑到 GB 级，进程唯一的反应是 OOM kill（现场表现是
#: 「聊着聊着服务重启」）。默认 64 MiB：与典型 worker 的内存配额同量级，又足够装下
#: 十几个 1M 预算的长会话。超限时驱逐**最旧**的会话并留 WARNING。
HISTORY_STORE_MAX_BYTES_ENV = "FACHUAN_PYDANTIC_AI_HISTORY_STORE_MAX_BYTES"
DEFAULT_HISTORY_STORE_MAX_BYTES = 64 * 1024 * 1024

#: 默认上下文窗口预算与触发自动压缩水位比例（可由环境变量覆盖）。
#:
#: ## 为什么默认是 1,000,000（而不是 128k / 256k）
#:
#: 这个数只决定**什么时候开始自动压缩**，不是发给上游的能力声明。声明得比真实窗口小，
#: 模型明明装得下也会被提前摘要（多栏/综合结论那种「一次喂五栏全文」的场景直接被吃掉
#: 一半上下文）；声明得比真实窗口大，才会在真实上限处被网关 400。
#:
#: 与 pi 侧同一口径：`pi/model_config.DEFAULT_CONTEXT_WINDOW` 自 2026-11-22 起也是 1M
#: （业务方决定，`model_list_service._KNOWN_CONTEXT_WINDOWS["kimi26"] = 1_000_000` 同源）。
#: 两个后端对同一个模型给出不同预算时，用户看到的是「同一段对话换了后端就突然开始
#: 摘要」，所以这里默认值必须与 pi 对齐；某部署的模型实际只有 256K 时，设专用开关
#: `FACHUAN_PYDANTIC_AI_CONTEXT_WINDOW=262144`（最高优先）覆盖即可；共享开关
#: `FACHUAN_CONTEXT_WINDOW` 只兜模型清单未声明的模型（清单声明是 per-model 真值，优先于共享 env）。
CONTEXT_WINDOW_ENV = "FACHUAN_PYDANTIC_AI_CONTEXT_WINDOW"
#: 全系统共享的上下文预算开关（与 pi 同一个变量）。比专用变量优先级低、比模型表高。
SHARED_CONTEXT_WINDOW_ENV = "FACHUAN_CONTEXT_WINDOW"
COMPACT_RATIO_ENV = "FACHUAN_PYDANTIC_AI_COMPACT_RATIO"
DEFAULT_CONTEXT_WINDOW = 1_000_000
DEFAULT_COMPACT_RATIO = 0.78

#: 上游报「超窗」时假定真实窗口不低于此值，用它做保守压缩目标。
#:
#: SDK 对一次请求只允许 **一次** 超窗重试（`_agent_graph._StreamAttempt.retry_overflow`，
#: 且被计费过的尝试不重试）。若压缩后依旧超过真实窗口，第二次 400 会直接抛给律师、
#: 整轮回答丢失。所以这条路径不能用（可能偏大的）水位阀值做目标：按 200k 保守压，
#: 宁可多摘要一轮，也不要第二次 400。
OVERFLOW_ASSUMED_WINDOW = 200_000

#: 压缩时保留在尾部的最近完整消息条数（最少 4 条）。
KEEP_RECENT_MESSAGES = 8

#: DB 回填最大条数（仅冷启动用）。
DB_BACKFILL_LIMIT = 40

#: 中文法律上下文摘要提示词（绝不用软件工程英文模板）。
LEGAL_COMPACTION_SYSTEM_PROMPT = (
    "你是法穿法律事务系统的上下文压缩器。请把较早的法律对话与工具查询记录压缩为结构化中文工作备忘，"
    "严格保留以下五类法律锚点，不得编造、不得遗漏数字与日期：\n"
    "1. 【案件/合同与主体】案号、案件/合同名称、委托人、对方当事人、审理机构；\n"
    "2. 【核心金额与期限】标的额、付款/违约金、举证/开庭/上诉/诉讼时效等关键日期；\n"
    "3. 【已查实事实与工具结论】通过系统工具查到的确凿字段、文件与状态；\n"
    "4. 【已引用法条与法律判断】法律名称、条款号及核心分析结论；\n"
    "5. 【未决事项与律师最新诉求】待核实问题、被拒绝的高危操作及后续方向。\n"
    "控制总长度在 1500 字以内，条理清晰。"
)


#: 模型名 → 已知窗口的**兜底表**（仅在两个环境变量都没设、且平台模型清单也没有该模型时用）。
#:
#: 优先级（见 :func:`context_window_tokens`）：专用 env → 平台模型清单声明
#: （`model_list_service.declared_context_window`，单一真值源）→ 共享 env（与 pi 同一个）→
#: 本表 → 1M。共享 env 排在清单之后是刻意的：它不能盖过 per-model 真值。
#: kimi 系列不进本表：它的 1M 口径由平台模型清单声明（`_KNOWN_CONTEXT_WINDOWS["kimi26"]`），
#: 在这里再写一份 256k 会让两个后端对同一模型给出不同预算。
_MODEL_CONTEXT_WINDOWS: tuple[tuple[str, int], ...] = (
    ("claude", 200_000),
    ("anthropic", 200_000),
    ("gemini-2", 1_000_000),
    ("gemini-3", 1_000_000),
    ("glm", 128_000),
    ("deepseek", 65_536),
    ("qwen", 128_000),
    ("gpt-4o", 128_000),
)

#: Tier-1 零成本观察值折叠阈值：超过该字符数的早期 ``ToolReturnPart`` 先折叠，再决定是否调摘要模型。
_OBSERVATION_MASK_MIN_CHARS = 1600

#: 摘要输入漏斗（``_render_messages_for_summary`` 的默认 ``max_chars``）：占上下文预算的 8%，
#: 夹在 ``[12_000, 80_000]`` 字符之间。
#:
#: 原文硬编码 36_000 字符：在 1M 预算下只覆盖窗口的 3.6%，长尽调对话的早期轮次根本进不了
#: 摘要模型，压出来的备忘缺前半段案情——压缩本身成了丢事实的环节。但上限也不能跟着预算
#: 无脑放大：摘要调用是**另一次** LLM 请求，80_000 字符（中文 ≈ 8 万 token）已经吃掉常见
#: 摘要模型窗口的大半，再大就不是「防爆」而是「自己造爆」。
SUMMARY_INPUT_CHAR_RATIO = 0.08
SUMMARY_INPUT_MIN_CHARS = 12_000
SUMMARY_INPUT_MAX_CHARS = 80_000


def _env_window(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return max(16_000, int(raw))
    except ValueError:
        # 配错不静默：与 ``queue_timeout_seconds`` / ``max_runs`` 等同一风格
        logger.warning("%s=%r 无法解析为整数，已忽略", name, raw)
        return None


def context_window_tokens(model_name: str | None = None) -> int:
    """本轮的上下文预算（token），优先级见 ``_MODEL_CONTEXT_WINDOWS`` 的注释。

    只影响「何时开始自动压缩」与水位展示，不向上游声明任何能力。
    """
    # ① 专用 env：这是「我知道自己在干什么」的显式覆盖，永远最高。
    configured = _env_window(CONTEXT_WINDOW_ENV)
    if configured is not None:
        return configured

    # ② 模型清单声明：单一真值源。放在共享 env 之前是刻意的——共享 env 是
    #    「这个部署整体按 256k 算」的粗粒度开关，若它盖过 per-model 真值，
    #    glm53（真 128k）会被抬到 262k，等于把「偶尔提前摘要」换成「跑到一半 400」。
    norm = (model_name or "").strip().lower()
    if norm:
        declared = _declared_context_window(model_name or "")
        if declared:
            return declared

    # ③ 共享 env（与 pi 同一个开关）：只兜「清单里没声明的模型」。
    shared = _env_window(SHARED_CONTEXT_WINDOW_ENV)
    if shared is not None:
        return shared

    # ④ 本地兜底表（只覆盖清单没声明的常见模型）→ ⑤ 与 pi 对齐的默认值。
    if norm:
        for prefix, window in _MODEL_CONTEXT_WINDOWS:
            if prefix in norm:
                return window
    return DEFAULT_CONTEXT_WINDOW


def _declared_context_window(model_name: str) -> int:
    """平台模型清单声明的上下文窗口（未知返回 0）。

    单一真值源：模型清单由 Admin 的 LLMProvider 同步而来，pi 侧 ``contextWindow`` 也用它。
    自己再维护一份模型名 → 窗口的表，必然与它漂移（历史上 ``kimi-2.6`` 在这里写 256k、
    在模型清单里写 1M，两个后端对同一模型给出不同预算）。
    """
    try:
        from apps.core.llm.model_list_service import declared_context_window
    except ImportError:  # pragma: no cover - 单元测试里的精简环境
        return 0
    try:
        return int(declared_context_window(model_name) or 0)
    except (TypeError, ValueError):
        # 纯读型旁路：声明值不是数字时当作未声明（不静默，留一条 debug）
        logger.debug("模型声明窗口不是整数 model=%r", model_name)
        return 0


def compact_trigger_tokens(model_name: str | None = None) -> int:
    raw = os.environ.get(COMPACT_RATIO_ENV, "").strip()
    ratio = DEFAULT_COMPACT_RATIO
    if raw:
        try:
            ratio = min(0.95, max(0.3, float(raw)))
        except ValueError:
            ratio = DEFAULT_COMPACT_RATIO
    return int(context_window_tokens(model_name) * ratio)


def history_cache_max_bytes(model_name: str | None = None) -> int:
    """单会话跨进程历史载荷上限（字节）：按上下文预算派生，夹在 ``[512 KiB, 4 MiB]``。

    预算 1M → 4,000,000 字节（≈3.8 MiB）；预算 200k → 800 KiB；预算 128k 及以下落到
    512 KiB 下限（这时 ``dump_json`` 的 512 KiB 旧口径本来就是对的，不必再收紧）。
    """
    derived = context_window_tokens(model_name) * HISTORY_CACHE_BYTES_PER_TOKEN
    return max(HISTORY_CACHE_MIN_BYTES, min(HISTORY_CACHE_MAX_BYTES, derived))


def history_store_max_bytes() -> int:
    """进程内历史总字节水位（``FACHUAN_PYDANTIC_AI_HISTORY_STORE_MAX_BYTES`` 覆盖）。

    下限钳在 1 MiB：配成 0/负数会让每次保存都自我驱逐，变成「历史永远为空」的隐性故障，
    比配得小更危险；真要把水位调小做验证，直接构造 ``_SessionHistoryStore(max_bytes=...)``。
    """
    raw = os.environ.get(HISTORY_STORE_MAX_BYTES_ENV, "").strip()
    if not raw:
        return DEFAULT_HISTORY_STORE_MAX_BYTES
    try:
        return max(1024 * 1024, int(raw))
    except ValueError:
        logger.warning(
            "%s=%r 无法解析为整数，已回退默认 %d 字节",
            HISTORY_STORE_MAX_BYTES_ENV,
            raw,
            DEFAULT_HISTORY_STORE_MAX_BYTES,
        )
        return DEFAULT_HISTORY_STORE_MAX_BYTES


def summary_input_max_chars(model_name: str | None = None) -> int:
    """摘要输入漏斗的字符上限：按上下文预算派生，夹在 ``[12k, 80k]``（口径见常量注释）。"""
    derived = int(context_window_tokens(model_name) * SUMMARY_INPUT_CHAR_RATIO)
    return max(SUMMARY_INPUT_MIN_CHARS, min(SUMMARY_INPUT_MAX_CHARS, derived))


def extract_latest_user_prompt(prompt: str) -> tuple[str, bool]:
    """若 ``prompt`` 已被编排层 ``render_transcript`` 包壳，剥出纯净的最新用户消息。

    Returns:
        ``(clean_prompt, was_wrapped)``。未包壳时原样返回 ``(prompt, False)``。
    """
    if prompt.startswith(_TRANSCRIPT_HEADER) and _LATEST_USER_MARKER in prompt:
        _, _, tail = prompt.rpartition(_LATEST_USER_MARKER)
        return tail, True
    return prompt, False


# ── 进程内有界结构化会话历史存储 ──────────────────────────────────────────


def _message_payload_bytes(messages: list[Any]) -> int:
    """结构化消息的粗略字节账（按各 part 文本长度累加，不序列化）。

    只用来记「进程内总字节水位」的账：每次保存都跑一遍 ``ModelMessagesTypeAdapter.dump_json``
    只为算个尺寸，长会话每轮几十毫秒就花在记账上。真字节数只影响缓存能不能写进 Redis，
    而那个判断只用一次真序列化（``_save_to_shared_cache_sync``）。
    """
    total = 0
    for msg in messages:
        for part in getattr(msg, "parts", ()) or ():
            for attr in ("content", "args"):
                val = getattr(part, attr, None)
                if isinstance(val, str):
                    total += len(val)
                elif isinstance(val, (list, tuple)):
                    total += sum(len(item) if isinstance(item, str) else len(str(item)) for item in val)
                elif val is not None:
                    total += len(str(val))
            total += 64  # 每个 part 的结构开销（part_kind / tool_name / tool_call_id / 时间戳）
        total += 96  # 每条消息的结构开销
    return total


class _SessionHistoryStore:
    """按 ``session_id`` 保存 Pydantic AI 原生 ``list[ModelMessage]``（有界 LRU + 总字节水位）。

    两条不变式：

    1. **不存图片字节**：写入前一律走 ``_strip_binary_for_cache`` 把 ``BinaryContent``
       换成紧凑占位。否则一次带 4 张图的轮次就能将几 MiB 二进制钉在进程里，且跟跨进程
       缓存的内容不一致（一个 worker 热缓存看得见图、另一个看不见），调试时根本对不齐。
       代价是下一轮从历史里看到的只有占位——与 Redis 回填路径本来一致，且本轮首包
       已经把原图直入过了。
    2. **总字节与条数双封顶**：超限时驱逐**最旧**会话（LRU 顺序）并留 WARNING，
       绝不静默丢——丢历史在律师眼里就是「AI 失忆」。
    """

    def __init__(
        self,
        *,
        max_sessions: int = MAX_CACHED_SESSIONS,
        max_bytes: int | None = None,
    ) -> None:
        self._max_sessions = max_sessions
        #: ``None`` → 每次保存时读 env（部署运行期可调，见 ``history_store_max_bytes``）。
        self._max_bytes = max_bytes
        self._store: OrderedDict[str, list[Any]] = OrderedDict()
        self._sizes: dict[str, int] = {}
        self._total_bytes = 0
        #: 事件循环线程与 ``sync_to_async(thread_sensitive=False)`` 线程池会并发改同一份账本
        #: （save/get 在事件循环、clear/fork 在线程池），没有锁时多步更新会交错致水位漂移。
        self._lock = threading.RLock()

    @property
    def total_bytes(self) -> int:
        """当前所有会话占用的估算字节数（水位账本，供诊断与测试读取）。"""
        with self._lock:
            return self._total_bytes

    def _byte_limit(self) -> int:
        return self._max_bytes if self._max_bytes is not None else history_store_max_bytes()

    def get(self, session_id: str) -> list[Any] | None:
        with self._lock:
            messages = self._store.get(session_id)
            if messages is None:
                return None
            self._store.move_to_end(session_id)
            return list(messages)

    def save(self, session_id: str, messages: list[Any]) -> None:
        if not session_id:
            return
        with self._lock:
            sanitized = _strip_binary_for_cache(list(messages))
            size = _message_payload_bytes(sanitized)
            previous = self._sizes.pop(session_id, 0)
            self._store[session_id] = sanitized
            self._sizes[session_id] = size
            self._total_bytes += size - previous
            self._store.move_to_end(session_id)

            while len(self._store) > self._max_sessions:
                self._drop_oldest("会话数超上限")

            limit = self._byte_limit()
            while self._total_bytes > limit and len(self._store) > 1:
                self._drop_oldest("总字节超水位")
            if self._total_bytes > limit:
                # 只剩当前这一份仍超水位：留着就是无界（下一轮更大），丢了就是本轮全失，
                # 取丢并额外告警——至少日志里能查到「这个会话太大，进程内缓存装不下」。
                dropped = self._drop_oldest("单会话已超总字节水位")
                if dropped == session_id:
                    logger.warning(
                        "pydantic-ai 单会话结构化历史 %dB 已超进程内总水位 %dB，本次不缓存 session=%s",
                        size,
                        limit,
                        session_id,
                    )

    def _drop_oldest(self, reason: str) -> str | None:
        """驱逐最旧会话，返回被驱逐的 ``session_id``（空表返回 ``None``）。"""
        if not self._store:
            return None
        session_id, _ = self._store.popitem(last=False)
        size = self._sizes.pop(session_id, 0)
        self._total_bytes -= size
        logger.warning(
            "pydantic-ai 进程内结构化历史驱逐最旧会话 reason=%s session=%s bytes=%d 剩余会话=%d 剩余字节=%d",
            reason,
            session_id,
            size,
            len(self._store),
            self._total_bytes,
        )
        return session_id

    def clear(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._store.clear()
                self._sizes.clear()
                self._total_bytes = 0
            else:
                self._store.pop(session_id, None)
                self._total_bytes -= self._sizes.pop(session_id, 0)


_HISTORY_STORE = _SessionHistoryStore()


def get_history_store() -> _SessionHistoryStore:
    return _HISTORY_STORE


def _history_cache_key(session_id: str) -> str:
    return f"{HISTORY_CACHE_PREFIX}{session_id}"


def _strip_binary_for_cache(messages: list[Any]) -> list[Any]:
    """写缓存（跨进程 Redis / 进程内 LRU）前把二进制部件换成紧凑文本占位。

    覆盖**所有** ``content`` 为列表的 part：用户直入的 ``BinaryContent`` 会被替换，
    工具返回里夹带的二进制部件同样会被替换。否则一次带 4 张大图的轮次既能把几 MiB
    钉在长驻进程里，也能把 JSON 载荷直接顶过上限（超限之后整份都不缓存）。
    """
    from pydantic_ai.messages import BinaryContent

    cleaned: list[Any] = []
    for msg in messages:
        new_parts: list[Any] = []
        changed = False
        for part in getattr(msg, "parts", ()) or ():
            content = getattr(part, "content", None)
            if isinstance(content, (list, tuple)) and any(isinstance(item, BinaryContent) for item in content):
                new_parts.append(
                    replace(
                        part,
                        content=[
                            f"[历史多模态附件:{item.media_type}]" if isinstance(item, BinaryContent) else item
                            for item in content
                        ],
                    )
                )
                changed = True
            else:
                new_parts.append(part)
        cleaned.append(replace(msg, parts=new_parts) if changed else msg)
    return cleaned


def _save_to_shared_cache_sync(session_id: str, messages: list[Any], *, model_name: str | None = None) -> None:
    """用 ``ModelMessagesTypeAdapter`` 序列化并写入跨进程 Django cache（fail-open）。

    ``model_name`` 决定载荷上限的上下文预算（见 :func:`history_cache_max_bytes`）；
    不知模型时按默认预算算，不把缓存能力压到最小的那个模型。
    """
    if not session_id or not messages:
        return
    try:
        from django.core.cache import cache
        from pydantic_ai.messages import ModelMessagesTypeAdapter

        sanitized = _strip_binary_for_cache(messages)
        payload = ModelMessagesTypeAdapter.dump_json(sanitized)
        limit = history_cache_max_bytes(model_name)
        if len(payload) > limit:
            # 不许静默 debug：这条一旦触发，跨 worker 就回不到热历史，且没有任何用户可见提示
            logger.warning(
                "pydantic-ai 结构化历史 %dB 超跨进程缓存上限 %dB（预算派生），本轮仅留进程内缓存 session=%s",
                len(payload),
                limit,
                session_id,
            )
            # 不清掉同 key 旧载荷，别的 worker 会命中上一轮短历史（缺最新轮次）且不回落到 DB
            cache.delete(_history_cache_key(session_id))
            return
        cache.set(_history_cache_key(session_id), payload, timeout=HISTORY_CACHE_TTL_SECONDS)
    except _SHARED_CACHE_ERRORS:
        logger.debug("pydantic-ai 写跨进程结构化历史缓存失败（降级为进程内 LRU）session=%s", session_id, exc_info=True)


def _load_from_shared_cache_sync(session_id: str) -> list[Any] | None:
    """从跨进程 Django cache 还原原生 ``ModelMessage`` 列表（fail-open）。"""
    if not session_id:
        return None
    try:
        from django.core.cache import cache
        from pydantic_ai.messages import ModelMessagesTypeAdapter

        raw = cache.get(_history_cache_key(session_id))
        if not raw:
            return None
        return list(ModelMessagesTypeAdapter.validate_json(raw))
    except _SHARED_CACHE_ERRORS:
        logger.debug("pydantic-ai 读跨进程结构化历史缓存失败（降级为 DB 回填）session=%s", session_id, exc_info=True)
        return None


def _delete_from_shared_cache_sync(session_id: str) -> None:
    if not session_id:
        return
    try:
        from django.core.cache import cache

        cache.delete(_history_cache_key(session_id))
    except CACHE_ERRORS:
        logger.debug("pydantic-ai 清理跨进程历史缓存失败 session=%s", session_id)


def clear_session_history(session_id: str) -> None:
    """同时清理本进程 LRU 与跨进程共享缓存中的会话结构化历史（会话删除/重生成/测试用）。"""
    if not session_id:
        return
    _HISTORY_STORE.clear(session_id)
    _delete_from_shared_cache_sync(session_id)


def _load_session_history_from_db(session_id: str) -> list[Any]:
    """按 ``session_id`` 从 DB 回填结构化历史（供 Fork 在热缓存/共享缓存都空时兜底）。"""
    from ..models import AgentSession

    try:
        session = AgentSession.objects.filter(session_id=session_id).first()
        if session is None:
            return []
        rows = _load_db_rows_sync(session)
        if not rows:
            return []
        return _reconstruct_from_db_rows(rows, current_prompt="")
    except (DatabaseError, RuntimeError):
        logger.debug("pydantic-ai Fork 回填 DB 历史失败 session=%s", session_id, exc_info=True)
        return []


def fork_session_history(source_session_id: str, target_session_id: str) -> bool:
    """把原会话的结构化历史复制给 Fork 出的新会话（热 LRU → 跨进程共享缓存 → DB 回填）。"""
    if not source_session_id or not target_session_id:
        return False
    messages = (
        _HISTORY_STORE.get(source_session_id)
        or _load_from_shared_cache_sync(source_session_id)
        or _load_session_history_from_db(source_session_id)
    )
    if not messages:
        return False
    _HISTORY_STORE.save(target_session_id, messages)
    _save_to_shared_cache_sync(target_session_id, messages)
    return True


def _reconstruct_from_db_rows(rows: list[Any], *, current_prompt: str) -> list[Any]:
    """把 ``AgentMessage`` 列表还原为 Pydantic AI ``ModelRequest`` / ``ModelResponse`` 列表。"""
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    # 跳过尾部刚刚由编排层落库的当前这一条 user 消息（它会作为本轮 prompt 传入）
    trimmed = list(rows)
    if trimmed:
        last = trimmed[-1]
        if (
            getattr(last, "role", "") == "user"
            and str(getattr(last, "content", "") or "").strip() == current_prompt.strip()
        ):
            trimmed.pop()

    reconstructed: list[Any] = []
    for row in trimmed:
        role = str(getattr(row, "role", "") or "")
        content = str(getattr(row, "content", "") or "").strip()
        if not content:
            continue
        if role == "user":
            reconstructed.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        elif role == "assistant":
            reconstructed.append(ModelResponse(parts=[TextPart(content=content)]))
        elif role == "tool":
            tool_name = str(getattr(row, "tool_name", "") or "tool")
            reconstructed.append(ModelRequest(parts=[UserPromptPart(content=f"[历史工具结果:{tool_name}]\n{content}")]))
    return reconstructed


def _load_db_rows_sync(session: Any) -> list[Any]:
    from ..models import AgentMessage

    pk = getattr(session, "pk", None)
    if pk is None:
        return []
    # 与 session_service.list_messages 同口径：排除被重生成/续写取代的旧回答，
    # 避免冷启动回填把已作废的历史错误回答重新喂给模型。
    superseded = Q(metadata__has_key="superseded") & Q(metadata__superseded=True)
    rows = list(
        AgentMessage.objects.filter(session_id=pk)
        .exclude(superseded)
        .order_by("-created_at", "-id")[:DB_BACKFILL_LIMIT]
    )
    rows.reverse()
    return rows


async def load_session_history(
    *,
    session: Any,
    raw_prompt: str,
    isolated: bool,
) -> tuple[str, list[Any]]:
    """返回 ``(本轮纯净 user_prompt, 结构化 message_history)``。

    - ``isolated=True``：严格零读写，原样返回 ``(raw_prompt, [])``；
    - ``isolated=False``：先剥离编排层的 transcript 外壳，再优先从热缓存取结构化
      ``ModelMessage``；冷启动未命中时从 DB 回填；若热缓存和 DB 均无历史，则保留
      原始 ``raw_prompt``（确保测试/桩会话不丢编排层给的上下文）。
    """
    if isolated:
        return raw_prompt, []

    session_id = str(getattr(session, "session_id", "") or "")
    clean_prompt, was_wrapped = extract_latest_user_prompt(raw_prompt)

    cached = _HISTORY_STORE.get(session_id)
    if cached:
        return clean_prompt, cached

    shared = await sync_to_async(_load_from_shared_cache_sync, thread_sensitive=False)(session_id)
    if shared:
        _HISTORY_STORE.save(session_id, shared)
        return clean_prompt, shared

    try:
        rows = await sync_to_async(_load_db_rows_sync, thread_sensitive=True)(session)
    except (DatabaseError, RuntimeError):
        rows = []

    if rows:
        reconstructed = _reconstruct_from_db_rows(rows, current_prompt=clean_prompt)
        if reconstructed:
            return clean_prompt, reconstructed

    # 无结构化历史可用时：若编排层已包了 transcript 则保留原串，绝不静默失忆
    return (raw_prompt if was_wrapped else clean_prompt), []


def save_session_history(*, session: Any, messages: list[Any], isolated: bool) -> None:
    if isolated or not messages:
        return
    session_id = str(getattr(session, "session_id", "") or "")
    if session_id:
        _HISTORY_STORE.save(session_id, messages)
        model_name = str(getattr(session, "llm_model", "") or "").strip() or None
        _save_to_shared_cache_sync(session_id, messages, model_name=model_name)


# ── Token 估算与安全切割点 ────────────────────────────────────────────────


def estimate_text_tokens(text: str) -> int:
    """按中英字符密度保守估算文本 token 数（CJK ~1.2 tok/字，ASCII/数字 ~0.4 tok/字符）。

    中文法律文书在常见 BPE 分词器（Qwen / Kimi / Claude）下通常落在 0.9–1.3 token/字，
    用保守偏高口径可确保自动压缩在真正撞上模型窗口**之前**触发。
    """
    if not text:
        return 0
    cjk_count = len(_CJK_CHAR_RE.findall(text))
    other_count = len(text) - cjk_count
    return max(1, int(cjk_count * 1.2 + other_count * 0.4))


def _part_estimated_tokens(part: Any) -> int:
    total = 0
    for attr in ("content", "args"):
        val = getattr(part, attr, None)
        if isinstance(val, str):
            total += estimate_text_tokens(val)
        elif isinstance(val, (list, tuple)):
            for item in val:
                if isinstance(item, str):
                    total += estimate_text_tokens(item)
                elif hasattr(item, "data") and hasattr(item, "media_type"):
                    total += _BINARY_PART_ESTIMATED_TOKENS
                elif item is not None:
                    total += estimate_text_tokens(str(item))
        elif val is not None:
            total += estimate_text_tokens(str(val))
    return total


def estimate_messages_tokens(messages: list[Any]) -> int:
    """保守估算消息列表的 token 数（区分 CJK 与 ASCII 密度 + 单条消息结构开销）。"""
    tokens = 0
    for msg in messages:
        parts = getattr(msg, "parts", ()) or ()
        for part in parts:
            tokens += _part_estimated_tokens(part)
        tokens += 12
    return tokens


def _has_tool_return(message: Any) -> bool:
    for part in getattr(message, "parts", ()) or ():
        if getattr(part, "part_kind", "") in ("tool-return", "retry-prompt"):
            return True
    return False


def _has_tool_call(message: Any) -> bool:
    for part in getattr(message, "parts", ()) or ():
        if getattr(part, "part_kind", "") == "tool-call":
            return True
    return False


def _has_compaction_part(message: Any) -> bool:
    for part in getattr(message, "parts", ()) or ():
        if getattr(part, "part_kind", "") == "compaction":
            return True
    return False


def find_safe_split_index(messages: list[Any], *, keep_recent: int = KEEP_RECENT_MESSAGES) -> int:
    """找一个不拆断 ``tool_call`` / ``tool_return`` 对的安全切割点，返回旧段长度。"""
    n = len(messages)
    if n <= keep_recent:
        return 0
    split = n - keep_recent
    # 尾部第一条不能是 tool-return（必须带上前面配对的 tool-call response），
    # 也不能让旧段最后一条悬着一个未配对的 tool-call。
    while split > 0 and (_has_tool_return(messages[split]) or _has_tool_call(messages[split - 1])):
        split -= 1
    return split


def _render_messages_for_summary(
    messages: list[Any],
    *,
    max_chars: int | None = None,
    model_name: str | None = None,
) -> str:
    """把消息渲染成摘要输入文本，超 ``max_chars`` 时头尾双保留地裁剪。

    ``max_chars=None`` 按上下文预算派生（``summary_input_max_chars``）：预算越小漏斗越窄，
    预算再大也超不过 ``SUMMARY_INPUT_MAX_CHARS``——过大的输入漏斗会把摘要模型自己顶爆。
    硬锚点台账（``extract_legal_hard_anchors``）与确定性兜底摘要仍然传自己的小口径，
    它们的目的是「不漏字」与「不停链路」，不是覆盖全量历史。
    """
    limit = summary_input_max_chars(model_name) if max_chars is None else max_chars
    lines: list[str] = []
    for msg in messages:
        for part in getattr(msg, "parts", ()) or ():
            pk = getattr(part, "part_kind", "")
            if pk == "user-prompt":
                lines.append(f"【律师】{str(getattr(part, 'content', '') or '')[:3000]}")
            elif pk == "text":
                lines.append(f"【助手】{str(getattr(part, 'content', '') or '')[:3000]}")
            elif pk == "compaction":
                lines.append(f"【历史摘要】{str(getattr(part, 'content', '') or '')[:3000]}")
            elif pk == "tool-call":
                lines.append(f"【调工具:{getattr(part, 'tool_name', '')}】{str(getattr(part, 'args', ''))[:800]}")
            elif pk in ("tool-return", "retry-prompt"):
                lines.append(f"【工具结果:{getattr(part, 'tool_name', '')}】{str(getattr(part, 'content', ''))[:1500]}")
    joined = "\n\n".join(lines)
    if len(joined) > limit:
        # 头尾双保留：前 35% 守住首轮案情/主体/标的额硬锚点，后 65% 守住最新进展
        marker = "\n\n...[中间对话已略，保留首部案情锚点与尾部最新进展]...\n\n"
        budget = max(0, limit - len(marker))
        if budget < 40:
            return joined[:limit]
        head_budget = max(1, int(budget * 0.35))
        tail_budget = max(0, budget - head_budget)
        return f"{joined[:head_budget]}{marker}{joined[-tail_budget:] if tail_budget else ''}"
    return joined


#: 法律硬锚点正则（与 ``pi/compaction-takeover.ts`` 同源并补全司法解释文号/大写金额/外币/中文期限/之一条款）。
_ANCHOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "案号与文号",
        re.compile(
            r"(?:[\u4e00-\u9fa5]{1,3}[释发办字通])?[（(\[〔]\s*\d{4}\s*[）)\]〕]\s*"
            r"[\u4e00-\u9fa5A-Za-z0-9]{0,20}?\d{1,8}\s*号"
        ),
    ),
    (
        "引用法条",
        re.compile(
            r"《[^》]{2,40}》\s*第[一二三四五六七八九十百千零〇\d]+条"
            r"(?:之[一二三四五六七八九十\d]+)?"
            r"(?:第[一二三四五六七八九十百千零〇\d]+[款项])?"
        ),
    ),
    (
        "金额",
        re.compile(
            r"(?:\d[\d,]*(?:\.\d+)?\s*(?:万|亿)?\s*(?:人民币|美|港|欧|日|英)?(?:元|镑|港币)|"
            r"(?:人民币|美元|港币|欧元)?[壹贰叁肆伍陆柒捌玖拾佰仟万亿零整]{2,20}元)"
        ),
    ),
    ("关键日期", re.compile(r"(?:\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)")),
    (
        "期限提示",
        re.compile(
            r"(?:(?:还有|剩余|逾期)\s*[\d一二三四五六七八九十百千零〇]+\s*[天日月年]|"
            r"(?:上诉|举证|答辩|履行|有效|申请|质证|异议|宽限|催告|诉讼时效)期[限间]?"
            r"(?:为|是|共|不超过|不少于)?\s*[\d一二三四五六七八九十百千零〇]+\s*[天日月年]|"
            r"[\d一二三四五六七八九十百千零〇]+\s*[天日]内)"
        ),
    ),
)


def _anchor_source_text(messages: list[Any]) -> str:
    """硬锚点抽取的原文拼装：**不按部件截断、不按总长漏斗**（与摘要输入漏斗刻意不同）。

    摘要漏斗为了不把摘要模型顶爆会按部件截到 3000/1500/800 字符且总量封顶 80k；
    硬锚点台账的契约是「零漏字」，复用那条漏斗会让第 3001 字符之后的案号/金额静默消失。
    """
    chunks: list[str] = []
    for msg in messages:
        for part in getattr(msg, "parts", ()) or ():
            pk = getattr(part, "part_kind", "")
            if pk in ("user-prompt", "text", "compaction"):
                chunks.append(str(getattr(part, "content", "") or ""))
            elif pk == "tool-call":
                chunks.append(f"{getattr(part, 'tool_name', '')} {getattr(part, 'args', '')}")
            elif pk in ("tool-return", "retry-prompt"):
                chunks.append(str(getattr(part, "content", "") or ""))
    return "\n".join(chunks)


def extract_legal_hard_anchors(messages: list[Any]) -> str:
    """从消息中确定性机械抽取案号、法条、金额、日期与期限台账（零 LLM 幻觉、零漏字）。"""
    text_blob = _anchor_source_text(messages)
    if not text_blob:
        return ""
    lines: list[str] = []
    for label, pattern in _ANCHOR_PATTERNS:
        found: list[str] = []
        seen: set[str] = set()
        for match in pattern.finditer(text_blob):
            val = re.sub(r"\s+", "", match.group(0))
            if 2 <= len(val) <= 60 and val not in seen:
                seen.add(val)
                found.append(val)
        if found:
            lines.append(f"- {label}：{'、'.join(found)}")
    if not lines:
        return ""
    return "【硬锚点台账（正则机械抽取，零改写）】\n" + "\n".join(lines)


def _fallback_deterministic_summary(messages: list[Any]) -> str:
    """摘要模型失败时的确定性兜底摘要（保留硬锚点台账 + 最近关键片段，不丢上下文也不炸主链路）。"""
    anchors = extract_legal_hard_anchors(messages)
    snippet = _render_messages_for_summary(messages, max_chars=4000)
    header = "【早期对话确定性摘要（摘要模型暂不可用，已裁剪保留要点）】"
    return f"{anchors}\n\n{header}\n{snippet}" if anchors else f"{header}\n{snippet}"


# ── 中文法律上下文自动压缩 Capability ─────────────────────────────────────


@dataclass
class ContextGauge:
    """跟踪本轮实时上下文水位（供 ``PydanticAiRunResult`` 与 ``LiveBackendHandle.get_stats`` 读取）。"""

    context_used: int = 0
    context_total: int = DEFAULT_CONTEXT_WINDOW
    compactions: int = 0
    last_actual_input_tokens: int = 0
    baseline_tokens: int = 0
    tool_schema_tokens: int = 0


async def summarize_messages_legal(
    older: list[Any],
    *,
    summary_model: Any | None,
    model_name: str | None = None,
) -> str:
    """用「确定性法律硬锚点台账 + 中文法律工作备忘 LLM 摘要」双轨压缩早期消息。

    ``model_name`` 只用于把摘要输入漏斗对齐到本轮上下文预算（见
    :func:`summary_input_max_chars`），传 ``None`` 时按默认预算算。
    """
    from pydantic_ai import Agent

    anchors = extract_legal_hard_anchors(older)
    summary_text = ""
    if summary_model is not None:
        try:
            summarizer: Agent[None, str] = Agent(
                summary_model,
                instructions=LEGAL_COMPACTION_SYSTEM_PROMPT,
            )
            source_text = _render_messages_for_summary(older, model_name=model_name)
            result = await summarizer.run(f"请压缩以下早期对话记录：\n\n{source_text}")
            summary_text = (result.output or "").strip()
        except (OSError, RuntimeError, ValueError):
            logger.warning("pydantic-ai 上下文摘要模型调用失败，回退确定性摘要", exc_info=True)
    if not summary_text:
        return _fallback_deterministic_summary(older)
    return f"{anchors}\n\n{summary_text}" if anchors else summary_text


def _choose_compaction_split(
    messages: list[Any],
    *,
    keep_recent: int,
    threshold: int,
    overflow: bool,
) -> int:
    """选择安全切割点：在保 ``tool_call/tool_return`` 配对前提下，确保压缩后尾部低于水位。

    若固定 ``keep_recent`` 仍含多条超大消息（如单条 4000 字）导致压缩完依旧超过触发线，
    则逐步收缩保留条数（最低保留最后 1 条当前请求），避免下一轮立刻重复压缩付费。
    """
    n = len(messages)
    if n <= 1:
        return 0
    effective_keep = min(keep_recent, max(1, n - 1))
    split = find_safe_split_index(messages, keep_recent=effective_keep)
    if overflow and split <= 0:
        for candidate_keep in range(effective_keep - 1, 0, -1):
            split = find_safe_split_index(messages, keep_recent=candidate_keep)
            if split > 0:
                effective_keep = candidate_keep
                break

    if split <= 0:
        return 0

    # 目标尾部预算：压缩后尾部控制在触发水位的 60% 以内，避免下轮无谓重压。
    # 超窗自愈时必须用**保守假定窗口**：此时已知真实窗口比我们算的小，若还按 1M 预算的
    # 60% 留尾，压完后的请求依旧超窗，而 SDK 只给一次重试（被计费过的尝试不重试）。
    effective_threshold = min(threshold, OVERFLOW_ASSUMED_WINDOW) if overflow else threshold
    tail_budget = max(200, int(effective_threshold * 0.6))
    while effective_keep > 1 and estimate_messages_tokens(messages[split:]) > tail_budget:
        next_keep = effective_keep - 1
        next_split = find_safe_split_index(messages, keep_recent=next_keep)
        if next_split <= split:
            break
        effective_keep = next_keep
        split = next_split
    return split


def _extract_leading_standing_system_parts(messages: list[Any]) -> list[Any]:
    """取出首条 ``ModelRequest`` 开头的常驻 ``SystemPromptPart``（满足 2.77 ``CompactionResult`` 校验）。"""
    from pydantic_ai.messages import ModelRequest

    if not messages or not isinstance(messages[0], ModelRequest):
        return []
    leading: list[Any] = []
    for part in messages[0].parts:
        if getattr(part, "part_kind", "") == "system-prompt" and getattr(part, "scope", None) != "request":
            leading.append(part)
        else:
            break
    return leading


def mask_old_tool_returns(
    messages: list[Any],
    *,
    keep_recent: int = KEEP_RECENT_MESSAGES,
    min_chars: int = _OBSERVATION_MASK_MIN_CHARS,
) -> tuple[list[Any], int]:
    """Tier-1 零成本观察值折叠（对齐 OpenHands ObservationMasking / Claude Code microcompact）。

    在调用昂贵的 LLM 摘要之前，先把安全切割点之前的超长 ``ToolReturnPart`` 正文折叠为紧凑占位，
    完整保留 ``ToolCallPart``、最近轮次以及所有律师/助手自然语言对话。

    Returns:
        ``(masked_messages, masked_count)``。未折叠任何工具结果时原样返回 ``(messages, 0)``。
    """
    from pydantic_ai.messages import ModelRequest, ToolReturnPart

    split = find_safe_split_index(messages, keep_recent=keep_recent)
    if split <= 0:
        return messages, 0

    masked_count = 0
    out: list[Any] = []
    for idx, msg in enumerate(messages):
        if idx >= split or not isinstance(msg, ModelRequest):
            out.append(msg)
            continue
        new_parts: list[Any] = []
        changed = False
        for part in msg.parts:
            # 仅折叠普通 ToolReturnPart，绝不触碰 ToolSearchReturnPart / LoadCapabilityReturnPart
            if type(part) is ToolReturnPart:
                raw_content = part.content
                text_len = len(raw_content) if isinstance(raw_content, str) else len(str(raw_content or ""))
                if text_len >= min_chars:
                    tool_name = str(part.tool_name or "tool")
                    part_any: Any = part
                    new_parts.append(
                        replace(
                            part_any,
                            content=f"[已折叠早期工具返回:{tool_name}（原 {text_len} 字符，核心结论已体现在后续对话中）]",
                        )
                    )
                    changed = True
                    masked_count += 1
                    continue
            new_parts.append(part)
        out.append(replace(msg, parts=new_parts) if changed else msg)
    return (out if masked_count else messages), masked_count


def build_compaction_capability(
    *,
    summary_model: Any | None,
    sink: Any,
    gauge: ContextGauge,
    session: Any = None,
    isolated: bool = False,
    model_name: str | None = None,
    trigger_tokens: int | None = None,
    keep_recent: int = KEEP_RECENT_MESSAGES,
) -> Any:
    """构造两级中文法律自动压缩 Capability（Tier-1 零成本观察值折叠 + Tier-2 原生 ``compact_history``）。

    - ``before_model_request``：先做水位评估；若超阈值，优先尝试 Tier-1 零成本折叠早期超长
      ``ToolReturnPart``（对齐 OpenHands ObservationMasking / pydantic-ai-harness TieredCompaction），
      折叠后已降回安全水位则零额外 LLM 开销；仍超阈值再调 ``ctx.request_compaction(reason="threshold")``；
    - ``compact_history``：同时承接主动阈值压缩与上游拒收后的 ``context_overflow`` 自动自愈，
      返回 ``CompactionResult(messages=..., part=CompactionPart(...))``，由 Pydantic AI 核心
      在模型响应成功后**真正替换 ``ctx.state.message_history``**。
    """
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.capabilities.compaction import CompactionResult
    from pydantic_ai.exceptions import UserError
    from pydantic_ai.messages import CompactionPart, ModelRequest

    threshold = compact_trigger_tokens(model_name) if trigger_tokens is None else trigger_tokens
    gauge.context_total = context_window_tokens(model_name)

    class _LegalCompactionCapability(AbstractCapability[Any]):
        async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
            from .pydantic_ai_discovery import request_tool_tokens

            params = getattr(request_context, "model_request_parameters", None)
            if params is not None:
                cost = request_tool_tokens(params, getattr(ctx, "discovered_tool_names", None))
                gauge.baseline_tokens += cost - gauge.tool_schema_tokens
                gauge.tool_schema_tokens = cost
            messages = list(request_context.messages)
            est = estimate_messages_tokens(messages) + gauge.baseline_tokens
            pressure = max(est, gauge.last_actual_input_tokens)
            gauge.context_used = pressure
            if pressure < threshold:
                return request_context

            # Tier-1：先零成本折叠早期超长工具输出；若仅靠折叠即可降至阈值 85% 以下，免调摘要模型
            masked, masked_count = mask_old_tool_returns(messages, keep_recent=keep_recent)
            if masked_count > 0:
                masked_est = estimate_messages_tokens(masked) + gauge.baseline_tokens
                if masked_est < int(threshold * 0.85):
                    gauge.context_used = masked_est
                    gauge.last_actual_input_tokens = 0
                    logger.info(
                        "pydantic-ai Tier-1 观察值折叠命中 masked_tools=%d est_before=%d est_after=%d",
                        masked_count,
                        est,
                        masked_est,
                    )
                    return replace(request_context, messages=masked)

            # 若历史首条已是压缩摘要，要求摘要之后又累计了足够多新消息才再次触发阈值压缩，
            # 防止刚刚压缩完一轮就在下一轮立即重压同一份摘要。
            already_compacted = bool(messages) and _has_compaction_part(messages[0])
            if already_compacted and len(messages) <= keep_recent + 2:
                return request_context

            split = _choose_compaction_split(
                messages,
                keep_recent=keep_recent,
                threshold=threshold,
                overflow=False,
            )
            if split <= 1:
                return request_context

            req_fn = getattr(ctx, "request_compaction", None)
            if callable(req_fn):
                try:
                    req_fn(reason="threshold")
                except UserError:
                    # RunContext 不在真实 agent 运行内（单测/桩）：公开 API 明确抛 UserError，按未触发处理
                    logger.debug("pydantic-ai request_compaction 不可用，跳过本次阈值压缩请求")
            return request_context

        async def compact_history(self, ctx: Any, request: Any) -> Any:
            del ctx
            messages = list(request.messages)
            overflow = getattr(request, "reason", "") == "context_overflow"
            split = _choose_compaction_split(
                messages,
                keep_recent=keep_recent,
                threshold=threshold,
                overflow=overflow,
            )
            if split <= 0 or (not overflow and split <= 1):
                return None

            older = messages[:split]
            recent = messages[split:]
            if not recent or not isinstance(recent[-1], ModelRequest):
                return None

            standing_sys_parts = _extract_leading_standing_system_parts(messages)
            sink.push({"type": "compaction", "phase": "start"})
            summary_text = await summarize_messages_legal(
                older,
                summary_model=summary_model,
                model_name=model_name,
            )

            compaction_part = CompactionPart(
                content=f"【早期对话法律工作备忘（系统自动压缩）】\n{summary_text}",
            )
            summary_msg = ModelRequest(parts=[*standing_sys_parts, compaction_part])
            compacted = [summary_msg, *recent]

            gauge.last_actual_input_tokens = 0
            gauge.context_used = estimate_messages_tokens(compacted) + gauge.baseline_tokens
            gauge.compactions += 1
            if session is not None and not isolated:
                from .pydantic_ai_prompt import invalidate_memory_snapshot

                invalidate_memory_snapshot(str(getattr(session, "session_id", "") or ""))
            logger.info(
                "pydantic-ai 上下文自动压缩完成 reason=%s before=%d after=%d est_tokens=%d",
                getattr(request, "reason", "threshold"),
                len(messages),
                len(compacted),
                gauge.context_used,
            )
            sink.push({"type": "compaction", "phase": "end", "summary": summary_text[:2000]})
            return CompactionResult(
                messages=compacted,
                part=compaction_part,
                handler="fachuan_legal_compaction",
            )

        async def after_model_request(self, ctx: Any, *, request_context: Any, response: Any) -> Any:
            del ctx, request_context
            usage = getattr(response, "usage", None)
            actual_input = int(getattr(usage, "input_tokens", 0) or 0)
            if actual_input > 0:
                gauge.last_actual_input_tokens = actual_input
                gauge.context_used = actual_input
            return response

    return _LegalCompactionCapability()


async def compact_session_now(
    *,
    session: Any,
    summary_model: Any | None,
    keep_recent: int = 4,
) -> tuple[bool, int | None, int | None]:
    """手动触发中文法律上下文压缩并持久化回热缓存 + 跨进程缓存。

    Returns:
        ``(compacted, context_used_tokens, context_total_tokens)``；历史不足以压缩时
        返回 ``(False, None, None)``。
    """
    from pydantic_ai.messages import CompactionPart, ModelRequest

    _, messages = await load_session_history(session=session, raw_prompt="", isolated=False)
    if len(messages) <= 2:
        return False, None, None

    effective_keep = min(keep_recent, max(2, len(messages) // 2))
    split = find_safe_split_index(messages, keep_recent=effective_keep)
    if split <= 0:
        # 全部都是近期消息时，保留最后 2 条并压缩前面部分（仍保持 tool_call/return 配对）
        split = find_safe_split_index(messages, keep_recent=2)
    if split <= 0:
        return False, None, None

    older = messages[:split]
    recent = messages[split:]
    model_hint = str(getattr(session, "llm_model", "") or "").strip() or None
    summary_text = await summarize_messages_legal(older, summary_model=summary_model, model_name=model_hint)
    # 与自动压缩同口径：摘要用原生 CompactionPart（SDK 保证以 conversation_summary 语义送模型，
    # 且后续 _has_compaction_part 能识别「已压缩」避免立刻重压）。
    summary_msg = ModelRequest(
        parts=[
            *_extract_leading_standing_system_parts(messages),
            CompactionPart(content=f"【早期对话法律工作备忘（手动压缩）】\n{summary_text}"),
        ]
    )
    compacted = [summary_msg, *recent]
    save_session_history(session=session, messages=compacted, isolated=False)
    from .pydantic_ai_prompt import invalidate_memory_snapshot

    invalidate_memory_snapshot(str(getattr(session, "session_id", "") or ""))
    used = estimate_messages_tokens(compacted)
    total = context_window_tokens(model_hint)
    return True, used, total
