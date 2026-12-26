import { useState } from 'react'
import { Loader2, Sparkles } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'

import { FEE_MODE_OPTIONS } from '../../contract-enums'

/**
 * 收费一节：4 选 1 的收费方式 + 金额 / 风险比例 + 风险模式下的「收费条款」和 AI 起草。
 *
 * ═══ 为什么金额和比例都可以空 ═══
 * 新建项目时律师常常只知道「这单是全风险」而不知道标的额（等起诉状出来才定）。逼着填数
 * 只会逼人填假数，所以两者都能空；空就是 `null`，落库后可在项目页补。
 *
 * ═══ 为什么固定收费不展开条款 ═══
 * 固定收费没有「收多少比例」的条款要谈；全风险 / 半风险和自定义收费都要能填条款正文，
 * 其中风险模式的条款措辞才是要反复改的那段，也是 AI 能帮上忙的那段（骨架来自后端
 * `fee_terms_service` 的全风险模板）。
 *
 * AI 起草只是**填这个 textarea**：失败/被合规拦下都退回手填，绝不阻断立项。
 */

export type FeeMode = 'FIXED' | 'SEMI_RISK' | 'FULL_RISK' | 'CUSTOM'

/** 收费区的受控值：金额与比例存**原始输入串**（允许空串，提交时才转 null） */
export interface FeeDraft {
  mode: FeeMode
  fixedAmount: string
  riskRate: string
  customTerms: string
}

/**
 * AI 起草的入参。字段名与后端 `POST /contracts/fee-clause/draft` 的 body 一致，
 * 注入方可以直接透传，不用再翻译一遍（翻译层最容易被改漏）。
 */
export interface FeeClauseDraftInput {
  case_type: string
  risk_rate: number | null
  fixed_amount: number | null
  custom_terms: string
  our_party: string
  other_party: string
  cause: string
  target_amount: number | null
  extra_requirements?: string[]
}

/** 起草结果，与后端返回同形（`source=blocked` 时 text 为空：风险代理禁区，只能手填） */
export interface FeeClauseResultLike {
  text: string
  source: 'ai' | 'template' | 'blocked'
  warnings: string[]
  compliance: { blocked: boolean; reasons: string[]; suggest: string }
}

/** 空串 / 非数字 → null（金额允许空，但不要把 NaN 写进库） */
function toAmount(text: string): number | null {
  const trimmed = text.trim()
  if (!trimmed) return null
  const n = Number(trimmed)
  return Number.isFinite(n) ? n : null
}

// 代码值就是后端 `FeeMode` 的四个大写码；标签沿用 `contract-enums` 那唯一一份，
// 这里只是把它的 `value: string` 收窄成 FeeMode，不复制一份标签。
const FEE_MODES = FEE_MODE_OPTIONS as ReadonlyArray<{ value: FeeMode; label: string }>

