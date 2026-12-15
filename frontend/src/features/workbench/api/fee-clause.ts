import { contractsApi } from './client'

/**
 * AI 起草收费条款（`POST /api/v1/contracts/contracts/fee-clause/draft`）。
 *
 * ═══ 为什么需要 ═══
 * 风险代理那一段是合同里最容易被客户和法官同时挑刺的：比例怎么写、跨程序是否另收、
 * 撤诉和解怎么算、前期费能不能抵扣。律所真正在用的模板只有一份（占位符「合同收费条款」），
 * 缺的只是把案子的实际情况填进去。后端在**那份骨架的原措辞上**补/改写（AI 不另写一套），
 * 所以前端只干两件事：把事实传对、把结果落进 textarea 让律师自己改。
 *
 * ═══ 三种来源要分开对待 ═══
 * - `ai`       模型改写过，律师一定要读一遍（`warnings` 里是模型自己标出的改动）；
 * - `template` AI 不可用（超时 / 网关挂）时回落到模板骨架，**文本永远不空**——所以这里
 *              看到 template 不是错误，只是「AI 没帮上忙」；
 * - `blocked`  命中风险代理禁区（婚姻继承、劳动报酬、工伤、国家赔偿…），后端直接拒绝，
 *              此时 `text` 为空、`compliance.reasons` 给出命中原因。界面应引导改固定或
 *              半风险收费，**不要**提示「生成失败，请重试」——重试多少次都是被拒。
 *
 * ═══ 两处容易踩的坑 ═══
 * 1. 路径里 `contracts` 是**两段**：后端 CRUD router 自己挂在 `/contracts/`，与
 *    `contracts/{id}` 那批同前缀（见 `api/client.ts` 里对段数的说明）。
 * 2. 超时：AI 侧后端有 15s 硬超时 + 网关解析，ky 默认 10s 会先掐断请求——那样连
 *    「回落模板」的结果都拿不到，白等一次。故放宽到下面的常量。
 *
 * 失败（网络/5xx）直接抛给调用方，不在这里造空文本：调用方要提示「AI 起草失败，可手填」，
 * 静默返回一段空串会让律师以为条款本来就是空的。
 */
export const FEE_CLAUSE_DRAFT_TIMEOUT_MS = 60_000

/** 起草结果从哪来：模型改写 / 模板回落 / 禁区拦截（见文件头） */
export type FeeClauseSource = 'ai' | 'template' | 'blocked'

/** 本地规则（先于 AI 跑）的结论：命中禁区时 blocked=true 且 AI 不会被调用 */
export interface FeeClauseCompliance {
  blocked: boolean
  /** 命中的禁区（一条一条列，界面直接展示，不用自己拼） */
  reasons: string[]
  /** 后端给的替代建议（一般是「改固定/半风险收费」） */
  suggest: string
}

/** 起草要用的案子事实（后端字段名 snake_case，直接透传，不做前端改名） */
export interface FeeClauseDraftFacts {
  case_type?: string
  /** 风险比例（百分数，如 30 表示 30%） */
  risk_rate?: number | null
  fixed_amount?: number | null
  /** 合同上已写的自定义收费条款：有值时 AI 在它基础上改，而不是从模板重写 */
  custom_terms?: string | null
  our_party?: string
  other_party?: string
  cause?: string
  target_amount?: number | null
  /** 额外要求（跨程序是否另收 / 撤诉和解怎么算 / 前期费抵扣 / 差旅诉讼费另算） */
  extra_requirements?: string[]
}

/**
 * 请求体：后端 `FeeClauseDraftIn` 是一组**扁平字段**（与 `FeeClauseDraftFacts` 一一对应），
 * 没有 `{ draft: ... }` 这一层——套层会被 Ninja 的 extra=ignore 整块静默丢掉。
 */
export type FeeClauseDraftRequest = FeeClauseDraftFacts

export interface FeeClauseDraftResult {
  /** 条款正文：`blocked` 时为空串，其余情况**永远非空**（后端保证） */
  text: string
  source: FeeClauseSource
  warnings: string[]
  compliance: FeeClauseCompliance
}

/**
 * 后端返回的是**扁平**形状（`blocked` / `reasons` / `suggest` 与 `text` 同级），
 * 界面要的是把这三项收进 `compliance` 一组。映射放在这一层做：后端少一层嵌套，
 * 而 UI 里「合规结论」是一个整体，不应该散成三个平行字段。
 */
interface FeeClauseDraftRaw {
  text?: string
  source?: string
  added?: string[]
  warnings?: string[]
  blocked?: boolean
  reasons?: string[]
  suggest?: string
  compliance?: FeeClauseCompliance
}

/** 起草收费条款（成功一定带回可渲染结果；网络/后端失败抛错，由调用方提示可手填） */
export async function draftFeeClause(input: FeeClauseDraftRequest): Promise<FeeClauseDraftResult> {
  const raw = await contractsApi
    .post('contracts/fee-clause/draft', { json: input, timeout: FEE_CLAUSE_DRAFT_TIMEOUT_MS })
    .json<FeeClauseDraftRaw>()

  const compliance: FeeClauseCompliance = raw.compliance ?? {
    blocked: raw.blocked ?? raw.source === 'blocked',
    reasons: raw.reasons ?? [],
    suggest: raw.suggest ?? '',
  }

  return {
    text: raw.text ?? '',
    source: (raw.source as FeeClauseSource) ?? 'template',
    warnings: raw.warnings ?? [],
    compliance,
  }
}
