/**
 * 审批卡里的工具参数详情：按 `shortToolName(approval.toolName)` 分发到特化渲染。
 *
 * 为什么必须展示全文：后端全链路（`AgentApproval.tool_args` → SSE `approval_request` →
 * 离线 `/approvals/pending`）都**不截断**参数，唯一截断点是
 * `domain/approval.previewToolArgs`（默认 160 字）。`save_user_skill` 的正文动辄几 KB，
 * `rewrite_folder_file` 的 `replacement` / `apply_document_revisions` 的 `patches`
 * 通常也在 160 字之外——律师若只看到 160 字预览就点「同意」，等于批准一段自己没看过的
 * 指令，审批卡存在的意义就没了。所以这里读**原始** `toolArgs` 渲染全文：
 * 技能/记忆类保留人话特化，其余工具统一在滚动区展示完整脱敏 JSON（超长 base64
 * 折成字节摘要，可展开原文），不可逆写工具再要求勾「已阅读上述参数全文」才解锁同意。
 *
 * 行数约束：`ApprovalCard` 贴着 200 行量级，特化渲染全部放这里，卡片只做分发调用。
 */

import { useState } from 'react'
import { ShieldAlert } from 'lucide-react'

import {
  MEMORY_WRITE_TOOLS,
  SAVE_USER_SKILL_TOOL,
  formatApprovalArgs,
  isIrreversibleWriteTool,
  requiresFullReadAck,
  shortToolName,
} from '../domain'

const DELETE_USER_SKILL_TOOL = 'delete_user_skill'
const SUBMIT_SKILL_REVIEW_TOOL = 'submit_skill_for_review'

/** 提交审批的目标作用域人话（未知值原样显示，别把服务端新枚举吃掉） */
const SCOPE_LABELS: Record<string, string> = {
  firm: '所内（全所律师）',
  team: '团队',
}

export interface ApprovalToolDetailProps {
  /** `approval.toolName` 原文（可能带 `mcp__fachuan__` 前缀，统一在这里归一） */
  toolName: string
  /** `approval.toolArgs` 原始对象——**不是** `previewToolArgs` 的截断串 */
  toolArgs: Record<string, unknown>
  /** 全文已读勾选（受控，卡片据此解锁「同意」；用于技能 / 记忆 / 不可逆写工具） */
  acknowledged?: boolean
  onAcknowledgedChange?: (acknowledged: boolean) => void
}

/** 取一个字符串参数：非字符串/缺失一律归空串（模型可能传数字或 null） */
function textArg(args: Record<string, unknown>, key: string): string {
  const value = args[key]
  return typeof value === 'string' ? value : ''
}

function Field({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex gap-1.5">
      <span className="flex-none text-meta text-muted-foreground">{label}</span>
      <span className={`min-w-0 break-all text-small text-foreground ${mono ? 'font-mono' : ''}`}>{value}</span>
    </div>
  )
}

function SaveUserSkillDetail({
  args,
  acknowledged,
  onAcknowledgedChange,
}: {
  args: Record<string, unknown>
  acknowledged: boolean
  onAcknowledgedChange?: (acknowledged: boolean) => void
}) {
  const title = textArg(args, 'title')
  const name = textArg(args, 'name')
  const description = textArg(args, 'description')
  const body = textArg(args, 'body')
  return (
    <div className="mt-1.5 space-y-1">
      <Field label="中文名" value={title || '（未填）'} />
      <Field label="命令名" value={name ? `/skill:${name}` : '（未填）'} mono />
      {description ? <Field label="说明" value={description} /> : null}
      {/* 风险提示必须比参数更醒目：这段指令此后会一直进模型上下文，而不是这一次生效 */}
      <p className="flex items-start gap-1 text-meta leading-relaxed text-status-yellow-fg">
        <ShieldAlert className="mt-px h-3 w-3 flex-none" aria-hidden />
        保存后，此后每轮对话都会带着这段指令（个人作用域）
      </p>
      {/* 全文原样渲染：滚动区 + 等宽 + 保留换行，目标是把几 KB 正文一字不落地摆出来 */}
      <div
        data-testid="approval-skill-body"
        className="max-h-[calc(var(--app-vh)*40)] overflow-auto break-words whitespace-pre-wrap rounded-ctl border border-border bg-background px-2 py-1.5 font-mono text-meta leading-relaxed text-foreground"
      >
        {body || '（正文为空）'}
      </div>
      <label className="flex cursor-pointer items-center gap-1.5 text-meta text-foreground">
        <input type="checkbox" checked={acknowledged} onChange={(e) => onAcknowledgedChange?.(e.target.checked)} />
        已阅读上述指令全文
      </label>
    </div>
  )
}

function SkillRefDetail({ action, args }: { action: string; args: Record<string, unknown> }) {
  const key = textArg(args, 'key')
  const isDelete = action === DELETE_USER_SKILL_TOOL
  const scope = textArg(args, 'target_scope')
  const scopeLabel = SCOPE_LABELS[scope] ?? scope
  return (
    <div className="mt-1.5 space-y-1">
      <Field label="技能" value={key || '（未给出 key）'} mono />
      {!isDelete && scopeLabel ? <Field label="提交到" value={scopeLabel} /> : null}
      {/* 两个写工具的后果完全不同：删除不可恢复、提交不是生效，必须说清 */}
      <p className="text-meta leading-relaxed text-destructive">
        {isDelete
          ? '同意后该技能立刻从技能索引消失，正文不可恢复；同名所内版（若有）会重新顶上来。'
          : `同意后该技能进入${scopeLabel || '所内/团队'}审批：审批通过前不生效，审批人能看到正文全文。`}
      </p>
    </div>
  )
}

