"""UI 动作单源清单 —— 「AI 操作页面」这件事的唯一真相。

## 为什么必须是纯数据

同一份清单要喂给四个消费者：MCP 真名工具注册（后端）、前端类型与参数守卫
（``frontend/src/features/copilot/ui-tools/generated.ts``，由 :mod:`.__main__` 反射生成）、
工具分层表（``mcp_server/tool_tiers.py``）与审计白名单。任何一处手抄都会漂移，
而这类漂移的表现是**静默不动**：后端多了动作、前端没有对应执行器，模型调完页面
毫无反应，日志里连错误都没有。

所以这里只放元数据：**不 import Django、不 import mcp、不碰任何业务模块**，
``python -m apps.agent.services.ui_action --ts`` 才能在无 settings 的环境里跑。

## 为什么没有「怎么执行」

参数 → URL、怎么开面板、跨 feature 发哪条 window 事件，全是前端的知识（只有前端
知道路由表与组件边界）。清单里写执行细节的唯一结果是两端各演化一套口径。

## 本次范围（P0+P1 + 第一条 ``confirm`` 动作 + 第一条 ``guarded`` 动作）

P0/P1 登记了 3 条 ``safe`` 动作，之后补了**第一条** ``confirm`` 动作
``ui_material_prep_judge``（判定材料包归属），再补了**第一条** ``guarded`` 动作
``ui_material_prep_delete_pack``（永久删除材料包）。

为什么不继续留在 ``safe``：它真的写一次库（改材料包的归属状态），按三档定义
（见 :data:`UiActionRisk`）就该走审批。

为什么是 ``confirm`` 而不是 ``guarded``——看爆炸半径：

- 只动**一个**材料包的状态位，不删材料、不对外发任何东西；
- 可纠正：判错了重判一次就回去了（``undo="none"`` 说的是「不自动回滚」，不是
  「不可修复」）；
- 因此只需要后端审批，不需要 ``guarded`` 那层前端本地二次确认。

而 ``ui_material_prep_delete_pack`` 是**不可逆**的（删记录 + 附件物理文件，没有回收站），
所以它落在第三档 ``guarded``：后端审批（既有闸门）+ 前端本地二次确认（防误点，
**不是**批准凭据；CopilotKit 的坑正是把客户端那次确认当成授权）+ 服务端核实
（``material_prep_absent``：声称删掉之后自己回库查一眼）。三件事缺一不可，也互不替代。

当事人域的三条（``ui_party_open_create`` / ``ui_party_open_preview`` /
``ui_party_open_share_link``）是第一批**只开界面**的页面动作：它们把律师送到已存在的入口
（建档弹窗 / 速览抽屉 / 补料上传链接弹窗），不建档、不生成链接、不发消息，因此仍留在
``safe``；也正因为「只是开个门」，它们最容易让模型把「弹窗开了」汇报成「已经做好了」，
``describe`` 里逐条写了这句反例。

## 风险与策略（部署级 floor / deny）

**``risk`` 是唯一真相，``ToolAnnotations`` 只是 UX 文案**：MCP spec 明说客户端的
annotations 是 untrusted，任何一端的注解都不能当安全边界——本仓的审批闸门读它只是做判级，
真正的拦截在服务端。页面自述同理**不许提权**：快照里的 ``available_actions``、前端
``generated.ts`` 可以少报动作（页面没挂载），但改不了清单档位，也绕不过部署级策略。

部署层只能**加严**、不能降级，由 :mod:`.policy` 的两个环境变量控制（改完重启即可，
不用改代码发版）：

- ``FACHUAN_UI_ACTION_RISK_FLOOR``（``safe`` | ``confirm`` | ``guarded``，默认 ``safe``）：
  生效档 = ``max(清单档, floor)``。:data:`CONFIRM_ACTION_NAMES` 按**生效档**派生，floor 抬到
  ``confirm`` 时 ``ui_navigate`` 这类 ``safe`` 动作也会弹审批卡，分层清单跟着变。
- ``FACHUAN_UI_ACTION_DENY``（逗号分隔动作名，默认空）：命中的动作**不注册**成 MCP 工具、
  也不进批量可用清单——事故现场最硬的一刀。

``--ts`` 生成物仍按**清单档位**生成：deny / floor 是部署参数，不该让前端代码随环境变形；
前端拿到的 ``risk`` 描述的是「这个动作本身」，不是「这个部署今天有多严」。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from . import policy
from .risk import UiActionRisk

#: 三档风险（不是两档）：``safe`` 无外部副作用；``confirm`` 单次写库/上传/触发 LLM，
#: 走后端审批；``guarded`` 对外系统/不可逆/涉及凭证，审批 + 前端本地二次确认。
#: 类型定义下沉在 ``risk.py``（叶子模块），打断 policy ↔ manifest 的 import 环。
#: 工具面分层：``direct`` 直接声明给模型，``deferred`` 由 ``tool_search`` 加载后仍以真名调用。
UiActionTier = Literal["direct", "deferred"]
#: 撤销能力：``nav`` 浏览器前进/后退，``toggle`` 复位到动作前的值，``none`` 不可撤。
UiActionUndo = Literal["nav", "toggle", "none"]
#: 副作用标签（审计、预算与「破坏性工具必须可见」的政策判定共用一套词）。
UiActionSideEffect = Literal["write_db", "upload", "llm", "external", "credential", "delete"]


@dataclass(frozen=True)
class UiAction:
    """一条 UI 动作的元数据（字段见 08 §2.3）。"""

    #: MCP 工具短名（``ui_`` 前缀）；前端 ``UiToolName`` 与审批卡上的真名都用它
    name: str
    #: 审批卡 / banner 上的中文名
    title: str
    #: 给模型：何时该用、何时**不**该用（含反例，≤200 字）
    describe: str
    #: 参数 JSON Schema；``additionalProperties`` 恒为 False（模型生成多余参数要被拒）
    args_schema: dict[str, Any]
    #: 风险档 → 决定审批与前端二次确认（见 :data:`UiActionRisk`）
    risk: UiActionRisk
    #: 分层政策：``confirm`` / ``guarded`` **一律 direct**——律师要能一眼看见
    #: 「这个 AI 有破坏力」，把它们藏起来只降低可见性、不降低风险
    tier: UiActionTier
    #: 前端执行器 id（``ui-tools/registry.ts`` 的键）
    handler: str
    #: 期望路由前缀；前端据此判断动作是否落在当前页面（``None`` = 任意页面）
    route: str | None = None
    #: 执行前是否要带页面快照（T3 读回，本次全部 False）
    needs_snapshot: bool = False
    #: 撤销能力（只覆盖 UI 状态，业务写库不在此列）
    undo: UiActionUndo = "none"
    #: 副作用标签（空 = 无外部副作用，这是 ``safe`` 的定义）
    side_effects: tuple[UiActionSideEffect, ...] = ()
    #: 长任务：只发起，进度走既有轮询（本次全部 False）
    long_running: bool = False
    #: 同参数重复执行是否安全（决定前端能否重试：非幂等的写动作绝不自动重试）
    idempotent: bool = False
    #: 服务端效果核实器的名字（``services/ui_action/verify.py`` 的注册键）；``None`` =
    #: 这个动作的「成功」无法由服务端验证，下发后的返回值不附 ``verified``。
    #: 这里只存**名字**不存函数：清单必须保持纯数据（无 Django），而核实器必然要摸模型。
    #: 也**不**进 ``generated.ts``：核实是服务端与库之间的事，前端拿到它只能照着再写一份
    #: 假核实。
    verify: str | None = None


#: ``ui_phase_design_apply`` 的一个阶段节点（可套子阶段）。
#:
#: 为什么是**结构化树**而不是一段大纲文本：草稿要能被程序写回去（左边那棵树是
#: `PhaseNode[]`），让模型回一段自由文本再让前端去解析，等于把「格式不对」变成
#: 律师看不见的静默失败。字段名与前端 `PhaseNode` 的语义一一对应（不照搬字段名，
#: `folders`/`startDate` 这种内部命名不强迫模型学）。
_PHASE_DESIGN_STAGE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "阶段名，如「尽职调查」"},
        "acceptance": {"type": "string", "description": "验收标准：到什么程度算这一步做完；不知道就留空串"},
        "deliverables": {
            "type": "array",
            "items": {"type": "string"},
            "description": "本阶段要交的文书名（带书名号），如「《尽职调查报告》」",
        },
        "children": {
            "type": "array",
            "items": {"type": "object"},
            "description": "子阶段，结构同本对象（最多两级，整体不超过 3 层）",
        },
    },
    "required": ["name"],
    "additionalProperties": False,
}

#: ``ui_phase_design_apply`` 的参数：**整棵**阶段树（覆盖草稿，不是增量补丁）。
_PHASE_DESIGN_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "stages": {
            "type": "array",
            "items": _PHASE_DESIGN_STAGE,
            "description": "完整阶段树（顶层几个阶段就给几个）；不是「只给改动的那几条」",
        },
    },
    "required": ["stages"],
    "additionalProperties": False,
}

#: ``ui_navigate`` 的参数。路径白名单**不在后端**：本仓库的路由表只存在于前端
#: （``@/app/paths`` 的实例构造函数），后端再抄一份必然在改名时静默拒绝合法路径。
#: 所以后端只校验「是字符串且必填」，具体的站内路径校验由前端 ``ui-tools/routes.ts``
#: 做（双端校验的第二道，防旧前端执行新后端下发的路径）。
_NAVIGATE_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "站内路径，形如 /material-prep?stage=todo；不带域名与协议。",
        },
    },
    "required": ["path"],
    "additionalProperties": False,
}

#: ``ui_copilot_open`` 的**可选**业务上下文，对齐动作盘点里 ``ui.copilot.open`` 的
#: 契约（``docs/analysis/ai-ui-action-2026-11-27/raw/07-ui-action-inventory.md:57``：
#: ``{"origin":"case"|"contract","refId":number,"title":string}``）。
#:
#: 三个都**可省**（``required`` 留空）：不带参数 = 普通打开（律师只是想开面板问句话），
#: 三项齐全 = 进入「业务内会话」，面板头部挂上对应案件/合同。前端的
#: ``CopilotLaunchContext``（``launch.ts:23-30``）要求三者齐全才认，缺一个自行降级为
#: 普通打开——把纯打开写成非法调用，等于让最常见的用法报错。
#:
#: 每个属性都必须带 ``description``：MCP 的 inputSchema 由参数注解反射生成，
#: 描述缺失时模型选参数值只能靠猜（``test_ui_tool_tiers`` 的 schema 门禁会红）。
_COPILOT_OPEN_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "origin": {
            "type": "string",
            "enum": ["case", "contract"],
            "description": "业务入口：case=案件内，contract=合同/委托内。",
        },
        "refId": {
            "type": "integer",
            "description": "对应业务 id（案件 id 或合同 id）。",
        },
        "title": {
            "type": "string",
            "description": "展示名（面板头部 chip 用，如客户/委托名）。",
        },
    },
    "required": [],
    "additionalProperties": False,
}

#: ``ui_material_prep_delete_pack`` 的参数。
#:
#: 只有 ``packId`` 一个字段：删除不需要别的输入，而「哪一个包」必须由**模型从页面快照/
#: 律师的话里取到**（编一个 id 的代价是删错材料，比判错状态严重得多）。描述里点名
#: 「材料包 id」是为了让模型知道该从快照的 ``selected`` / 列表里取值，而不是自己造。
_DELETE_PACK_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "packId": {
            "type": "integer",
            "description": "材料包 id（收件箱里的一条消息也算一个材料包，用它的 id）。",
        },
    },
    "required": ["packId"],
    "additionalProperties": False,
}

#: ``ui_material_prep_judge`` 的参数。``target`` 的两个值就是前端 ``PrepStage``
#: （``features/material-prep/stages.ts``）里的两个**终态**，与 ``_SET_STAGE_ARGS``
#: 同一套词：收件箱/待处理是「还没判」，判定只能落到 ``done`` 或 ``filed``。
_JUDGE_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "packId": {
            "type": "integer",
            "description": "材料包 id（收件箱里的一条消息也算一个材料包，用它的 id）。",
        },
        "target": {
            "type": "string",
            "enum": ["done", "filed"],
            "description": "done=已归案（挂进案件），filed=不接归档（判定为不接收、留档不挂案件）。",
        },
    },
    "required": ["packId", "target"],
    "additionalProperties": False,
}

#: ``ui_party_open_preview`` / ``ui_party_open_share_link`` 的参数：只要一个当事人 id。
#:
#: ``minimum: 1`` 是**写给人看的契约**，不是执行期守卫：后端 ``schema.py`` 与前端
#: ``registry.validateArgs`` 都只认 ``type`` / ``enum`` / ``required`` /
#: ``additionalProperties``（``mcp_server/tools/ui/register.py`` 反射 MCP inputSchema 时
#: 也只取 type / enum / description），所以这个下界任何一端都不会拦。真正的「正整数」
#: 守卫在页面执行器里（``features/party/ui-actions.ts`` 的 ``parsePartyId``，与
#: ``material-prep/ui-actions.ts`` 的 ``typeof`` 收窄同一口径）。留在这里是因为「id 从 1
#: 开始」属于契约本身——删掉它，下一个读清单的人会以为 ``0`` / 负数合法。
_PARTY_ID_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {
            "type": "integer",
            "minimum": 1,
            "description": "当事人 id（从当事人检索结果或页面状态里取，不要自己编）。",
        },
    },
    "required": ["id"],
    "additionalProperties": False,
}

#: ``ui_party_open_create`` 的参数：**没有参数**。
#:
#: 建档弹窗开的是空表单，没有「预填某个当事人」这回事——带一个 id 进来会被页面读成
#: 「打开这个人」。``additionalProperties=False`` 让多余字段在双端都被拒，所以空参数
#: 也必须显式声明成 ``{}`` 而不是省掉 ``args_schema``。
_PARTY_OPEN_CREATE_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "required": [],
    "additionalProperties": False,
}

#: ``ui_material_prep_set_stage`` 的参数。枚举值来自前端的 ``PrepStage``
#: （``features/material-prep/stages.ts``：收件箱 + 材料包三态），后端不另立一套词。
_SET_STAGE_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "stage": {
            "type": "string",
            "enum": ["inbox", "todo", "done", "filed"],
            "description": "inbox=收件箱，todo=待处理，done=已归案，filed=不接归档。",
        },
    },
    "required": ["stage"],
    "additionalProperties": False,
}


#: 唯一清单。**只放元数据**，声明序 = 文档序（生成物也按这个序，重生成才有稳定的 diff）。
UI_ACTIONS: tuple[UiAction, ...] = (
    UiAction(
        name="ui_navigate",
        title="跳转页面",
        describe=(
            "在应用内跳转到某个页面（只改 URL，不提交任何业务操作）。"
            "path 必须是站内路径，如 /material-prep?stage=todo。"
            "它不是浏览器：不能填表、不能调接口，也看不到跳转后页面的内容。"
        ),
        args_schema=_NAVIGATE_ARGS,
        risk="safe",
        tier="direct",
        handler="navigate",
        route=None,
        undo="nav",
        idempotent=True,
    ),
    UiAction(
        name="ui_copilot_open",
        title="打开 AI 助手面板",
        describe=(
            "把 AI 助手面板打开并置前（律师能在里面看到对话）。"
            "不带参数就是普通打开；origin/refId/title 三项齐全才算「业务内会话」，"
            "面板头部会挂上对应的案件/合同。"
            "它不发送消息、不切换会话，也不打开别的弹窗——用户要提问请直接回答，不要调它代替回答。"
        ),
        args_schema=_COPILOT_OPEN_ARGS,
        risk="safe",
        tier="direct",
        handler="openCopilot",
        route=None,
        undo="toggle",
        idempotent=True,
    ),
    UiAction(
        name="ui_material_prep_set_stage",
        title="切换材料预处理阶段",
        describe=(
            "把材料预处理页切到某个阶段（收件箱 / 待处理 / 已归案 / 不接归档）。"
            "只切视图筛选，不改材料包本身的状态；"
            "要真的把材料包归案或上传，请用对应的业务工具，不要用这个动作代替。"
        ),
        args_schema=_SET_STAGE_ARGS,
        risk="safe",
        tier="direct",
        handler="setMaterialPrepStage",
        route="/material-prep",
        undo="toggle",
        idempotent=True,
    ),
    UiAction(
        name="ui_material_prep_judge",
        title="判定材料包归属",
        describe=(
            "把材料包判为「已归案」或「不接归档」。只在材料预处理页用；"
            "要真的把材料挂到案件上，用归案动作，不要用这个代替。"
        ),
        args_schema=_JUDGE_ARGS,
        risk="confirm",
        tier="direct",
        handler="material_prep_judge",
        route="/material-prep",
        undo="none",
        side_effects=("write_db",),
        idempotent=False,
        long_running=False,
        # 写的是 ``InboxMessage.draft_state["status"]``，服务端看得见 → 必须核实：
        # 这是清单里第一条「页面说有、库里不一定有」的写动作，也是这套机制的样板。
        verify="material_prep_status",
    ),
    UiAction(
        name="ui_material_prep_delete_pack",
        title="删除材料包（不可恢复）",
        describe=(
            "永久删除一个材料包（连同它的附件文件）。不可撤销：「不接归档」不是删除，"
            "只改状态。只有律师明确说「删掉这个包」时才用，且必须先确认他指的是哪一个。"
        ),
        args_schema=_DELETE_PACK_ARGS,
        # ``guarded``：不可逆（记录与附件文件一起没），所以除了后端审批还要前端本地
        # 二次确认。那一层**只是防误点**，不算批准凭据——批准由服务端审批闸门给出。
        risk="guarded",
        tier="direct",
        handler="material_prep_delete_pack",
        route="/material-prep",
        undo="none",
        side_effects=("delete",),
        idempotent=False,
        # 页面报「删了」不算数：服务端回库查一眼包还在不在（``material_prep_absent``）。
        verify="material_prep_absent",
    ),
    UiAction(
        name="ui_phase_design_apply",
        title="改阶段设计草稿",
        describe=(
            "把一整棵阶段树写进项目页「设计阶段」弹窗的草稿（阶段 / 验收标准 / 交付物）。"
            "只在律师要你调整阶段设计时用；它**不保存、不建目录**（保存与建文件夹仍由律师点）。"
            "参数是整棵树，会覆盖草稿；不是增量补丁。律师没打开弹窗时会自动帮他打开。"
        ),
        args_schema=_PHASE_DESIGN_ARGS,
        # 只改未保存的草稿：不写库、不碰磁盘（``safe`` 的定义就是无外部副作用）。
        risk="safe",
        tier="direct",
        handler="phase_design_apply",
        route="/projects",
        undo="none",
        idempotent=True,
    ),
    # ── 当事人域：只「打开一个已经存在的入口」 ───────────────────────────────────
    # 三条都**不写库**（建档弹窗里的字段、链接的生成、消息的发送仍由律师点），所以按三档
    # 定义（见 :data:`UiActionRisk`）它们就是 ``safe``，也 ``idempotent``（再开一次只是把
    # 同一个弹窗再打开一次）。
    #
    # ``undo="toggle"``：这些动作改的是**弹窗的开合**，复位方式就是把它关掉——与
    # ``ui_copilot_open`` 同一档语义（打开一个界面，律师能收回去）。写 ``nav`` 是假话
    # （什么都没跳），写 ``none`` 也是假话（按 Esc 就回去了）：``undo`` 描述的是「能不能
    # 退回动作前的界面状态」，不是「有没有写库」（后者看 ``side_effects``）。
    #
    # ``route="/clients"``（三条都写它，包括只在 360 页有效的分享链接）：
    # ``registry.isUnderRoute`` 与 ``page-state.availableActionsForPath`` 都是**按段的
    # 字面量前缀**匹配（``path === route || path.startsWith(route + "/")``），
    # ``/clients/:id`` 这种占位段永远匹配不到 ``/clients/42``（于是动作永远不会出现在
    # 那一页的 ``available_actions`` 里，每次调用还会被当成「不在目标页」去排队）；
    # 更糟的是 ``runUiTool`` 把 ``spec.route`` 原样当队列键与跳转目标，占位段会被当成
    # 真路径 navigate 出去。所以写段前缀 ``/clients``：它同时覆盖当事人库与当事人 360
    # （``/clients/42`` 是它的子路径），也与 ``ROUTES.clients`` 逐字相等
    # （``ui-tools/manifest-route.node.test.ts`` 的门禁口径）。
    UiAction(
        name="ui_party_open_create",
        title="打开新建当事人",
        describe=(
            "在当事人库打开「新建当事人」建档弹窗（空表单，等律师自己填）。"
            "只在律师明确说「新建 / 录入一个当事人」时用；不要用它代替建档接口，"
            "弹窗开了不等于建好了——也不要对律师说「已建好」。"
        ),
        args_schema=_PARTY_OPEN_CREATE_ARGS,
        risk="safe",
        tier="direct",
        handler="party_open_create",
        route="/clients",
        undo="toggle",
        idempotent=True,
    ),
    UiAction(
        name="ui_party_open_preview",
        title="打开当事人速览",
        describe=(
            "按 id 打开某个当事人的右侧速览抽屉（档案卡 + 关联案件/文书，只读）。"
            "律师在看当事人库或某个人的 360 页、想先扫一眼档案时用；id 从检索结果或"
            "页面状态里取，不要猜。它只开抽屉，不改任何数据。"
        ),
        args_schema=_PARTY_ID_ARGS,
        risk="safe",
        tier="direct",
        handler="party_open_preview",
        route="/clients",
        undo="toggle",
        idempotent=True,
    ),
    UiAction(
        name="ui_party_open_share_link",
        title="打开补料上传链接",
        describe=(
            "在当事人 360 页打开「补料上传链接」弹窗；链接本身**不会**由你生成，"
            "要律师自己点生成。只在律师要给某个当事人补料、且已经在那个人的 360 页"
            "（/clients/<id>）时用；先认准人，id 从检索结果或页面状态取，不要猜。"
        ),
        args_schema=_PARTY_ID_ARGS,
        risk="safe",
        tier="direct",
        handler="party_open_share_link",
        route="/clients",
        undo="toggle",
        idempotent=True,
    ),
)


#: 需要人工审批的动作名——按**生效**风险档派生（清单 ``risk`` 被部署级 floor 抬高后的档）：
#: 默认是 ``ui_material_prep_judge``（写材料包归属）与 ``ui_material_prep_delete_pack``
#: （删材料包）；``FACHUAN_UI_ACTION_RISK_FLOOR=confirm`` 时三条 ``safe`` 动作也进来。
#: ``mcp_server/tool_tiers.py`` 把它们并进 ``DIRECT_TOOLS``——分层政策是「破坏性工具
#: 必须留在 direct」，而 ``DIRECT_PATTERNS`` 里的 ``delete_*`` 匹配不到 ``ui_*`` 这类名字，
#: 必须显式并入。这里派生而不是手抄：动作被降级/改名、或部署把 floor 抬高时，分层跟着变。
#: ``FACHUAN_UI_ACTION_DENY`` 不影响这个集合——被禁的动作根本不注册（见
#: ``mcp_server/tools/ui/register.py``），「进不进审批」对它已经没有意义。
CONFIRM_ACTION_NAMES: frozenset[str] = frozenset(
    action.name for action in UI_ACTIONS if policy.effective_risk(action) != "safe"
)


#: 声明为 ``tier="direct"`` 的动作名。
#:
#: 为什么需要它：分层开关默认开（``mcp_server/tool_tiers.py:60``），服务端默认 exposure 是
#: ``deferred``（见 ``apps/agent/pi/shared_mcp.py`` 写 mcp.json 那一段）——**没列进
#: DIRECT_TOOLS 的工具不会声明给模型**，模型要先 ``tool_search`` 才知道有 ``ui_navigate``。
#: 而 ``ui_navigate`` / ``ui_copilot_open`` / ``set_stage`` 是“律师开口就要动页面”的高频动作，
#: ``ui_material_prep_judge`` / ``ui_material_prep_delete_pack`` 则是不可逆或写库的
#: ``confirm`` / ``guarded`` 动作——同样必须常驻可见
#: （08 §2.2 + 分层政策的「破坏性工具必须可见」）。
#:
#: 一律从清单派生，而不是让 ``tool_tiers`` 手抄一遍名字：`tier` 写两处就是「装样子的
#: 单源」——2026-11-27 评审 P1-3 就是这么抓到清单说 direct、实际是 deferred 的。
DIRECT_ACTION_NAMES: frozenset[str] = frozenset(a.name for a in UI_ACTIONS if a.tier == "direct")
