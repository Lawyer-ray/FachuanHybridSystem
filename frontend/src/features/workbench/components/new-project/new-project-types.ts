import type { SubProjectPayload } from './SubProjectList'
import type { PartyRole } from './PartyChips'

/**
 * 新建项目对话框对外契约（`NewProjectPayload` / `NewProjectParty` / `NewProjectPrefill`）。
 *
 * 从 `NewProjectDialog.tsx` 搬出来：对话框本体压在 450 行硬红线上，新增多当事人识别
 * 接线时不能把契约再留在里面。调用方仍可从 `NewProjectDialog` 导入（那里有 re-export）。
 */

export interface NewProjectParty {
  name: string
  clientId: number | null
  role: PartyRole
  /** 文书识别透传的主体信息（可空；提交时随 parties 下发，后端新建建档 / 命中只补空） */
  entityType?: 'natural' | 'legal' | 'non_legal_org'
  idNumber?: string
  address?: string
  legalRepresentative?: string
}

/** 创建项目的入参；落库由注入的 `onSubmit` 负责（本组件不发请求） */
export interface NewProjectPayload {
  name: string
  caseType: string
  /** 从项目名里认出的案由（认不出就是空串）；落到案件的 `cause_of_action` 上 */
  causeOfAction: string
  feeMode: 'FIXED' | 'SEMI_RISK' | 'FULL_RISK' | 'CUSTOM'
  fixedAmount: number | null
  riskRate: number | null
  customTerms: string
  /**
   * 代理阶段（代码值）。没给 = 落该案型的默认集（容器里 `?? DEFAULT_STAGES_BY_CASE_TYPE`）。
   * 空数组是「明确一个阶段都不要」，与「没选」不是一个意思，所以不用空数组表达后者。
   */
  representationStages?: string[]
  parties: NewProjectParty[]
  startDate?: string | null
  endDate?: string | null
  specifiedDate?: string | null
  /** 这一次是从 OA 案号立项的：建完项目要把律所案号/详情链接/律所ID 回写到合同上 */
  oa?: { caseNo: string; guid: string } | null
  lawyerId?: number | null
  /** 子项目（= 后端案件）：只对诉讼类有值 */
  subProjects?: SubProjectPayload['subProjects']
  /** 多个子项目归为同一系列案（写同一个 group_key） */
  seriesCase?: boolean
}

export interface NewProjectPrefill {
  name: string
  feeMode: 'FIXED' | 'SEMI_RISK' | 'FULL_RISK' | 'CUSTOM'
  fixedAmount?: string
  riskRate?: string
}
