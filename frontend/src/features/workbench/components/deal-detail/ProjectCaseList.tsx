import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router'

import { EmptyBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { caseDetail } from '@/app/paths'

import type { DealCase } from '../../types'
import { fmtMoney } from '../../domain'
import type { MetaPart } from './detail-domain'
import { legalStatusGroups } from './detail-domain'
import { titleCoversParties } from './detail/case-section-domain'
import { ActionButton, Card, MetaLine, StateDot } from './ui'

/**
 * 项下案件：紧凑卡列表（一案一行：案件名 / 案号·机构·案由·收案 / 程序·状态·标的·保全·最近更新 + 进入案件页）。
 *
 * 标题通常已自带全部当事人姓名（如「甲诉乙公司买卖合同纠纷」），此时不再重复渲染
 * 当事人行；只有标题是泛称或漏了当事人时，才在标题下补一行紧凑灰字（判据 `titleCoversParties`）。
 * 标的额只在状态行出现一次，不再在 meta 行重复；元数据也收敛为一行。
 *
 * 项目页只做总览与入口：完整操作面板（日志 / 文件夹 / 证据 / 生成文书 / 办理）都在
 * `/projects/:projectId/cases/:caseId`（`caseDetail(c.id, projectId)` 的 canonical 地址）。
 * 无案件时给一句引导 + 新建案件按钮，不留大白块。
 */
export function ProjectCaseList({
  cases,
  projectId,
  onCreateCase,
  onLinkPrevious,
  highlightId,
}: {
  cases: DealCase[]
  projectId: number
  onCreateCase?: () => void
  /** 多条程序线时，未关联前序的案件给一个补录入口（复用 LinkPreviousCaseDialog） */
  onLinkPrevious?: (c: DealCase) => void
  /** 刚建好的案件短暂高亮（与 stepper 跳转同一口径） */
  highlightId?: number | null
}) {
  if (cases.length === 0) {
    return (
      <Card className="p-4">
        <EmptyBlock
          className="px-2 py-6 text-body text-muted-foreground"
          action={
            onCreateCase ? (
              <ActionButton dark onClick={onCreateCase}>
                ＋ 新建案件
              </ActionButton>
            ) : undefined
          }
        >
          还没有项下案件。新建一案后，这里会按阶段列出每个案件，点卡片进入案件工作台。
        </EmptyBlock>
      </Card>
    )
  }
  return (
    <Card className="overflow-hidden">
      <div className="flex items-center gap-2 border-b border-border-light px-5 py-3 max-[680px]:px-3.5">
        <h2 className="text-meta font-[650] tracking-[0.07em] text-muted-foreground">项下案件</h2>
        <span className="text-meta text-muted-foreground tabular-nums">{cases.length} 个</span>
        {onCreateCase && (
          <span className="ml-auto">
            <ActionButton sm onClick={onCreateCase} title="在当前项目下新建案件">
              ＋ 新建案件
            </ActionButton>
          </span>
        )}
      </div>
      <ul className="divide-y divide-border-light">
        {cases.map((c) => {
          const latest = c.logs[0]?.when.slice(0, 10) ?? c.from
          const target = fmtMoney(c.target)
          const preserv = fmtMoney(c.preserv)
          const metaParts: MetaPart[] = []
          if (c.numbers[0]) metaParts.push({ v: c.numbers[0] })
          if (c.auth) metaParts.push({ v: c.auth })
          if (c.cause) metaParts.push({ v: c.cause })
          if (c.from) metaParts.push({ k: '收案', v: c.from })
          const partyGroups = titleCoversParties(c) ? [] : legalStatusGroups(c)
          return (
            <li
              key={c.id}
              id={'case-' + c.id}
              className={
                'flex flex-wrap items-center gap-x-4 gap-y-1.5 px-5 py-3 transition-colors hover:bg-secondary/40 max-[680px]:px-3.5 ' +
                (highlightId === c.id ? 'bg-secondary/60' : '')
              }
            >
              <div className="min-w-0 flex-1 max-[680px]:basis-full">
                <div className="flex min-w-0 items-center gap-2">
                  <StateDot state={c.done ? 'done' : 'cur'} size={7} />
                  <Link
                    to={caseDetail(c.id, projectId)}
                    title={c.name}
                    className="min-w-0 truncate text-body font-[620] text-secondary-foreground underline-offset-2 hover:text-foreground hover:underline"
                  >
                    {c.name}
                  </Link>
                </div>
                {metaParts.length > 0 && (
                  <MetaLine
                    parts={metaParts}
                    className="mt-0.5 pl-[15px] text-meta leading-relaxed text-muted-foreground tabular-nums"
                  />
                )}
                {partyGroups.length > 0 && (
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 pl-[15px] text-meta text-muted-foreground">
                    {partyGroups.map((g, i) => (
                      <span key={g.status} className="min-w-0 whitespace-nowrap max-[680px]:whitespace-normal">
                        {i > 0 && <span className="mr-1.5">·</span>}
                        <span className="font-[600]">{g.status}</span>{' '}
                        <span>{g.people.map((p) => p.name).join('、')}</span>
                      </span>
                    ))}
                  </div>
                )}
                <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 pl-[15px] text-meta text-muted-foreground tabular-nums">
                  <span>{c.proc}</span>
                  {(c.st || c.done) && (
                    <StatusBadge tone={c.done ? 'neutral' : 'blue'} size="xs">
                      {c.st || (c.done ? '已结' : '在办')}
                    </StatusBadge>
                  )}
                  {target && <span className="font-[600] text-secondary-foreground">{target}</span>}
                  {preserv && <span>保全 {preserv}</span>}
                  {latest && <span>最近更新 {latest}</span>}
                  {onLinkPrevious && !c.prev && (
                    <button
                      type="button"
                      onClick={() => onLinkPrevious(c)}
                      className="cursor-pointer rounded-tag underline underline-offset-2 transition-colors outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
                    >
                      关联前序案件
                    </button>
                  )}
                </div>
              </div>
              <Link
                to={caseDetail(c.id, projectId)}
                aria-label={`进入案件页：${c.name}`}
                className="inline-flex flex-none items-center gap-1 rounded-card border border-border bg-card px-2.5 py-1 text-meta font-[550] whitespace-nowrap text-secondary-foreground transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11"
              >
                进入案件页
                <ArrowRight className="size-3" aria-hidden />
              </Link>
            </li>
          )
        })}
      </ul>
    </Card>
  )
}
