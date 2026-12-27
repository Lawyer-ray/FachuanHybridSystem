import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { updateCase, type CaseUpdatePayload } from '../../api'
import { stageLabelsToCodes, stageOptionsFor } from '../../contract-enums'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { CaseListItem, ContractListItem } from '../../types'
import { KV } from '../deal-detail/ui'
import { caseFacts } from './domain'
import { SectionCard } from './SectionCard'

/** 基础信息可编辑字段（提交时只发脏字段，与后端 exclude_unset 同口径） */
interface BasicForm {
  name: string
  status: 'active' | 'closed'
  currentStage: string
  cause: string
  target: string
  preserv: string
  effectiveDate: string
  groupName: string
}

function formFromCase(raw: CaseListItem): BasicForm {
  return {
    name: raw.name || '',
    status: raw.status === '已结案' || raw.status === 'closed' ? 'closed' : 'active',
    currentStage: raw.current_stage || '',
    cause: raw.cause_of_action || '',
    target: raw.target_amount != null ? String(raw.target_amount) : '',
    preserv: raw.preservation_amount != null ? String(raw.preservation_amount) : '',
    effectiveDate: raw.effective_date || '',
    groupName: raw.group_name || '',
  }
}

/* ───────────────────────── 基本信息（可编辑） ───────────────────────── */

export function BasicInfoCard({
  raw,
  contract,
  caseId,
  onChanged,
}: {
  raw: CaseListItem
  contract: ContractListItem | null
  caseId: number
  onChanged: () => void
}) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState<BasicForm>(() => formFromCase(raw))
  const [error, setError] = useState<string | null>(null)

  const save = useMutation({
    mutationFn: async () => {
      const orig = formFromCase(raw)
      const payload: CaseUpdatePayload = {}
      if (form.name.trim() !== orig.name) payload.name = form.name.trim()
      if (form.status !== orig.status) payload.status = form.status
      if (form.currentStage !== orig.currentStage) {
        const code = stageLabelsToCodes([form.currentStage])[0] ?? form.currentStage
        payload.current_stage = code || undefined
      }
      if (form.cause.trim() !== orig.cause) payload.cause_of_action = form.cause.trim()
      if (form.target.trim() !== orig.target) {
        const n = form.target.trim() === '' ? null : Number(form.target)
        if (n != null && (!Number.isFinite(n) || n < 0)) throw new Error('标的额必须是非负数字')
        payload.target_amount = n
      }
      if (form.preserv.trim() !== orig.preserv) {
        const n = form.preserv.trim() === '' ? null : Number(form.preserv)
        if (n != null && (!Number.isFinite(n) || n < 0)) throw new Error('保全金额必须是非负数字')
        payload.preservation_amount = n
      }
      if (form.effectiveDate !== orig.effectiveDate) payload.effective_date = form.effectiveDate || null
      if (form.groupName.trim() !== orig.groupName) payload.group_name = form.groupName.trim()
      if (Object.keys(payload).length === 0) return null
      return updateCase(caseId, payload)
    },
    onSuccess: (updated) => {
      if (updated) toast.success('已保存案件信息')
      setEditing(false)
      setError(null)
      onChanged()
      void qc.invalidateQueries({ queryKey: workbenchKeys.caseDetail(caseId) })
    },
    onError: (e) => setError(errMessage(e, '保存失败，请重试')),
  })

  const stageCodes = contract?.representation_stages?.length
    ? stageLabelsToCodes(contract.representation_stages)
    : null
  const stageChoices = stageOptionsFor(raw.case_type || null).filter(
    (s) => stageCodes == null || stageCodes.includes(s.code),
  )

  if (!editing) {
    const facts = caseFacts(raw)
    return (
      <SectionCard
        title="基本信息"
        action={
          <button
            type="button"
            onClick={() => {
              setForm(formFromCase(raw))
              setError(null)
              setEditing(true)
            }}
            className="text-meta text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:px-2"
          >
            编辑
          </button>
        }
      >
        {facts.length === 0 ? (
          <p className="text-small text-muted-foreground/70">还没有填写案件事实。</p>
        ) : (
          <div className="grid grid-cols-1 @min-[720px]:grid-cols-2">
            {facts.map(([k, v]) => (
              <KV key={k} k={k} v={v} kw={64} />
            ))}
          </div>
        )}
      </SectionCard>
    )
  }

  return (
    <SectionCard title="基本信息 · 编辑">
      <form
        className="grid grid-cols-1 gap-3 @min-[720px]:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (form.name.trim().length === 0) {
            setError('案件名称不能为空')
            return
          }
          save.mutate()
        }}
      >
        <label className="flex flex-col gap-1 @min-[720px]:col-span-2">
          <span className="text-small font-[600] text-secondary-foreground">案件名称</span>
          <Input
            aria-label="案件名称"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            maxLength={255}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">案件状态</span>
          <select
            aria-label="案件状态"
            className="h-9 w-full rounded-card border border-input bg-transparent px-2 text-body outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
            value={form.status}
            onChange={(e) => setForm({ ...form, status: e.target.value === 'closed' ? 'closed' : 'active' })}
          >
            <option value="active">在办</option>
            <option value="closed">已结案</option>
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">当前阶段</span>
          <select
            aria-label="当前阶段"
            className="h-9 w-full rounded-card border border-input bg-transparent px-2 text-body outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
            value={form.currentStage}
            onChange={(e) => setForm({ ...form, currentStage: e.target.value })}
          >
            {!stageChoices.some((s) => s.label === form.currentStage) && form.currentStage && (
              <option value={form.currentStage}>{form.currentStage}</option>
            )}
            {stageChoices.map((s) => (
              <option key={s.code} value={s.label}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">案由</span>
          <Input
            aria-label="案由"
            value={form.cause}
            onChange={(e) => setForm({ ...form, cause: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">标的额（元）</span>
          <Input
            aria-label="标的额"
            type="number"
            min={0}
            value={form.target}
            onChange={(e) => setForm({ ...form, target: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">保全金额（元）</span>
          <Input
            aria-label="保全金额"
            type="number"
            min={0}
            value={form.preserv}
            onChange={(e) => setForm({ ...form, preserv: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">生效日期</span>
          <Input
            aria-label="生效日期"
            type="date"
            value={form.effectiveDate}
            onChange={(e) => setForm({ ...form, effectiveDate: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-small font-[600] text-secondary-foreground">案组名</span>
          <Input
            aria-label="案组名"
            value={form.groupName}
            onChange={(e) => setForm({ ...form, groupName: e.target.value })}
          />
        </label>
        {error && <p className="text-small text-status-red-fg @min-[720px]:col-span-2">{error}</p>}
        <div className="flex items-center gap-2 @min-[720px]:col-span-2">
          <Button type="submit" size="sm" disabled={save.isPending}>
            {save.isPending && <Loader2 className="size-3.5 animate-spin" />}
            保存
          </Button>
          <Button type="button" size="sm" variant="outline" onClick={() => setEditing(false)} disabled={save.isPending}>
            取消
          </Button>
        </div>
      </form>
    </SectionCard>
  )
}
