"""会话 / 消息 / 统计 / 压缩的请求响应契约。"""

from __future__ import annotations

import re
from typing import Any

from ninja import Schema
from pydantic import field_validator

#: 幂等键的合法形态。上限 64 = ``AgentMessage.idempotency_key`` 的列宽（超了会被
#: 数据库截断/拒写，那会把「去重」变成 500）；字符集覆盖 ``crypto.randomUUID()``
#: 的 ``0-9a-f-`` 与常见的 ``nanoid``（``A-Za-z0-9_-``），别的形态一律不收。
_IDEMPOTENCY_KEY_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")


class SessionIn(Schema):
    """创建会话请求体。

    不接受模型参数：模型由服务端按 LLMProvider 配置解析，客户端传了也不会生效，
    所以不在契约里留这个诱饵（``SessionOut.llm_model`` 回报的是实际使用的模型）。
    """

    title: str = ""
    #: 来源入口：chat（对话页）/ case（案件内）/ contract（合同内）/ task（任务式）
    origin: str = "chat"
    case_id: int | None = None
    contract_id: int | None = None
    #: 本会话用哪个 agent 后端（默认 `pi`）。
    #:
    #: **刻意留在契约里**（与模型参数相反：模型由服务端解析、客户端传了不生效）：
    #: agent 后端是用户的选择而非部署配置，同一律师可能在不同会话里分别问
    #: pi 和其他后端做对比，所以必须是客户端可指定的。
    #: 未注册的 kind 在创建时拒绝（而不是静默回退到 pi），否则用户以为换了后端
    #: 实际没换——这种「假切换」比报错更难发现。
    agent_kind: str = "pi"
    #: 用哪个 Bot 服务这个会话（``/agent/bots`` 的 ``bot_id``）。
    #:
    #: 传了就以 Bot 的 ``agent_kind`` / ``model`` 为准，**覆盖** ``agent_kind``——
    #: Bot 的意义就是「这一套配置」，让请求里的字段再赢一次等于 Bot 形同虚设。
    #: 空 = 裸会话（历史行为完全不变：还是按 ``agent_kind`` + 服务端解析的模型走）。
    bot_id: str | None = None


class SessionOut(Schema):
    """会话输出。``llm_model`` 为最近一轮对话实际使用的模型（未对话过为空）。"""

    session_id: str
    title: str
    status: str
    llm_model: str
    #: 本会话使用的 agent 后端。历史会话回填为 `pi`。
    agent_kind: str = "pi"
    #: 服务这个会话的 Bot；空串 = 裸会话，未绑定任何 Bot（前端据此决定显不显示 chip）。
    bot_id: str = ""
    origin: str
    case_id: int | None = None
    contract_id: int | None = None
    #: 任务式会话的进度（queued/running/succeeded/failed/cancelled）；
    #: 非 task 会话为空串。
    task_state: str = ""
    task_id: str = ""
    task_error: str = ""
    task_finished_at: str = ""
    #: 业务范围名（案件名 / 委托人客户名），由列表接口批量注水，
    #: 供前端按业务分组展示；通用与任务会话为空串。
    scope_name: str = ""
    created_at: str
    updated_at: str


class SessionRenameIn(Schema):
    """重命名会话请求体。"""

    title: str


