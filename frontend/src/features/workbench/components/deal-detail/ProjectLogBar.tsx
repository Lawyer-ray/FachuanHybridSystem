import { useState } from 'react'
import { X } from 'lucide-react'

import { QuickCapture } from '@/features/quick-capture'

import type { DealCase } from '../../types'
import { caseLogCapture } from './case-log-capture'

/**
 * 项目工作台「记日志」展开行：一行 QuickCapture + 案件选择（多案时选归属案件）。
 *
 * 复用案件卡的同一套落库策略（caseLogCapture：写案件时间轴，认出的日期挂成期限），
 * 不新造接口；项目页只做入口，日志正文/时间轴仍去对应案件详情页看。
 */
export function ProjectLogBar({
  cases,
  onSaved,
  onClose,
}: {
  cases: DealCase[]
  onSaved: () => void
  onClose: () => void
}) {
  const [caseId, setCaseId] = useState<number>(cases[0]?.id ?? 0)
  const selected = cases.find((c) => c.id === caseId) ?? cases[0]
  if (!selected) return null
  return (
    <section aria-label="记日志" className="mb-[18px] rounded-panel border border-border bg-card px-5 py-3.5 shadow-sm max-[680px]:px-3.5">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="text-meta font-[650] tracking-[0.07em] text-muted-foreground">记日志</h2>
        {cases.length > 1 ? (
          <select
            aria-label="归属案件"
            value={selected.id}
            onChange={(e) => setCaseId(Number(e.target.value))}
            className="rounded-ctl border border-border bg-card px-2 py-1 text-small text-secondary-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {cases.map((c) => (
              <option key={c.id} value={c.id}>
                {c.proc} · {c.name}
              </option>
            ))}
          </select>
        ) : (
          <span className="text-small text-muted-foreground">{selected.name}</span>
        )}
        <button
          type="button"
          aria-label="收起记日志"
          onClick={onClose}
          className="ml-auto grid size-7 place-items-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:size-11"
        >
          <X className="size-4" aria-hidden />
        </button>
      </div>
      <QuickCapture
        key={selected.id}
        strategy={caseLogCapture(selected.id)}
        autoFocus
        onEscape={onClose}
        className="max-w-none @min-[700px]:ml-0"
        onSaved={onSaved}
      />
    </section>
  )
}
