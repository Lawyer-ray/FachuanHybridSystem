/**
 * 专项服务 · 阶段进度汇总（**全部由真实阶段树推出**）
 *
 * 这一屏原来是一整套演示工作台：阶段板、甘特图、风险清单、客户确认卡、变更记录、
 * 交付物抽屉，全部读 `DEMO_NL1_*` 写死常量（关厂清盘那 7 个阶段）。2026-11 收口
 * 时逐个下线——其中只有「阶段」在后端有真身（`Contract.stages` + `GET/PUT
 * /contracts/{id}/stages`），其余五样既没有表也没有端点。
 *
 * 现在这里只做一件事：把 `useSpecialPhases` 读回来的**真树**汇总成一排数字，
 * 让律师一眼看到「设计了几步、走完几步、还有几份交付物没收」。
 *
 * 与 `PhaseListCard` 的分工：那张是**表**（可改名、调序、加交付物、起草），
 * 这张是**读数**（只统计不改）。读数与表同源于同一棵 `tree`，所以永远不会出现
 * 「上面写 5 个阶段、下面列 7 行」。
 */

import { CheckCircle2, CircleDashed, Clock } from 'lucide-react'

import { cn } from '@/lib/utils'

import { SectionHead, StatCell, StatStrip } from './nonlit-stat'
import { flattenTree, type PhaseNode } from '../special-phase-tree'
import { phaseTally } from './special-phase-tally'
import { Card } from '../ui'

export function SpecialProgressCard({ tree, isLoading }: { tree: PhaseNode[]; isLoading: boolean }) {
  const t = phaseTally(tree)
  const empty = !isLoading && t.phases === 0

  return (
    <Card className="px-[18px] py-[15px]">
      <SectionHead title="阶段进度" hint="按合同约定的阶段与交付物汇总" />

      {empty ? (
        <div className="mt-3 rounded-[9px] border border-dashed border-border-light bg-secondary/20 px-3 py-3 text-[11px] leading-[1.7] text-muted-foreground">
          这个专项项目还没有阶段。专项服务按阶段验收，先用下方「阶段与交付物」表头的「设计阶段」把服务拆成几步，
          每步写明验收标准与交付物；之后交付物落到合同文件夹时会自动打勾。
        </div>
      ) : (
        <>
          <StatStrip className="mt-3 grid-cols-2 sm:grid-cols-5">
            <StatCell label="阶段" value={`${t.phases}`} />
            <StatCell label="已完成" value={`${t.done}`} tone={t.done > 0 ? 'green' : undefined} />
            <StatCell label="进行中" value={`${t.doing}`} tone={t.doing > 0 ? 'blue' : undefined} />
            <StatCell
              label="交付物"
              value={`${t.delivered}/${t.deliverables}`}
              tone={t.deliverables > 0 && t.delivered === t.deliverables ? 'green' : undefined}
            />
            <StatCell label="阶段完成度" value={`${t.pct}%`} tone={t.pct === 100 ? 'green' : t.pct > 0 ? 'blue' : undefined} />
          </StatStrip>

          {/* 阶段状态一览：一行一个阶段，状态点 + 名字 + 交付物比。
              不做进度条：阶段之间是串行验收关系，把「完成度」画成一条连续进度会暗示
              可以「完成 3.4 个阶段」。 */}
          <ul className="mt-2.5 flex flex-col gap-[3px]">
            {flattenTree(tree).map(({ node, no }) => {
              const dd = node.deliverables.filter((d) => !d.planned && d.subpath).length
              return (
                <li key={node.key} className="flex items-center gap-2 rounded-[7px] px-2 py-1 text-[11.5px] hover:bg-secondary/40">
                  <StateIcon state={node.state} />
                  <span className="w-[34px] flex-none tabular-nums text-[10.5px] text-muted-foreground">{no}</span>
                  <span
                    className={cn(
                      'min-w-0 flex-1 truncate',
                      node.state === 'done' ? 'text-secondary-foreground/70' : 'text-foreground',
                    )}
                    title={node.acceptance || node.name}
                  >
                    {node.name}
                  </span>
                  {node.deliverables.length > 0 ? (
                    <span className="flex-none text-[10.5px] tabular-nums text-muted-foreground">
                      {dd}/{node.deliverables.length} 份
                    </span>
                  ) : (
                    <span className="flex-none text-[10.5px] text-muted-foreground">无交付物</span>
                  )}
                </li>
              )
            })}
          </ul>
        </>
      )}
    </Card>
  )
}

function StateIcon({ state }: { state?: PhaseNode['state'] }) {
  if (state === 'done') return <CheckCircle2 className="size-3 flex-none text-status-green" />
  if (state === 'doing') return <Clock className="size-3 flex-none text-status-blue" />
  return <CircleDashed className="size-3 flex-none text-muted-foreground/60" />
}
