import { useState } from 'react'
import { Loader2, Sparkles } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { errMessage } from '@/lib/errors'
import { draftFeeClause } from '../../api/fee-clause'

import { FEE_MODE_OPTIONS } from '../../contract-enums'
import type { FormErrors, ProjectEditForm } from './project-edit-form'

/**
 * 收费一节。
 *
 * **为什么整节都带一句「需管理员确认」**：后端对这四个字段有三重门——只要出现在
 * payload 里就必须 `confirm_finance=true`（否则 400），而且改的人是 superuser
 * （否则 403），还会写一条财务日志。与其让人填完才发现没权限，不如提前说清楚。
 */
export function FinanceFieldsSection({
  form,
  errors,
  onChange,
}: {
  form: ProjectEditForm
  errors: FormErrors
  onChange: (patch: Partial<ProjectEditForm>) => void
}) {
  /**
   * AI 起草收费条款。
   *
   * 只在风险代理（全/半风险）时露出来：固定收费的条款是一句话，没什么可起草的。
   * 生成结果**写进表单而不是直接落库**——收费四字段改动本来就走
   * `confirm_finance` + 管理员那道门，这里只是把文字填好，存不存由人点保存。
   * 命中风险代理禁区时不填任何东西，把后端给的理由原样展示（那种案子根本不能风险代理）。
   */
  const [drafting, setDrafting] = useState(false)
  const [draftNote, setDraftNote] = useState<string | null>(null)
  const [draftBlock, setDraftBlock] = useState<string | null>(null)

  const riskMode = form.feeMode === 'FULL_RISK' || form.feeMode === 'SEMI_RISK'

  async function handleDraft() {
    setDrafting(true)
    setDraftNote(null)
    setDraftBlock(null)
    try {
      const toNum = (v: string) => {
        const n = Number(v.trim())
        return v.trim() !== '' && Number.isFinite(n) ? n : null
      }
      const res = await draftFeeClause({
        draft: {
          case_type: '',
          risk_rate: toNum(form.riskRate),
          fixed_amount: toNum(form.fixedAmount),
          custom_terms: form.customTerms,
          our_party: '',
          other_party: '',
          cause: '',
        },
      })
      if (res.compliance.blocked) {
        setDraftBlock(`${res.compliance.reasons.join('；')}${res.compliance.suggest ? ` ${res.compliance.suggest}` : ''}`)
        return
      }
      onChange({ customTerms: res.text })
      setDraftNote(res.warnings.length ? res.warnings.join('；') : '已起草，请核对后保存')
    } catch (e) {
      setDraftBlock(errMessage(e, 'AI 起草没成功，可直接手写'))
    } finally {
      setDrafting(false)
    }
  }

  return (
    <section className="flex flex-col gap-4 border-b border-border-light pb-5">
      <div className="flex flex-wrap items-baseline gap-2">
        <h2 className="text-[13px] font-[650]">收费</h2>
        <span className="text-[11px] text-muted-foreground/80">
          改动这几个字段会记一条财务日志，且需要管理员权限
        </span>
      </div>

      <div className="grid grid-cols-3 gap-3 max-[680px]:grid-cols-1">
        <label className="flex flex-col gap-1">
          <span className="text-[12px] font-[600] text-secondary-foreground">收费方式</span>
          <select
            className="h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
            value={form.feeMode}
            onChange={(e) => onChange({ feeMode: e.target.value })}
          >
            {FEE_MODE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-[12px] font-[600] text-secondary-foreground">
            {form.feeMode === 'FULL_RISK' ? '前期律师费（可空）' : '固定 / 前期律师费'}
          </span>
          <Input
            inputMode="decimal"
            value={form.fixedAmount}
            placeholder="例：50000"
            onChange={(e) => onChange({ fixedAmount: e.target.value })}
          />
          {errors.fixedAmount && <span className="text-[11px] text-status-red">{errors.fixedAmount}</span>}
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-[12px] font-[600] text-secondary-foreground">风险比例（%）</span>
          <Input
            inputMode="decimal"
            value={form.riskRate}
            placeholder="例：15"
            onChange={(e) => onChange({ riskRate: e.target.value })}
          />
          {errors.riskRate && <span className="text-[11px] text-status-red">{errors.riskRate}</span>}
        </label>
      </div>

      {errors.fee && <span className="text-[11.5px] text-status-red">{errors.fee}</span>}

      <label className="flex flex-col gap-1">
        <span className="flex items-center gap-2 text-[12px] font-[600] text-secondary-foreground">
          自定义收费条款{form.feeMode === 'CUSTOM' ? '（必填）' : '（可选）'}
          {riskMode && (
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={drafting}
              onClick={() => void handleDraft()}
              className="ml-auto"
            >
              {drafting ? <Loader2 className="animate-spin" /> : <Sparkles />}
              AI 起草
            </Button>
          )}
        </span>
        <Textarea
          value={form.customTerms}
          placeholder="例：前期 2 万 + 判决金额的 8%，含执行阶段"
          onChange={(e) => onChange({ customTerms: e.target.value })}
        />
        {draftBlock && (
          <span className="text-[11px] leading-[1.6] text-status-red">{draftBlock}</span>
        )}
        {draftNote && (
          <span className="text-[11px] leading-[1.6] text-muted-foreground">{draftNote}</span>
        )}
      </label>
    </section>
  )
}
