import { useCallback, useEffect, useRef, useState } from 'react'
import { Plus, X } from 'lucide-react'

import { isLitigationType } from '@/lib/case-type'
import { Input } from '@/components/ui/input'

import { stageOptionsFor } from '../../contract-enums'
import type { LawyerListItem } from '../../types'

/**
 * 子项目 = 后端的案件（`POST /cases/cases/full`）。
 *
 * ═══ 只在诉讼类出现 ═══
 * 非诉类（`special` / `advisor`）没有案件：它们的「子项目」是合同文件夹里的
 * `3-办案/日期-事项/` 目录，由文件树认出来（见 `deal-detail/service-items.ts` 抬头）。
 *
 * ═══ 字段对着 `CaseCreateFull` 来，不再自己缩水 ═══
 * 名称 → `case.name`；案由 → `cause_of_action`；阶段 → `current_stage`（只列该案型合法阶段）；
 * 法院 → `supervising_authorities[0].name`；标的额 → `target_amount`；
 * 指派律师 → `assignments[].lawyer_id`（空则沿用项目主办律师，否则案件建出来没有主办人）。
 *
 * 故意不放的：`preservation_amount`（保全额要到保全阶段才有）、`case_numbers`（判立案才
 * 知道案号）、`previous_case_id`（后续程序不在立项时预建）、`group_key`（由「系列案」勾选
 * 统一生成，不逐行填）。
 */
export interface SubProjectDraft {
  name: string
  stage: string
  cause: string
  court: string
  targetAmount: string
  lawyerIds: number[]
}

export interface SubProjectPayload {
  subProjects?: SubProjectDraft[]
  seriesCase?: boolean
}

const emptySubProject = (): SubProjectDraft => ({
  name: '',
  stage: '',
  cause: '',
  court: '',
  targetAmount: '',
  lawyerIds: [],
})

/** 一行一个卡片：名称独占一行，其余两列，律师用 chip——避免四列挤成一条看不清的表格 */
function SubProjectCard({
  index,
  draft,
  stageOptions,
  lawyers,
  onChange,
  onRemove,
  canRemove,
}: {
  index: number
  draft: SubProjectDraft
  stageOptions: { code: string; label: string }[]
  lawyers: LawyerListItem[]
  onChange: (next: SubProjectDraft) => void
  onRemove: () => void
  canRemove: boolean
}) {
  const patch = (key: keyof SubProjectDraft, value: string) => onChange({ ...draft, [key]: value })
  const nameOf = (id: number) => lawyers.find((l) => l.id === id)?.real_name || `律师 #${id}`

  return (
    <div className="flex flex-col gap-2 rounded-ctl border border-border-subtle bg-surface px-2.5 py-2">
      <div className="flex items-center justify-between">
        <span className="text-meta text-tertiary-foreground">子项目 {index + 1}</span>
        <button
          type="button"
          aria-label={`删除子项目 ${index + 1}`}
          className="text-tertiary-foreground hover:text-foreground disabled:opacity-40"
          disabled={!canRemove}
          onClick={onRemove}
        >
          <X className="size-3.5" />
        </button>
      </div>

      <Input
        aria-label={`子项目 ${index + 1} 名称`}
        placeholder="名称（必填），例：劳动合规咨询"
        value={draft.name}
        onChange={(e) => patch('name', e.target.value)}
      />

      <div className="grid grid-cols-2 gap-2">
        <Input
          aria-label={`子项目 ${index + 1} 案由`}
          placeholder="案由（可空，跟随项目）"
          value={draft.cause}
          onChange={(e) => patch('cause', e.target.value)}
        />
        {stageOptions.length > 0 ? (
          <select
            aria-label={`子项目 ${index + 1} 阶段`}
            className="h-9 rounded-ctl border border-border-default bg-surface px-2 text-small"
            value={draft.stage}
            onChange={(e) => patch('stage', e.target.value)}
          >
            <option value="">阶段（跟随项目）</option>
            {stageOptions.map((o) => (
              <option key={o.code} value={o.code}>
                {o.label}
              </option>
            ))}
          </select>
        ) : (
          <Input
            aria-label={`子项目 ${index + 1} 法院`}
            placeholder="法院 / 仲裁委（可空）"
            value={draft.court}
            onChange={(e) => patch('court', e.target.value)}
          />
        )}
        {stageOptions.length > 0 ? (
          <Input
            aria-label={`子项目 ${index + 1} 法院`}
            placeholder="法院 / 仲裁委（可空）"
            value={draft.court}
            onChange={(e) => patch('court', e.target.value)}
          />
        ) : null}
        <Input
          aria-label={`子项目 ${index + 1} 标的额`}
          placeholder="标的额（可空）"
          inputMode="decimal"
          value={draft.targetAmount}
          onChange={(e) => patch('targetAmount', e.target.value)}
        />
      </div>

      {lawyers.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {draft.lawyerIds.map((id) => (
            <span
              key={id}
              className="flex items-center gap-1 rounded-tag bg-surface-sunken px-1.5 py-0.5 text-meta"
            >
              {nameOf(id)}
              <button
                type="button"
                aria-label={`移除 ${nameOf(id)}`}
                className="text-tertiary-foreground hover:text-foreground"
                onClick={() => onChange({ ...draft, lawyerIds: draft.lawyerIds.filter((x) => x !== id) })}
              >
                <X className="size-3" />
              </button>
            </span>
          ))}
          <select
            aria-label={`子项目 ${index + 1} 指派律师`}
            className="h-7 rounded-ctl border border-border-default bg-surface px-1 text-meta"
            value=""
            onChange={(e) => {
              const id = Number(e.target.value)
              if (id && !draft.lawyerIds.includes(id)) onChange({ ...draft, lawyerIds: [...draft.lawyerIds, id] })
            }}
          >
            <option value="">＋ 指派律师</option>
            {lawyers
              .filter((l) => !draft.lawyerIds.includes(l.id))
              .map((l) => (
                <option key={l.id} value={l.id}>
                  {l.real_name || `律师 #${l.id}`}
                </option>
              ))}
          </select>
        </div>
      ) : null}
    </div>
  )
}

