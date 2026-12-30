import { EmptyBlock } from '@/components/shared/AsyncState'

import type { DealCase } from '../../types'
import type { Deadline } from './detail-domain'
import { dueDays, dueLabel, dueTone, dueToneLabel } from './detail-domain'
import { ActionButton, Card, DueGlyph, HeaderAction, SectionHead } from './ui'

/**
 * 项目工作台的「关键期限 / 待办」与「就绪度 / 材料概况」两张摘要卡。
 *
 * 只做总览：期限取右栏同一份 `buildDeadlines` 结果（合同直挂 + 日志级 + 案件直挂），
 * 就绪度/材料按案件列表做人工聚合（案号/法院/标的/日志四项是否已录），
 * 更细的起诉/答辩校验与材料齐备度在 `/projects/:projectId/cases/:caseId` 里看。
 * 无案件/无期限时给一句引导 + 动作，不留大白块。
 */
export function ProjectDeadlinesCard({
  deadlines,
  today,
  onAddDue,
}: {
  deadlines: Deadline[]
  today: Date
  onAddDue: () => void
}) {
  const urgent = deadlines.filter((d) => {
    const tone = dueTone(d.due, today)
    return tone !== 'later'
  })
  return (
    <Card>
      <div className="px-5 pt-3.5 pb-3 max-[680px]:px-3.5">
        <SectionHead
          title="关键期限"
          count={deadlines.length > 0 ? `${deadlines.length} 项` : undefined}
          action={<HeaderAction onClick={onAddDue}>新增</HeaderAction>}
        />
        {deadlines.length === 0 ? (
          <EmptyBlock
            className="px-0 py-2 text-small text-muted-foreground"
            action={
              <ActionButton sm onClick={onAddDue}>
                新增一条期限
              </ActionButton>
            }
          >
            未来 7 天暂无到期期限。新增一条开庭、举证或上诉期限，截止前会在这里提示。
          </EmptyBlock>
        ) : urgent.length === 0 ? (
          <p className="text-small text-muted-foreground">
            未来 7 天无到期期限；其余 {deadlines.length} 项在右栏「期限」里按日期排列。
          </p>
        ) : (
          <ul className="space-y-1.5">
            {urgent.slice(0, 4).map((d) => {
              const tone = dueTone(d.due, today)
              const toneLabel = dueToneLabel(tone, dueDays(d.due, today) ?? d.daysLeft)
              const urgent = tone === 'today' || tone === 'overdue'
              return (
                <li key={d.key} className="grid grid-cols-[14px_minmax(0,1fr)] items-start">
                  <span className="relative">
                    <DueGlyph tone={tone} label={toneLabel} className="absolute top-[5px] left-[3px]" />
                  </span>
                  <span className="min-w-0 pl-[7px]">
                    <span
                      className={
                        'block text-small leading-[1.5] ' +
                        (urgent ? 'font-[640] text-status-red-fg' : 'text-secondary-foreground')
                      }
                    >
                      {d.typeLabel && (
                        <span className="mr-[5px] rounded-tag border border-border-light bg-secondary px-[5px] align-[-1px] text-micro font-[620] text-secondary-foreground">
                          {d.typeLabel}
                        </span>
                      )}
                      {d.content}
                    </span>
                    <span
                      className={
                        'block text-meta tabular-nums ' +
                        (urgent
                          ? 'text-status-red-fg'
                          : tone === 'soon3'
                            ? 'text-status-yellow-fg'
                            : 'text-muted-foreground')
                      }
                    >
                      {dueLabel(d.due, today)} · {toneLabel}
                      <b className="ml-2 font-[620] text-muted-foreground">{d.scope}</b>
                    </span>
                  </span>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </Card>
  )
}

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
