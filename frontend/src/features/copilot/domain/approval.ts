/**
 * 审批与状态展示口径：倒计时窗口、离线待审卡映射、任务态徽标、工具参数预览。
 *
 * 倒计时窗口常量是**与后端同步的契约**（backend/apps/agent/…/approval.py 的
 * DEFAULT/CRITICAL/OFFLINE），改一处必须同时改后端——所以三者必须同文件，
 * 且不允许任何调用方自己写死秒数。
 */

import type { Tone } from '@/lib/tone'

import type { PendingApproval, PendingApprovalItem } from '../types'

/* ── 审批倒计时口径（与后端 approval.py 的 DEFAULT/CRITICAL/OFFLINE 常量同步）──
 * 在线：高。三百秒；紧急九百秒（值得多想一会儿）；离线挂起：两小时
 * （后台任务无人可问时 pending 挂起，用户回来处理）。
 */
export const APPROVAL_WINDOW_S = 300
export const APPROVAL_CRITICAL_WINDOW_S = 900
export const APPROVAL_OFFLINE_WINDOW_S = 7200

/** 审批等待上限（秒）：离线 7200；紧急 900；其余 300 */
export function approvalWindowSec(riskLevel?: string, offline?: boolean): number {
  if (offline) return APPROVAL_OFFLINE_WINDOW_S
  return riskLevel === 'critical' ? APPROVAL_CRITICAL_WINDOW_S : APPROVAL_WINDOW_S
}

/**
 * 离线待审批列表项 → 审批卡模型（倒计时按服务端 created_at 起算，窗口 7200s）。
 *
 * `sessionId` **必须收下**：列表端点返回的是「当前律师全部会话」的待审项，
 * 丢掉它就只能靠 store 里另存一份平行 map 去过滤，而历史教训是那种平行结构
 * 一定会在某个分支漏更新（问答卡同型缺陷）。服务端没给就回落调用方传入的
 * 当前会话 id。
 */
export function pendingItemToApproval(
  item: PendingApprovalItem,
  fallbackSessionId?: string,
): PendingApproval {
  return {
    approvalId: item.approval_id,
    toolName: item.tool_name,
    toolArgs: item.tool_args ?? {},
    message: '',
    receivedAt: new Date(item.created_at).getTime() || Date.now(),
    riskLevel: item.risk_level,
    offline: true,
    ...(item.session_id || fallbackSessionId
      ? { sessionId: item.session_id || fallbackSessionId }
      : {}),
  }
}

/**
 * 离线待审批列表项是否已超出等待窗口（服务端懒清理之外的客户端兜底）。
 * 坏日期（NaN/非法字符串）按未超期处理：宁多留一张卡也不误杀。
 */
export function isExpiredOfflineItem(item: PendingApprovalItem, now = Date.now()): boolean {
  const created = new Date(item.created_at).getTime()
  return Number.isFinite(created) && now - created > APPROVAL_OFFLINE_WINDOW_S * 1000
}

/** 审批卡上工具参数的短预览（卡上只放一行，详情看 args JSON） */
export function previewToolArgs(args: Record<string, unknown> | undefined, limit = 160): string {
  if (!args || Object.keys(args).length === 0) return ''
  try {
    const text = JSON.stringify(args)
    return text.length > limit ? `${text.slice(0, limit)}…` : text
  } catch {
    return ''
  }
}

/**
 * 任务式会话状态 → 侧边栏徽标（label + 语义色档）；非任务态返回 null。
 *
 * 返回 Tone 而非硬编码 class：之前写的是 tailwind 原始色（amber/blue/emerald），
 * 淡色主题下可读、暗色下与其它状态色不一致；统一走 StatusBadge 的 --status-* 令牌后，
 * 同一「排队/运行/完成」语义在历史列表、设置页也是同一档颜色。
 */
export function taskBadge(state: string | undefined): { label: string; tone: Tone } | null {
  switch (state) {
    case 'queued':
      return { label: '排队中', tone: 'yellow' }
    case 'running':
      return { label: '运行中', tone: 'blue' }
    case 'succeeded':
      return { label: '已完成', tone: 'green' }
    case 'failed':
      return { label: '失败', tone: 'red' }
    case 'cancelled':
      return { label: '已取消', tone: 'neutral' }
    default:
      return null
  }
}


/* ── 审批卡特化渲染的工具短名与「已阅读全文」解锁口径（与后端 HIGH 分级同口径）──
 *
 * 为什么放在 domain 而不是 ApprovalToolDetail.tsx：该组件产物只应导出组件
 * （eslint react-refresh/only-export-components），常量与纯函数放这里两侧共用，
 * 避免「卡片锁不锁」与「详情渲染哪个」各写一份字面量后漂移。
 */

/** 技能写工具短名（`save_user_skill` 正文动辄几 KB，必须全文展示 + 已读勾选）。 */
export const SAVE_USER_SKILL_TOOL = 'save_user_skill'