/**
 * 自己管状态，只把「提交时要带什么」交出去（`onChange`）。
 */
export function SubProjectList({
  caseType,
  lawyers,
  onChange,
}: {
  caseType: string
  lawyers: LawyerListItem[]
  onChange: (payload: SubProjectPayload) => void
}) {
  const [enabled, setEnabled] = useState(false)
  const [items, setItems] = useState<SubProjectDraft[]>([])
  const [seriesCase, setSeriesCase] = useState(false)
  const stageOptions = stageOptionsFor(caseType)

  const emit = useCallback(
    (nextItems: SubProjectDraft[], nextSeries: boolean, nextEnabled: boolean) => {
      const named = nextItems.filter((s) => s.name.trim().length > 0)
      // 空行只是点了「添加」没填，不交出无名子项目
      onChange(
        isLitigationType(caseType) && nextEnabled && named.length > 0
          ? { subProjects: named, ...(nextSeries && named.length >= 2 ? { seriesCase: true } : {}) }
          : {},
      )
    },
    [caseType, onChange],
  )
  const apply = (nextItems: SubProjectDraft[]) => {
    setItems(nextItems)
    emit(nextItems, seriesCase, enabled)
  }

  // 同一弹窗内切案型不卸载本组件：items 会留着上一案型的阶段码，父层也还压着旧载荷。
  // 切案型时清掉新案型不合法的旧阶段码并重发（非诉类发空），否则旧子项目/旧阶段码仍随提交带出去。
  const emittedCaseType = useRef(caseType)
  useEffect(() => {
    if (emittedCaseType.current === caseType) return
    emittedCaseType.current = caseType
    const valid = new Set(stageOptionsFor(caseType).map((o) => o.code))
    const nextItems =
      isLitigationType(caseType) && items.some((it) => it.stage && !valid.has(it.stage))
        ? items.map((it) => (it.stage && !valid.has(it.stage) ? { ...it, stage: '' } : it))
        : items
    if (nextItems !== items) setItems(nextItems)
    emit(nextItems, seriesCase, enabled)
  }, [caseType, emit, enabled, items, seriesCase])

  if (!isLitigationType(caseType)) {
    return (
      <p className="border-t border-border-subtle pt-3 text-meta text-tertiary-foreground">
        非诉项目不建案件：服务事项按合同文件夹识别。
      </p>
    )
  }

  return (
    <div className="flex flex-col gap-2 border-t border-border-subtle pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex cursor-pointer items-center gap-2 text-small font-[600] text-secondary-foreground">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => {
              const next = e.target.checked
              setEnabled(next)
              const nextItems = next && items.length === 0 ? [emptySubProject()] : items
              setItems(nextItems)
              emit(nextItems, seriesCase, next)
            }}
          />
          子项目
        </label>
        {enabled ? <span className="text-meta text-tertiary-foreground">后续程序请到项目页新建</span> : null}
      </div>

      {enabled ? (
        <div className="flex flex-col gap-2">
          {items.map((item, index) => (
            <SubProjectCard
              key={index}
              index={index}
              draft={item}
              stageOptions={stageOptions}
              lawyers={lawyers}
              canRemove={items.length > 1}
              onChange={(next) => apply(items.map((it, i) => (i === index ? next : it)))}
              onRemove={() => apply(items.filter((_, i) => i !== index))}
            />
          ))}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="flex items-center gap-1 text-meta text-brand-fg hover:underline disabled:opacity-40"
              disabled={items.length >= 10}
              onClick={() => apply([...items, emptySubProject()])}
            >
              <Plus className="size-3" />
              添加子项目
            </button>
            {items.length >= 2 ? (
              <label className="flex cursor-pointer items-center gap-2 text-meta text-secondary-foreground">
                <input
                  type="checkbox"
                  checked={seriesCase}
                  onChange={(e) => {
                    setSeriesCase(e.target.checked)
                    emit(items, e.target.checked, enabled)
                  }}
                />
                同一系列案
              </label>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  )
}
