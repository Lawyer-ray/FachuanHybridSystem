import { EmptyBlock } from '@/components/shared/AsyncState'

import type { DealCase } from '../../types'
import { ActionButton, Card, SectionHead } from './ui'

/**
 * 项目工作台的「就绪度 / 材料概况」摘要卡。
 *
 * 期限统一收敛在右栏 DetailRail 的「期限」节，避免主区与右栏同屏重复展示。
 * 就绪度/材料按案件列表做人工聚合（案号/法院/标的/日志四项是否已录），
 * 更细的起诉/答辩校验与材料齐备度在 `/projects/:projectId/cases/:caseId` 里看。
 * 无案件时给一句引导 + 动作，不留大白块。
 */
export function ProjectReadinessCard({
  cases,
  onCreateCase,
}: {
  cases: DealCase[]
  onCreateCase?: () => void
}) {
  if (cases.length === 0) {
    return (
      <Card>
        <div className="px-5 pt-3.5 pb-3 max-[680px]:px-3.5">
          <SectionHead title="就绪度 / 材料" />
          <EmptyBlock
            className="px-0 py-2 text-small text-muted-foreground"
            action={
              onCreateCase ? (
                <ActionButton sm onClick={onCreateCase}>
                  ＋ 新建案件
                </ActionButton>
              ) : undefined
            }
          >
            尚无案件可汇总就绪度；建案后按案号、法院、标的、日志聚合概况。
          </EmptyBlock>
        </div>
      </Card>
    )
  }
  const done = cases.filter((c) => c.done).length
  const live = cases.length - done
  const withNumbers = cases.filter((c) => c.numbers.length > 0).length
  const withCourt = cases.filter((c) => Boolean(c.auth)).length
  const withTarget = cases.filter((c) => c.target != null && c.target > 0).length
  const withLogs = cases.filter((c) => c.logs.length > 0).length
  const rows: Array<[string, string, boolean]> = [
    ['案件进度', `${live} 在办 · ${done} 已结`, live > 0 || done > 0],
    ['案号已录', `${withNumbers} / ${cases.length}`, withNumbers === cases.length],
    ['受理法院已录', `${withCourt} / ${cases.length}`, withCourt === cases.length],
    ['标的额已录', `${withTarget} / ${cases.length}`, withTarget === cases.length],
    ['已有日志', `${withLogs} / ${cases.length}`, withLogs === cases.length],
  ]
  return (
    <Card>
      <div className="px-5 pt-3.5 pb-3 max-[680px]:px-3.5">
        <SectionHead title="就绪度 / 材料" count="清单聚合" />
        <dl className="grid grid-cols-1 gap-x-6 @min-[900px]:grid-cols-2">
          {rows.map(([k, v, ok]) => (
            <div key={k} className="flex items-baseline justify-between gap-2 border-b border-border-light py-[5px] last:border-b-0">
              <dt className="text-small text-muted-foreground">{k}</dt>
              <dd
                className={
                  'text-small font-[600] tabular-nums ' +
                  (ok ? 'text-secondary-foreground' : 'text-status-yellow-fg')
                }
              >
                {v}
              </dd>
            </div>
          ))}
        </dl>
        <p className="mt-2 text-meta leading-[1.6] text-muted-foreground">
          起诉 / 答辩条件与材料齐备度在对应案件的详情页「概览」里逐项校验。
        </p>
      </div>
    </Card>
  )
}
