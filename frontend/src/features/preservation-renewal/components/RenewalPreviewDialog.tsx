import { useCallback, useEffect, useMemo, useState } from 'react'

import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'

import { fetchPartyDiff, syncParties } from '../api'
import { canSubmit, missingLabel, recomputeMissing } from '../domain'
import type { Measure, PartyDiff, Person, RenewalDraft } from '../types'
import { emptyMeasure, emptyPerson } from '../types'
import { COMPACT_INPUT, CourtContactsBlock, Field, MeasureRow, PartyDiffLine, PersonFields } from './renewal-form-parts'

/**
 * 识别结果的可编辑预览。
 *
 * 为什么必须让律师改：裁定书里通常**没有**申请人的统一社会信用代码、被申请人的身份证号
 * 与住址——这些都是续封申请书的必备栏。硬要求"全自动"就只能编造，编出来的是废文书。
 *
 * 缺项标红用**本地重算**而不是读后端 `missing`：律师一边填，后端那份快照就过期了。
 *
 * 当事人与系统档案的差异另走一条线（`party-diff`）：识别对了但档案旧了是常态。
 * 提示一行红字 + 一个「写回」，把这次核对的结果沉淀回档案，下个案子不用再打一遍。
 * 写回只送律师点过的那几个字段，空值永远不覆盖档案。
 */
