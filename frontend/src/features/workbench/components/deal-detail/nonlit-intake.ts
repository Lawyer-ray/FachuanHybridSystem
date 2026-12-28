/**
 * 非诉项目 · 「待确认来件卡」「待确认推进建议」的纯模型 + 本地存储。
 *
 * 背景：后端目前没有 `/api/contracts/<id>/intakes` 与 `/proposals` 端点，这一层
 * 先落前端可测试的界面状态机（人点确认才入账），数据默认空列表、回退 localStorage；
 * 端点上线后只需把 load/save 换成请求，下面这些纯函数与组件都不用动。
 *
 * 存储键带 schema 版本号（`fc.nonlit.intake.v1` / `fc.nonlit.proposals.v1`）：
 * 版本不匹配或 JSON 损坏一律回落空数组，绝不把坏数据抛进渲染层。
 */

export type IntakeStatus = 'pending' | 'confirmed' | 'dismissed'
export type ProposalStatus = 'pending' | 'applied' | 'dismissed'

/** 有待人工确认的来件（邮件 / 客户上传 / 外部系统），确认后才入台账 */
export interface PendingIntake {
  id: string
  title: string
  /** 来源说明（如「客户邮件」「上传链接」） */
  source: string
  /** 收件日期 yyyy-mm-dd */
  receivedAt: string
  /** 来件摘要（一两句） */
  summary: string
  status: IntakeStatus
  /** 确认后落到台账的哪一项（如台账条目 id / 名称） */
  confirmedTarget?: string
}

/** 推进建议的一个步骤 */
export interface ProposalStep {
  label: string
  detail: string
}

/** AI 生成的推进建议：必须由律师点「应用」才生效，已失效的给出原因并禁用 */
export interface ProgressProposal {
  id: string
  title: string
  steps: ProposalStep[]
  /** 非空 = 该建议当前不可用（前提已变），界面显示「已失效：…」并禁用应用 */
  inactiveReason?: string
  status: ProposalStatus
}

export const INTAKE_STORAGE_KEY = 'fc.nonlit.intake.v1'
export const PROPOSAL_STORAGE_KEY = 'fc.nonlit.proposals.v1'
export const NONLIT_INTAKE_SCHEMA_VERSION = 1

/** 排序：待确认在前，同区内按 receivedAt 降序（同日期按 id 稳定），已处理/已忽略在后 */
export function orderIntakes(list: PendingIntake[]): PendingIntake[] {
  const rank = (s: IntakeStatus) => (s === 'pending' ? 0 : 1)
  return [...list].sort((a, b) => {
    const byRank = rank(a.status) - rank(b.status)
    if (byRank !== 0) return byRank
    if (a.receivedAt !== b.receivedAt) return a.receivedAt < b.receivedAt ? 1 : -1
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
  })
}

/** 确认入台账：幂等——已 confirmed 的再点不变（防双击），非 pending 一律不改 */
export function confirmIntake(list: PendingIntake[], id: string, target?: string): PendingIntake[] {
  return list.map((it) => {
    if (it.id !== id || it.status !== 'pending') return it
    return { ...it, status: 'confirmed', confirmedTarget: target }
  })
}

/** 忽略来件：幂等，非 pending 不改 */
export function dismissIntake(list: PendingIntake[], id: string): PendingIntake[] {
  return list.map((it) => (it.id === id && it.status === 'pending' ? { ...it, status: 'dismissed' } : it))
}

/** 应用推进建议：置 applied；非 pending 不改（幂等） */
export function confirmProposal(list: ProgressProposal[], id: string): ProgressProposal[] {
  return list.map((p) => (p.id === id && p.status === 'pending' ? { ...p, status: 'applied' } : p))
}

/** 忽略推进建议：置 dismissed；非 pending 不改（幂等） */
export function dismissProposal(list: ProgressProposal[], id: string): ProgressProposal[] {
  return list.map((p) => (p.id === id && p.status === 'pending' ? { ...p, status: 'dismissed' } : p))
}