function MemoryWriteDetail({
  action,
  args,
  acknowledged,
  onAcknowledgedChange,
}: {
  action: string
  args: Record<string, unknown>
  acknowledged: boolean
  onAcknowledgedChange?: (acknowledged: boolean) => void
}) {
  const content = textArg(args, 'content')
  const kind = textArg(args, 'kind') || 'fact'
  const contractId = args.contract_id
  const caseId = args.case_id
  const memoryId = textArg(args, 'memory_id')
  const warning =
    action === 'remember'
      ? '同意后这条记忆会进入你之后所有会话的 system prompt（跨会话生效）'
      : action === 'restore_memory'
        ? '同意后这条已删除的记忆会恢复生效，重新进入后续会话的 system prompt'
        : action === 'save_project_note'
          ? '同意后这条项目结论会写入项目，同团队所有律师在对应项目会话里都会读到'
          : '同意后这条案件结论会写入案件，同团队所有律师在对应案件会话里都会读到'
  return (
    <div className="mt-1.5 space-y-1">
      {typeof contractId === 'number' || typeof contractId === 'string' ? (
        <Field label="项目" value={`contract_id=${contractId}`} mono />
      ) : null}
      {typeof caseId === 'number' || typeof caseId === 'string' ? (
        <Field label="案件" value={`case_id=${caseId}`} mono />
      ) : null}
      {memoryId ? <Field label="记忆" value={memoryId} mono /> : null}
      <Field label="类型" value={kind} mono />
      {/* 风险提示必须比参数更醒目：这段文字此后会一直进模型上下文 */}
      <p className="flex items-start gap-1 text-meta leading-relaxed text-status-yellow-fg">
        <ShieldAlert className="mt-px h-3 w-3 flex-none" aria-hidden />
        {warning}
      </p>
      {action !== 'restore_memory' ? (
        <div
          data-testid="approval-memory-content"
          className="max-h-[calc(var(--app-vh)*40)] overflow-auto break-words whitespace-pre-wrap rounded-ctl border border-border bg-background px-2 py-1.5 font-mono text-meta leading-relaxed text-foreground"
        >
          {content || '（内容为空）'}
        </div>
      ) : null}
      {action !== 'restore_memory' ? (
        <label className="flex cursor-pointer items-center gap-1.5 text-meta text-foreground">
          <input type="checkbox" checked={acknowledged} onChange={(e) => onAcknowledgedChange?.(e.target.checked)} />
          已阅读上述内容全文
        </label>
      ) : null}
    </div>
  )
}

/**
 * 兜底详情（227-fe-copilot-1）：所有非特化工具都展示完整脱敏 JSON，不再截成 160 字。
 * 唯一折叠的是上传类工具的 base64 大字段（`[base64 N 字节]`），可一键展开原文；
 * `replacement` / `patches` / `markdown` / `paragraphs` / `content` / `extra` 等
 * 决定后果的文本字段一字不截。
 */
function FullArgsDetail({
  name,
  args,
  acknowledged,
  onAcknowledgedChange,
}: {
  name: string
  args: Record<string, unknown>
  acknowledged: boolean
  onAcknowledgedChange?: (acknowledged: boolean) => void
}) {
  const [showRawBase64, setShowRawBase64] = useState(false)
  const { display, raw, hasBase64 } = formatApprovalArgs(args)
  if (!display) return null
  return (
    <div className="mt-1.5 space-y-1">
      {isIrreversibleWriteTool(name) ? (
        <p className="flex items-start gap-1 text-meta leading-relaxed text-destructive">
          <ShieldAlert className="mt-px h-3 w-3 flex-none" aria-hidden />
          同意后该操作会真实写入/改动文件或对外提交，请核对下方完整参数
        </p>
      ) : null}
      <pre
        data-testid="approval-args-full"
        className="max-h-[calc(var(--app-vh)*40)] overflow-auto whitespace-pre-wrap break-all rounded-ctl border border-border bg-background px-2 py-1.5 font-mono text-meta leading-relaxed text-foreground"
      >
        {showRawBase64 ? raw : display}
      </pre>
      {hasBase64 ? (
        <button
          type="button"
          className="rounded-tag px-1.5 text-meta text-muted-foreground transition-colors hover:text-foreground"
          onClick={() => setShowRawBase64((v) => !v)}
        >
          {showRawBase64 ? '收起 base64 原文' : '展开完整参数（含 base64 原文）'}
        </button>
      ) : null}
      {requiresFullReadAck(name) ? (
        <label className="flex cursor-pointer items-center gap-1.5 text-meta text-foreground">
          <input type="checkbox" checked={acknowledged} onChange={(e) => onAcknowledgedChange?.(e.target.checked)} />
          已阅读上述参数全文
        </label>
      ) : null}
    </div>
  )
}

export function ApprovalToolDetail({ toolName, toolArgs, acknowledged = false, onAcknowledgedChange }: ApprovalToolDetailProps) {
  const name = shortToolName(toolName)
  if (name === SAVE_USER_SKILL_TOOL) {
    return (
      <SaveUserSkillDetail args={toolArgs} acknowledged={acknowledged} onAcknowledgedChange={onAcknowledgedChange} />
    )
  }
  if (name === DELETE_USER_SKILL_TOOL || name === SUBMIT_SKILL_REVIEW_TOOL) {
    return <SkillRefDetail action={name} args={toolArgs} />
  }
  if ((MEMORY_WRITE_TOOLS as readonly string[]).includes(name)) {
    return (
      <MemoryWriteDetail action={name} args={toolArgs} acknowledged={acknowledged} onAcknowledgedChange={onAcknowledgedChange} />
    )
  }
  return (
    <FullArgsDetail
      name={name}
      args={toolArgs}
      acknowledged={acknowledged}
      onAcknowledgedChange={onAcknowledgedChange}
    />
  )
}