export function FeeClauseField({
  value,
  onChange,
  context,
  onDraft,
}: {
  value: FeeDraft
  onChange: (next: FeeDraft) => void
  /** 起草条款时随请求带上的案子背景（我方/对方/案由/案型） */
  context: { caseType: string; ourParty: string; otherParty: string; cause: string }
  onDraft?: (input: FeeClauseDraftInput) => Promise<FeeClauseResultLike>
}) {
  const [drafting, setDrafting] = useState(false)
  const [confirmOverwrite, setConfirmOverwrite] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notes, setNotes] = useState<string[]>([])

  const riskMode = value.mode === 'FULL_RISK' || value.mode === 'SEMI_RISK'
  /** 自定义收费的条款正文就是必填项，固定收费才没有条款要填 */
  const showTerms = riskMode || value.mode === 'CUSTOM'

  async function runDraft() {
    if (!onDraft) return
    setConfirmOverwrite(false)
    setDrafting(true)
    setError(null)
    setNotes([])
    try {
      const result = await onDraft({
        case_type: context.caseType,
        risk_rate: toAmount(value.riskRate),
        fixed_amount: toAmount(value.fixedAmount),
        custom_terms: value.customTerms,
        our_party: context.ourParty,
        other_party: context.otherParty,
        cause: context.cause,
        target_amount: null,
      })
      const blocked = result.compliance.blocked
      const text = result.text.trim()
      // 成功才覆盖 textarea；blocked 时后端不给文本（风险代理禁区），只提示原因 + 替代建议
      if (text) onChange({ ...value, customTerms: text })
      const complained = blocked ? [...result.compliance.reasons, result.compliance.suggest] : []
      setNotes([...(result.warnings ?? []), ...complained].filter((line) => line.trim().length > 0))
      setError(!text && !blocked ? 'AI 没返回条款，可直接手填' : null)
    } catch (e) {
      setError(errMessage(e, 'AI 起草失败，可直接手填收费条款'))
    } finally {
      setDrafting(false)
    }
  }

  function requestDraft() {
    // 已有内容时先确认，别一键把手写的那段冲掉
    if (value.customTerms.trim()) {
      setConfirmOverwrite(true)
      return
    }
    void runDraft()
  }

  return (
    <section className="flex flex-col gap-2.5">
      <span className="text-small font-[600] text-secondary-foreground">收费</span>

      <div className="flex flex-wrap gap-1.5" role="group" aria-label="收费方式">
        {FEE_MODES.map((option) => {
          const active = option.value === value.mode
          return (
            <button
              key={option.value}
              type="button"
              aria-pressed={active}
              onClick={() => onChange({ ...value, mode: option.value })}
              className={cn(
                'rounded-ctl border px-2 py-[3px] text-small transition-colors pointer-coarse:min-h-11 pointer-coarse:px-3',
                active
                  ? 'border-foreground/40 bg-secondary font-[620] text-foreground'
                  : 'border-border text-secondary-foreground hover:border-foreground/25',
              )}
            >
              {option.label}
            </button>
          )
        })}
      </div>

      <div className="grid grid-cols-2 gap-2.5">
        <label className="flex flex-col gap-1">
          <span className="text-meta text-muted-foreground">
            {value.mode === 'FULL_RISK' ? '前期律师费（可空）' : '固定 / 前期律师费（可空）'}
          </span>
          <Input
            inputMode="decimal"
            value={value.fixedAmount}
            placeholder="例：50000"
            className="h-9"
            onChange={(e) => onChange({ ...value, fixedAmount: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-meta text-muted-foreground">风险比例（%，可空）</span>
          <Input
            inputMode="decimal"
            value={value.riskRate}
            placeholder="例：15"
            className="h-9"
            onChange={(e) => onChange({ ...value, riskRate: e.target.value })}
          />
        </label>
      </div>

      {showTerms && (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-meta text-muted-foreground">
              收费条款{' '}
              {value.mode === 'FULL_RISK' ? '（全风险）' : value.mode === 'SEMI_RISK' ? '（半风险）' : '（自定义）'}
            </span>
            {riskMode && onDraft && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 text-meta pointer-coarse:h-11"
                disabled={drafting}
                onClick={() => requestDraft()}
              >
                {drafting ? <Loader2 className="size-3 animate-spin" /> : <Sparkles className="size-3" />}
                AI 起草
              </Button>
            )}
          </div>
          <Textarea
            value={value.customTerms}
            placeholder="例：按实际收款金额的 15% 收取风险律师费，收到款项后 5 日内支付"
            className="min-h-[72px] text-small"
            onChange={(e) => onChange({ ...value, customTerms: e.target.value })}
          />
          {confirmOverwrite && (
            <div className="flex items-center gap-2 rounded-ctl bg-secondary/60 px-2 py-1.5">
              <span className="text-meta text-secondary-foreground">已写的条款会被覆盖，继续？</span>
              <button
                type="button"
                className="text-meta underline underline-offset-2 hover:text-foreground"
                onClick={() => void runDraft()}
              >
                覆盖并起草
              </button>
              <button
                type="button"
                className="text-meta text-muted-foreground underline underline-offset-2 hover:text-foreground"
                onClick={() => setConfirmOverwrite(false)}
              >
                取消
              </button>
            </div>
          )}
          {notes.length > 0 && (
            <p className="text-meta leading-[1.6] text-status-yellow-fg">{notes.join('；')}</p>
          )}
          {error && <p className="text-meta leading-[1.6] text-status-yellow-fg">{error}</p>}
        </div>
      )}
    </section>
  )
}