export function RenewalPreviewDialog({
  draft,
  open,
  rendering,
  error,
  caseLinked = false,
  onClose,
  onChange,
  onSubmit,
}: {
  draft: RenewalDraft | null
  open: boolean
  rendering: boolean
  error: string | null
  /** 本次识别是否关联了案件。只影响「法院联系人」段的空态文案：没关联就没有联系人可查 */
  caseLinked?: boolean
  onClose: () => void
  onChange: (draft: RenewalDraft) => void
  onSubmit: (draft: RenewalDraft) => void
}) {
  const [local, setLocal] = useState<RenewalDraft | null>(draft)
  const [diffs, setDiffs] = useState<PartyDiff[]>([])
  const [syncing, setSyncing] = useState(false)

  useEffect(() => {
    setLocal(draft)
  }, [draft])

  // 比对单独一拍：抽取主链路不该因为「查档案」失败而变慢或变红
  useEffect(() => {
    if (!open || !draft) {
      setDiffs([])
      return
    }
    let cancelled = false
    const timer = setTimeout(() => {
      fetchPartyDiff(draft)
        .then((items) => {
          if (!cancelled) setDiffs(items)
        })
        .catch(() => {
          if (!cancelled) setDiffs([])
        })
    }, 300)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [open, draft])

  const missing = useMemo(() => (local ? recomputeMissing(local) : new Set<string>()), [local])

  const diffFor = useCallback(
    (role: 'applicant' | 'respondent', index: number) =>
      diffs.find((item) => item.role === role && item.index === index) ?? null,
    [diffs],
  )

  const writeBack = async (diff: PartyDiff) => {
    setSyncing(true)
    try {
      const fields = Object.fromEntries(diff.fields.map((field) => [field.field, field.incoming]))
      const updated = await syncParties([{ client_id: diff.client_id, fields }])
      if (updated > 0) {
        toast.success(`已写回「${diff.client_name}」的档案`)
        setDiffs((prev) => prev.filter((item) => item.client_id !== diff.client_id))
      } else {
        toast.info('档案里已经是最新的了')
      }
    } catch {
      toast.error('写回失败，请重试')
    } finally {
      setSyncing(false)
    }
  }

  if (!local) return null

  const patch = (next: Partial<RenewalDraft>) => {
    const merged = { ...local, ...next }
    setLocal(merged)
    onChange(merged)
  }

  const patchRespondent = (index: number, value: Person) => {
    const respondents = [...local.respondents]
    respondents[index] = value
    patch({ respondents })
  }
  const patchMeasure = (index: number, value: Measure) => {
    const measures = [...local.measures]
    measures[index] = value
    patch({ measures })
  }

  const submit = canSubmit(local)

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      {/* 1280 宽 + 三列：原件那一排「被执行人 / 财产类型 / 开户行 / 尾号 / 起止」本来就该横向读，
          挤成一列会让律师在滚动里丢掉字段之间的对照关系 */}
      {/* 三段式布局：标题 / 独立滚动的内容区 / 固定在底部的按钮条。
          原来是整块 DialogContent 滚动 + footer sticky 负边距，底部按钮会浮在半透明层上，
          后面的输入行透出来（俗称"穿页"）。拆成 flex 列后，footer 是普通子元素，
          背景不透明、不随内容滚动。 */}
      <DialogContent className="flex max-h-[92vh] w-[min(1280px,96vw)] flex-col gap-0 overflow-hidden p-0 sm:max-w-[min(1280px,96vw)]">
        <DialogHeader className="border-b border-border px-5 py-3">
          <DialogTitle>续封申请书 · 核对要素</DialogTitle>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-3">

        {local.degraded && (
          <p className="rounded-[8px] border border-status-amber/40 bg-status-amber-bg px-3 py-2 text-[12.5px] text-status-amber">
            AI 未参与，字段由规则抽取，请逐项核对
          </p>
        )}
        {local.warnings.map((warning) => (
          <p key={warning} className="text-[12.5px] text-muted-foreground">
            · {warning}
          </p>
        ))}

        <Section title="案件">
          <div className="grid grid-cols-1 gap-x-2 gap-y-1.5 sm:grid-cols-6">
            <Field label="法院" missing={missing.has('court_name')} className="sm:col-span-3">
              <Input className={COMPACT_INPUT} value={local.court_name} onChange={(e) => patch({ court_name: e.target.value })} />
            </Field>
            <Field label="执行案号" missing={missing.has('execution_number')} className="sm:col-span-2">
              <Input
                className={COMPACT_INPUT}
                value={local.execution_number}
                placeholder="（20XX）粤01执恢1号"
                onChange={(e) => patch({ execution_number: e.target.value })}
              />
            </Field>
            <Field label="裁定日期" missing={missing.has('ruling_date')} className="sm:col-span-1">
              <Input
                className={COMPACT_INPUT}
                type="date"
                value={local.ruling_date ?? ''}
                onChange={(e) => patch({ ruling_date: e.target.value || null })}
              />
            </Field>
          </div>
        </Section>

        {/* 送达信息放在当事人之前：续封书最后要寄给法院，先让律师确认「寄给谁」有没有同步上。
            只读——见 `CourtContactsBlock` 的注释，这里不该提供编辑入口。 */}
        <Section
          title="法院联系人"
          action={<span className="text-[11px] text-muted-foreground">来自案件联系人，不在此处修改</span>}
        >
          <CourtContactsBlock contacts={local.court_contacts} caseLinked={caseLinked} />
        </Section>

        <Section title="申请人">
          <div className="rounded-[8px] border border-border px-2.5 py-1.5">
            <PersonFields
              person={local.applicant}
              prefix="applicant"
              missing={missing}
              onChange={(value) => patch({ applicant: value })}
            />
            <PartyDiffLine
              diff={diffFor('applicant', -1)}
              syncing={syncing}
              onWriteBack={(item) => void writeBack(item)}
            />
          </div>
        </Section>

        <Section
          title="被申请人"
          action={
            <Button
              size="sm"
              variant="outline"
              onClick={() => patch({ respondents: [...local.respondents, emptyPerson('natural')] })}
            >
              + 添加
            </Button>
          }
        >
          {local.respondents.length === 0 && (
            <p className="text-[12.5px] text-muted-foreground">文书里没认出来，点「+ 添加」手填。</p>
          )}
          <div className="grid grid-cols-1 gap-2 xl:grid-cols-2">
            {local.respondents.map((person, index) => (
              <div key={index} className="rounded-[8px] border border-border px-2.5 py-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] text-muted-foreground">被申请人 {index + 1}</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-6 px-1.5 text-[11px]"
                    onClick={() => patch({ respondents: local.respondents.filter((_, i) => i !== index) })}
                  >
                    删除
                  </Button>
                </div>
                <PersonFields
                  person={person}
                  prefix={`respondents[${index}]`}
                  missing={missing}
                  onChange={(value) => patchRespondent(index, value)}
                />
                <PartyDiffLine
                  diff={diffFor('respondent', index)}
                  syncing={syncing}
                  onWriteBack={(item) => void writeBack(item)}
                />
              </div>
            ))}
          </div>
        </Section>

        <Section
          title="保全措施"
          action={
            <Button size="sm" variant="outline" onClick={() => patch({ measures: [...local.measures, emptyMeasure()] })}>
              + 添加
            </Button>
          }
        >
          {local.measures.map((measure, index) => (
            <MeasureRow
              key={index}
              index={index}
              measure={measure}
              missing={missing}
              onChange={(value) => patchMeasure(index, value)}
              onRemove={() => patch({ measures: local.measures.filter((_, i) => i !== index) })}
            />
          ))}
        </Section>

        <Section title="事实和理由">
          <Textarea
            className="min-h-[150px] text-[13px] leading-6"
            value={local.facts_paragraph}
            onChange={(e) => patch({ facts_paragraph: e.target.value })}
          />
        </Section>

        {error && <p className="text-[12.5px] text-destructive">{error}</p>}

        </div>

        <DialogFooter className="items-center gap-2 border-t border-border bg-background px-5 py-3">
          {!submit && (
            <span className="mr-auto text-[12px] text-muted-foreground">
              还差：{[...missing].slice(0, 4).map(missingLabel).join('、') || '法院 / 执行案号 / 一条完整措施'}
            </span>
          )}
          <Button variant="outline" onClick={onClose}>
            关闭
          </Button>
          <Button disabled={!submit || rendering} onClick={() => onSubmit(local)}>
            {rendering ? '生成中…' : '生成续封申请书'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Section({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="mb-3">
      <div className="mb-1 flex items-center justify-between">
        <b className="text-[12px] font-semibold text-foreground">{title}</b>
        {action}
      </div>
      <div className="flex flex-col gap-1.5">{children}</div>
    </section>
  )
}