/** 拆两区：pending 进 active，其余（confirmed/dismissed/applied）进 collapsed */
export function collapseDismissed<T extends { status: string }>(list: T[]): { active: T[]; collapsed: T[] } {
  const active: T[] = []
  const collapsed: T[] = []
  for (const it of list) {
    if (it.status === 'pending') active.push(it)
    else collapsed.push(it)
  }
  return { active, collapsed }
}

/**
 * 删掉一项后焦点该交给谁（供 `focusListRequested` 焦点交接）：优先后一个，其次前一个，
 * 列表里只剩这一项时返回 null（列表空了，焦点交给外层）。
 *
 * `list` 传**删除前**的列表（顺序即界面顺序），才找得到被删项的位置。
 */
export function nextFocusAfterRemove<T extends { id: string }>(list: T[], removedId: string): string | null {
  const idx = list.findIndex((it) => it.id === removedId)
  if (idx < 0) return list[0]?.id ?? null
  const neighbor = list[idx + 1] ?? list[idx - 1]
  return neighbor ? neighbor.id : null
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null
}

function isPendingIntake(v: unknown): v is PendingIntake {
  if (!isRecord(v)) return false
  return (
    typeof v.id === 'string' &&
    typeof v.title === 'string' &&
    typeof v.source === 'string' &&
    typeof v.receivedAt === 'string' &&
    typeof v.summary === 'string' &&
    (v.status === 'pending' || v.status === 'confirmed' || v.status === 'dismissed') &&
    (v.confirmedTarget === undefined || typeof v.confirmedTarget === 'string')
  )
}

function isProgressProposal(v: unknown): v is ProgressProposal {
  if (!isRecord(v)) return false
  const steps = v.steps
  if (!Array.isArray(steps)) return false
  const stepsOk = (steps as unknown[]).every(
    (s) => isRecord(s) && typeof s.label === 'string' && typeof s.detail === 'string',
  )
  return (
    typeof v.id === 'string' &&
    typeof v.title === 'string' &&
    stepsOk &&
    (v.inactiveReason === undefined || typeof v.inactiveReason === 'string') &&
    (v.status === 'pending' || v.status === 'applied' || v.status === 'dismissed')
  )
}

function storage(): Storage | null {
  try {
    return typeof globalThis.localStorage === 'undefined' ? null : globalThis.localStorage
  } catch {
    // 浏览器禁用存储（隐私模式 / 沙箱）时访问 localStorage 会抛 SecurityError
    return null
  }
}

function readList<T>(key: string, guard: (v: unknown) => v is T): T[] {
  const s = storage()
  if (!s) return []
  try {
    const raw = s.getItem(key)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    if (!isRecord(parsed) || parsed.schemaVersion !== NONLIT_INTAKE_SCHEMA_VERSION) return []
    const items: unknown = parsed.items
    if (!Array.isArray(items)) return []
    const out: T[] = []
    for (const it of items as unknown[]) {
      if (guard(it)) out.push(it)
    }
    return out
  } catch {
    // JSON 损坏 / 存储不可读：回落空列表，不让坏数据进渲染
    return []
  }
}

function writeList<T>(key: string, items: T[]): void {
  const s = storage()
  if (!s) return
  try {
    s.setItem(key, JSON.stringify({ schemaVersion: NONLIT_INTAKE_SCHEMA_VERSION, items }))
  } catch {
    // 配额满 / 存储被禁：静默放弃写回——本地存储只是后端缺位时的回退
  }
}

export function loadIntakes(): PendingIntake[] {
  return readList(INTAKE_STORAGE_KEY, isPendingIntake)
}

export function saveIntakes(items: PendingIntake[]): void {
  writeList(INTAKE_STORAGE_KEY, items)
}

export function loadProposals(): ProgressProposal[] {
  return readList(PROPOSAL_STORAGE_KEY, isProgressProposal)
}

export function saveProposals(items: ProgressProposal[]): void {
  writeList(PROPOSAL_STORAGE_KEY, items)
}