class AgentSpecIn(Schema):
    """本轮一个参与方：后端 / Bot + 模型 + 思考档位 + 角色 + 知识域 + 专属知识库。"""

    #: 后端 kind（``SessionIn.agent_kind`` 的合法取值）；传了 ``bot_id`` 时可省略由 Bot 解析。
    kind: str = ""
    #: 绑定命名 Bot 的 UUID；传了则以该 Bot 独立成栏（允许同引擎跑多个不同 Bot）。
    bot_id: str | None = None
    #: 可选显式栏位 ID；缺省时有 ``bot_id`` 派生 ``bot:<short>``，否则取 ``kind``。
    lane_id: str | None = None
    #: 栏头显示名（Bot 名或自定义专家名）。
    label: str | None = None
    #: 该栏用的模型；空/``None`` = 用 Bot 模型或平台默认。
    model: str | None = None
    #: 本轮的思考档位（``off`` / ``minimal`` / ``low`` / ``medium`` / ``high`` /
    #: ``xhigh`` / ``max``）；空/``None`` = 平台默认（与引入本字段前的行为一致）。
    #: 各 harness 的合法档位见 ``GET /agent/backends`` 的 ``thinking_levels``。
    thinking_level: str | None = None
    #: 本栏的角色说明（一段文本，注入该栏系统提示）；空/``None`` = 不加角色说明。
    role: str | None = None
    #: 本栏的知识域（收窄该栏可用工具面）；空/``None`` / 未识别值 = 全量工具面。
    #: 合法取值见 ``services/chat/knowledge_scope.SCOPES``。
    knowledge_scope: str | None = None
    #: 本栏绑定的知识库 UUID 列表（可与其他栏配相同或不同的私有文档库 / 威科 / 法宝 / 企查查 / 天眼查）。
    knowledge_base_ids: list[str] | None = None


class MessageIn(Schema):
    """发消息请求体。"""

    message: str
    #: 本轮要同时问哪几个 agent，可逐栏指定模型。
    #:
    #: 空 / ``None`` = 用会话自己选的后端单跑。长度 1 = 单跑那一个。
    #: 长度 ≥2 = 多答，各栏并排显示。
    #:
    #: **两种形态混用**：新前端发 ``[{"kind":"pi","model":"kimi-2.6"},
    #: {"kind":"dsh"}]``，老前端发 ``["pi","dsh"]``。两种都必须能过校验——
    #: 选模型的收益不该以「旧前端全挂（422）」为代价。归一化在
    #: ``services/chat/multi.normalize_agents``（字符串/字典/``AgentSpec`` 都认）。
    #:
    #: **为什么是显式清单而不是「让后端自己挑」**：加第 4、5 个 agent 时编排层
    #: 不该有任何改动。让调用方把本轮参与方说清楚，注册表里多一个 kind 不需要
    #: 动 ``multi.py`` 一个字。
    #:
    #: 上限见 ``services/chat/multi.MAX_ANSWERS``（超了 API 层返回 400，不静默
    #: 截断——静默截断会让用户以为选中的都跑了）。
    agents: list[AgentSpecIn | str] | None = None
    #: 旧前端的「双答」开关，等价于 ``agents=[会话默认, 次选]``。
    #:
    #: **保留是为了兼容**：老客户端只会发 ``dual: true``。两处都给时 ``agents``
    #: 优先（显式 > 隐式）。新前端请直接用 ``agents``。
    #:
    #: **默认 False**：成本随栏数线性增长，不能默认开。这不是会话级属性——律师
    #: 可以逐轮决定要不要对比，所以放在消息请求体而不是 ``SessionIn`` 里。
    dual: bool = False
    #: 客户端幂等键：**同一次发送的重试必须复用同一个值**（换一次用户操作就换一个）。
    #:
    #: 服务端凭它在 ``(session, role, idempotency_key)`` 上判重（见
    #: ``AgentMessage.Meta.constraints``）：同键的第二次提交不再建一轮、不调后端，
    #: 只回一帧 ``code=duplicate_message``。空串 = 不去重（老客户端行为不变）。
    #:
    #: 非法（超 64 字符 / 字符集不对 / 非字符串）一律**归一成空串**而不是报错：
    #: 这是防重复的增强项，不该让一个写坏的 key 把整条消息变成一个 422。
    idempotency_key: str = ""

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def _normalize_idempotency_key(cls, value: Any) -> str:
        """非法形态归一成空串（= 不去重），**永不抛**。"""
        if not isinstance(value, str):
            return ""
        text = value.strip()
        return text if _IDEMPOTENCY_KEY_RE.fullmatch(text) else ""


