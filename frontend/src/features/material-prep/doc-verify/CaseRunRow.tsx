/**
 * 「回传件核对」历史卡里的一行：文书名 + 当时的结论 + 时间 + 覆盖率，再摊开发现项。
 *
 * 从 `CaseVerifyCard.tsx` 拆出来（前端规模红线 >350 行触发拆分）：这一行自带两个展开态
 * （哪一条差异摊开、要不要把剩下的全摊开），而卡片那边管的是筛选与分页——是两件事。
 * 混在一个文件里改对照交互时，很容易顺手碰坏 `state` / `offset` 的拼装。
 *
 * 同一时刻只开一条差异：这一行要同时放结论、时间、覆盖率，开两条就得来回滚着比。
 * 折掉的发现项写成**按钮**（不是一句灰字），否则律师会以为这件就两处问题。
 */
import { useState } from 'react'

import type { VerifyRunOut } from './api'
import { coverageTextOf, pageCoverageOf } from './run-coverage'
import { FindingLine } from './run-display'
import { runTimeText } from './run-list'

/**
 * 每行最多摊开几条发现项。取 2（待裁决清单那边是 3）：这张卡是**历史**，
 * 一行要同时放结论、时间、覆盖率；发现项多摊一条，列表就少看见一条记录。
 * 折掉的条数显式写「还有 N 条未显示」——那一行**是按钮**：写死成一句灰字，
 * 律师会以为这件就两处问题，点也点不动（项目页演示时这一行就是六处异常的入口）。
 */
const FINDINGS_SHOWN = 2

export function CaseRunRow({ run }: { run: VerifyRunOut }) {
  /** 这一件里哪一条正摊开着（key 唯一） */
  const [openKey, setOpenKey] = useState<string | null>(null)
  /** 「还有 N 条未显示」被点开过没有：默认只摊两条，不点就保持折叠。 */
  const [showAll, setShowAll] = useState(false)
  const shown = run.findings.slice(0, showAll ? run.findings.length : FINDINGS_SHOWN)
  const hidden = run.findings.length - shown.length
  return (
    <div className="mt-2 @container rounded-card border border-border-light bg-background p-2.5">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span className="min-w-[100px] flex-1 truncate text-body font-[550]" title={run.doc_type}>
          {run.doc_type}
        </span>
        <span className="flex-none text-meta text-muted-foreground">{run.state_label}</span>
        {run.last_decision_action === 'accept' && (
          <span className="flex-none rounded bg-status-green-bg px-1 text-micro leading-4 text-status-green-fg">
            已采纳
          </span>
        )}
        {run.last_decision_action === 'reject' && (
          <span className="flex-none rounded bg-secondary px-1 text-micro leading-4 text-muted-foreground">
            已退回
          </span>
        )}
        <span className="flex-none text-meta text-muted-foreground/80 tabular-nums">
          {runTimeText(run.created_at)}
        </span>
      </div>
      <div className="mt-0.5 text-meta text-muted-foreground">{coverageTextOf(pageCoverageOf(run.coverage))}</div>
      {shown.length > 0 && (
        <div className="mt-1.5 flex min-w-0 flex-col gap-1">
          {shown.map((finding, i) => {
            const key = `${finding.code}-${finding.page ?? 'x'}-${i}`
            // 两侧都没值的发现项（纯覆盖度提示）没有「哪里不一样」可看，不装成按钮
            const comparable = Boolean(finding.expected || finding.actual)
            return (
              // key 稳定：点开一条时只有对照面板在动，已经念过的行不重新淡入
              <div
                key={key}
                className="min-w-0 animate-in fade-in motion-reduce:animate-none"
                style={{ animationDuration: '140ms' }}
              >
                <FindingLine
                  finding={finding}
                  expanded={openKey === key}
                  onOpen={comparable ? () => setOpenKey((cur) => (cur === key ? null : key)) : undefined}
                />
              </div>
            )
          })}
          {hidden > 0 && (
            <button
              type="button"
              onClick={() => setShowAll(true)}
              className="self-start rounded-tag text-meta text-muted-foreground underline decoration-dotted underline-offset-2 transition-colors hover:text-foreground"
            >
              还有 {hidden} 条未显示
            </button>
          )}
        </div>
      )}
    </div>
  )
}
