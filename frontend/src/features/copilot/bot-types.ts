/**
 * Bot 类型：存下来的一套「agent + 模型 + 范围 + 审批档位」。
 *
 * Bot 不是会话模板、也不是提示词片段，它是**跑法**：用哪个后端（`agent_kind`）、
 * 哪个模型、装在什么业务范围里、动手前问到什么程度（`approval_tier`），外加预装
 * 技能与附加说明。它不含任何运行时状态——会话一开出来就与 Bot 无关了（会话自带
 * `agent_kind` 且中途不可换）。
 *
 * ## 为什么范围只有三个值（global / contract / case）
 *
 * 业务归属本身是一棵树：全局 → 委托（合同）1:N 案件。Bot 只挂在这棵树的**某一层**
 * 上——挂合同就自动覆盖它名下的所有案件，不必另存一份案件名单；挂案件就只管这
 * 一件。再切细的层级（团队、文件夹、单个会话）都是同一棵树的重复表达：多一个值
 * 就多一处「谁覆盖谁」的裁决，而这层裁决本来就该由树本身回答，前端再造一层只会
 * 和它对不上。
 *
 * 字段名与后端 `BotOut` / `BotIn` 逐字相同（snake_case，见 `bot-api.ts`）：本文件
 * 描述的是**服务端已注水完的形状**，不在前端另立一套 camelCase 视图模型。
 */

/**
 * 审批档位：动手前问到什么程度（从最严到最松）。
 *
 * 只有三档、且**不是**逐工具策略——逐工具的 allow/ask/deny 是后端
 * `AgentApprovalPolicy` 的事；Bot 这里是「这个人/这个项目上，AI 的默认松紧」。
 */
export const APPROVAL_TIERS = ['ask_all', 'ask_risky', 'observe_only'] as const
export type ApprovalTier = (typeof APPROVAL_TIERS)[number]

/** 档位中文名（选项文案与列表徽标共用） */
export const APPROVAL_TIER_LABEL: Record<ApprovalTier, string> = {
  ask_all: '每次都问',
  ask_risky: '只问有风险的',
  observe_only: '只观察不动手',
}

/**
 * 范围：全局 / 项目（= 一份委托合同）/ 案件。
 *
 * 界面文案写「项目」而不是「合同」：律师口语里「这个项目」就是一份委托，
 * `contract` 是它在类型与接口里的技术名（与 `CopilotScope.origin` 同口径）。
 */
export const SCOPE_ORIGINS = ['global', 'contract', 'case'] as const
export type BotScopeOrigin = (typeof SCOPE_ORIGINS)[number]

/** 范围中文名 */
export const SCOPE_ORIGIN_LABEL: Record<BotScopeOrigin, string> = {
  global: '全局',
  contract: '项目',
  case: '案件',
}

/** `GET agent/bots` 的清单项，也是 POST / PATCH 的回执 */
export interface BotOut {
  bot_id: string
  name: string
  /** 跑在哪个后端上（取值同 `AgentBackendOption.kind`，如 `pi` / `dsh`） */
  agent_kind: string
  model: string
  scope_origin: BotScopeOrigin
  /** 范围内的实体 id；`scope_origin='global'` 时为 null */
  scope_ref_id: number | null
  /** 范围的展示名（服务端批量注水）；取不到时为空串，界面按「未命名」渲染 */
  scope_title: string
  approval_tier: ApprovalTier
  /** 预装技能的 key（`AgentSkill.key`，如 `builtin:web-research`、`skill:<uuid>`） */
  skills: string[]
  /** 附加说明（自由文本，随 Bot 一起生效在系统提示里） */
  instructions: string
  /** 随代码发布的预置 Bot；置灰编辑/删除入口的判据，权限真相在服务端 */
  is_builtin: boolean
  created_at: string
}

/**
 * `POST agent/bots` 的请求体（`PATCH` 复用它，只发要改的字段）。
 *
 * 可选字段省略 = 由服务端取默认值；**不要**在前端补 `null` / 空数组冒充「未设置」：
 * 那会把「没表态」变成「明确设成空」，PATCH 时就真的把服务端已有的值清掉了。
 */
export interface BotIn {
  name: string
  agent_kind: string
  /** 省略 = 该后端的默认模型（服务端解析，前端不猜模型名） */
  model?: string
  scope_origin: BotScopeOrigin
  scope_ref_id?: number | null
  approval_tier: ApprovalTier
  skills?: string[]
  instructions?: string
}