class MessageOut(Schema):
    """会话消息（历史回放）。``metadata`` 含 ``model`` / ``truncated``（中断的回答）等。"""

    message_id: int
    role: str
    content: str
    tool_name: str
    #: 这条消息来自哪个 agent。空串 = 旧数据 / 未标注（引入字段前的记录），
    #: 前端渲染时当 ``pi`` 处理。
    agent_kind: str = ""
    #: 律师反馈：``up`` / ``down``；空串 = 未评分。
    #:
    #: 撤销（``POST /agent/messages/{id}/rating`` 的 ``none``）是**删键**，
    #: 回放时同样读成空串——所以空串不区分「从没评过」与「评过又撤销」，
    #: 这两种状态前端要画的东西一样（两个按钮都不高亮）。
    #: 数据源是 ``metadata["rating"]``，见 ``agent/services/message_rating``。
    rating: str = ""
    created_at: str
    metadata: dict[str, Any] = {}


class SessionStatsOut(Schema):
    """会话累计用量与上下文水位（最新一轮 AgentRun 的快照）。

    水位 nullable：旧轮数据 / pi 未上报时是 None，前端隐藏水位显示，
    不把「不知道」伪装成「上下文是空的」。
    """

    output_tokens: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    context_used_tokens: int | None = None
    context_total_tokens: int | None = None
    context_percent: float | None = None


class CompactOut(Schema):
    """手动压缩回执。``compacted=False`` 表示无历史可压（幂等成功，不报错）。"""

    compacted: bool
    context_used_tokens: int | None = None
    context_total_tokens: int | None = None


class SubtaskOut(Schema):
    """一个子 agent 派发（主会话派出的只读调研任务）。

    ``label`` / ``result_excerpt`` 是**裁剪后**的展示字段：``prompt`` 最长 4000 字、
    ``result`` 是整段结论，原样塞进列表接口会让一次调研的响应变成几百 KB
    （而律师要看的只是「在查什么 / 跑成什么样」）。全文另有承载：子会话自己的
    消息表（``child_session``）。

    ``status`` 不限取值：失败的、超时的、取消的都要能看到——「子任务挂了」正是
    律师最需要知道的那种「已经没在跑」，藏起来会让人一直等。
    """

    subtask_id: str
    kind: str
    status: str
    #: ``prompt[:120]``
    label: str = ""
    #: ``result[:400]``（未完成时为空串）
    result_excerpt: str = ""
    tokens: int = 0
    duration_ms: int = 0
    created_at: str
    #: 未结束为空串（与 ``SessionOut.task_finished_at`` 同口径，不编造时间）
    finished_at: str = ""


class BackgroundItemOut(Schema):
    """一条「后台还在跑」的工作。

    ``kind`` 只有三种取值，三者所在进程不同（见 ``services/background.py`` 的模块
    docstring），所以字段集取并集、不按 kind 分三个 schema：前端只渲染一行
    ``label / status / 已跑时长``，分三种结构只会让渲染代码多三个分支。
    """

    #: turn（本进程断线续跑）| subtask（子 agent）| task（任务式会话）
    kind: str
    id: str
    label: str = ""
    status: str = ""
    #: 跑这一轮的后端 kind；子任务为空串（它跑在子会话上）
    agent: str = ""
    #: ISO 时刻（前端据此算「已跑多久」，不传 duration——轮询每次都在变）
    started_at: str = ""


class BackgroundOut(Schema):
    """某会话的「后台还有什么在跑」清单（``running`` = ``len(items)``）。"""

    session_id: str
    items: list[BackgroundItemOut] = []
    running: int = 0


class ToolCancelOut(Schema):
    """单点取消的回执（「停下这一行工具」，不影响本轮其它工具与正文）。

    ``ok=False`` 不是错误：工具可能早就跑完了、缓存也可能不可用——两种都只是一句话，
    前端就地显示 ``reason``（不弹全局错误）。``tool_call_id`` 原样回传，前端据此确认
    「这条回执对应哪一行」（并发点两行时不会串）。
    """

    ok: bool
    #: 给律师看的一句话（成功时是「已请求取消…」）
    reason: str = ""
    tool_call_id: str = ""