/**
 * 持久化记忆 / 项目笔记写工具（B-INJ-10）：它们落库的内容会进后续会话的
 * system prompt（项目笔记还同团队可见），审批卡必须把全文展示给律师，不能只给
 * 160 字预览。涨到 8000 字的 `playbook` 时预览等于没看。
 */
export const MEMORY_WRITE_TOOLS = ['remember', 'restore_memory', 'save_project_note', 'save_case_note'] as const

/** 需要「已阅读全文」勾选才能同意的记忆写工具（restore 无正文可读，不锁）。 */
const MEMORY_CONTENT_TOOLS = ['remember', 'save_project_note', 'save_case_note'] as const

/**
 * 不可逆写工具（227-fe-copilot-1）：它们会真的改/建律师文件、外发或批量落库，
 * 审批卡必须展示完整参数并勾「已阅读」才能同意——与后端 DANGER_PATTERNS 的写面同口径。
 * 精确名覆盖文档工作面，前缀覆盖 rewrite_ / upload_ / execute_ / batch_ / confirm_。
 */
const IRREVERSIBLE_WRITE_TOOLS = [
  'apply_document_revisions',
  'add_document_comments',
  'create_folder_file',
] as const
const IRREVERSIBLE_WRITE_PREFIXES = ['rewrite_', 'upload_', 'execute_', 'batch_', 'confirm_'] as const

/** 是否为不可逆写工具（短名；与后端 HIGH 分级同口径）。 */
export function isIrreversibleWriteTool(shortTool: string): boolean {
  if ((IRREVERSIBLE_WRITE_TOOLS as readonly string[]).includes(shortTool)) return true
  return IRREVERSIBLE_WRITE_PREFIXES.some((prefix) => shortTool.startsWith(prefix))
}

/** 审批卡上需要律师勾「已阅读全文」才能同意的高危写工具（与后端 HIGH 分级同口径）。 */
export function requiresFullReadAck(shortTool: string): boolean {
  return (
    shortTool === SAVE_USER_SKILL_TOOL ||
    (MEMORY_CONTENT_TOOLS as readonly string[]).includes(shortTool) ||
    isIrreversibleWriteTool(shortTool)
  )
}

/** base64 摘要的最小长度：短值保留原样，避免把普通小字段误折叠。 */
const BASE64_SUMMARY_MIN_LENGTH = 64

/**
 * 估算 base64 串解码后的字节数；不是合法 base64（含非法字符/长度非法）时返回 null。
 * 只用于展示摘要（`[base64 N 字节]`），不参与任何解码逻辑。
 */
export function base64DecodedBytes(value: string): number | null {
  const compact = value.replace(/\s+/g, '')
  if (compact.length === 0 || compact.length % 4 === 1) return null
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(compact)) return null
  const padding = compact.endsWith('==') ? 2 : compact.endsWith('=') ? 1 : 0
  return Math.floor((compact.length * 3) / 4) - padding
}

function summarizeBase64Value(keyHint: string, value: string): string {
  if (!/base64/i.test(keyHint) || value.length < BASE64_SUMMARY_MIN_LENGTH) return value
  const bytes = base64DecodedBytes(value)
  return bytes === null ? value : `[base64 ${bytes} 字节]`
}

function summarizeBase64Args(value: unknown, keyHint = ''): unknown {
  if (typeof value === 'string') return summarizeBase64Value(keyHint, value)
  if (Array.isArray(value)) return value.map((item) => summarizeBase64Args(item, keyHint))
  if (value !== null && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = summarizeBase64Args(item, key)
    }
    return out
  }
  return value
}

function safePrettyJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2) ?? String(value)
  } catch {
    return String(value)
  }
}

export interface ApprovalArgsText {
  /** 默认展示：完整 JSON，只把超长 base64 字段折成字节摘要（文本字段一字不截） */
  display: string
  /** 原始完整 JSON（含 base64 原文）；无 base64 折叠时与 display 相同 */
  raw: string
  /** 是否存在被折叠的 base64 字段（需要「展开完整参数」入口） */
  hasBase64: boolean
}

/**
 * 审批卡入参全文格式化（227-fe-copilot-1）：**绝不截断**文本字段。
 * 唯一折叠的是超长 base64（上传类工具的几 MB 文件内容），以 `[base64 N 字节]` 摘要
 * 展示并可展开原始 JSON，避免大字段撑爆审批卡 DOM，同时不隐藏任何决定后果的语义。
 */
export function formatApprovalArgs(args: Record<string, unknown> | undefined): ApprovalArgsText {
  if (!args || Object.keys(args).length === 0) return { display: '', raw: '', hasBase64: false }
  const raw = safePrettyJson(args)
  const display = safePrettyJson(summarizeBase64Args(args))
  return { display, raw, hasBase64: display !== raw }
}
