"""Bot 清单与维护的请求响应契约（``/agent/bots``）。

身份一律用 ``bot_id: str``（UUID 的字符串形态），与 ``session_schemas`` 的
``session_id: str`` 同口径：前端拿到的所有 id 都是字符串，不在契约里混一种 pydantic
的 ``UUID``——那会让 OpenAPI 里出现 ``format: uuid`` 与纯 ``string`` 两种形状，
前端代码生成出两套类型、比较时还要来回转。

枚举值（``scope_origin`` / ``approval_tier``）按**字符串**收发：合法取值由
``services/bot_service`` 校验并给中文报错，schema 只负责形状。这里的理由是
「以后加一档不该让旧前端整条请求 422」——请求里带了个新档位时，服务端能给出
一句人话，而 pydantic 的 enum 校验只会给 422 的字段错误表。
"""

from __future__ import annotations

from ninja import Schema


class BotIn(Schema):
    """新建请求体（``is_builtin`` / ``owner`` 不在契约里：由服务端定）。"""

    name: str
    #: ``producer``（生产车间）/ ``reviewer``（评审质控）/ ``synthesizer``（综合定稿）
    stage_role: str = "producer"
    #: 与 ``SessionIn.agent_kind`` 同词汇；空 = 部署默认后端
    agent_kind: str = "pi"
    #: 空 = 平台默认模型（模型最终由服务端在对话时解析）
    model: str = ""
    #: ``global`` / ``contract`` / ``case``
    scope_origin: str = "global"
    #: ``contract_id`` 或 ``case_id``；``global`` 时必须为空
    scope_ref_id: int | None = None
    #: ``ask_all`` / ``ask_risky`` / ``observe_only``
    approval_tier: str = "ask_risky"
    #: 知识域收窄（``cases`` / ``contracts`` / ``legal_research`` / ``web`` / ``documents``；空 = 不限）
    knowledge_scope: str = ""
    #: 绑定的知识库 UUID 字符串列表（支持私有文档库与威科/法宝/企查查/天眼查等 MCP 数据源）
    knowledge_base_ids: list[str] = []
    #: 评审型 Bot 的默认 Rubric 标识
    default_rubric_id: str = ""
    skills: list[str] = []
    instructions: str = ""


class BotDeleteOut(Schema):
    """删除回执。

    不回 204 空体：前端客户端（``bot-api.ts``）用 ``.json<{ ok: boolean }>()`` 读回执，
    204 没有 body 会在 JSON 解析处抛。``ok`` 与 ``forget_memory`` 的同名回执一致。
    """

    ok: bool = True


class BotPatchIn(Schema):
    """``PATCH`` 请求体：只传要改的字段（服务层按「出现了的键」处理）。"""

    name: str | None = None
    stage_role: str | None = None
    agent_kind: str | None = None
    model: str | None = None
    scope_origin: str | None = None
    scope_ref_id: int | None = None
    approval_tier: str | None = None
    knowledge_scope: str | None = None
    knowledge_base_ids: list[str] | None = None
    default_rubric_id: str | None = None
    skills: list[str] | None = None
    instructions: str | None = None


class BotOut(Schema):
    """一条 Bot 的完整形状（清单项与单条回执共用）。"""

    bot_id: str
    name: str
    stage_role: str = "producer"
    agent_kind: str
    model: str
    scope_origin: str
    #: ``scope_origin=global`` 时为 ``None``
    scope_ref_id: int | None = None
    #: 范围的展示名（案件名 / 委托人客户名），由服务层批量注水；``global`` 为空串。
    #: 取不到（实体已删）时是「案件 #123」这类占位，前端不需要自己拼。
    scope_title: str = ""
    approval_tier: str
    knowledge_scope: str = ""
    knowledge_base_ids: list[str] = []
    default_rubric_id: str = ""
    skills: list[str] = []
    instructions: str = ""
    #: 全所默认、不可删（前端据此不显示删除按钮）
    is_builtin: bool
    #: 空 = 所内共享
    owner_id: int | None = None
    created_at: str
    updated_at: str


class ScopeOptionOut(Schema):
    """案件/项目选择器候选项（供 Bot 向导下拉选择，替代手工输 ID）。"""

    id: int
    title: str
    subtitle: str = ""
