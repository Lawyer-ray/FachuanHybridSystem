/**
 * 非诉线 B · 跨境合同审查工作台：项目事实 + 外国法条核验。
 *
 * ═══ 2026-11 收口：演示数据全部下线 ═══
 * 这一屏此前是泰国厂房租赁那一单的「专用演示版面」：汇总条读
 * `DEMO_TH_CONTRACT_REVISIONS`（写死 5 处修订），两张动作卡跑写死的六步 / 四闸
 * 进度脚本，底下六张卡（审查进度 / OnlyOffice 原文 / 双语对照 / 法条闸 / 修订清单 /
 * 逐条采纳）全部读 `DEMO_NL2_*`。其中：
 *
 *   · **逐条审查合同** — 没有「按立场逐条比对」的后端；动作卡删除；
 *   · **审查进度 / 修订清单 / 逐条采纳** — 修订结论没有表也没有端点，整块删除；
 *   · **双语对照正文** — 合同正文分段与译文没有后端，删除（原文请用左栏文档预览，
 *     那是真文件）；
 *   · **OnlyOffice 原文卡** — 技术链路是真的，但文件指针是写死的
 *     （`/projects/443` 那个 task id + 固定文件名），等于只对一单有效；删除，
 *     左栏 `DealDocLayout` 已经是同一套 OnlyOffice 预览且按选中文件走；
 *   · **三道规则闸动画** — 讲的是真后端（BARLC）的原理，但展示的是写死日志；
 *     删除，保留下面那张**真查真取**的核验卡。
 *
 * 留下的两样都能追到源头：项目事实取自合同本身，法条核验真调
 * `POST /legal-research/foreign-law/verify`（真 BARLC 数据库）。
 */

import { Scale } from 'lucide-react'

import type { WorkbenchDeal } from '../../types'
import { SectionHead, StatCell, StatStrip } from './nonlit/nonlit-stat'
import { ForeignLawVerifyCard } from './nonlit/crossborder/ForeignLawVerifyCard'
import type { PhaseNode } from './special-phase-tree'
import { parseTermFromName } from './term-from-name'
import { Card } from './ui'

export function CrossBorderWorkbench({
  deal,
  tree,
  today,
}: {
  deal: WorkbenchDeal
  tree: PhaseNode[]
  today: string
}) {
  // 合同字段优先；空了才看名称里的区间（口径同 AdvisorWorkbench）
  const nameTerm = parseTermFromName(deal.client)
  const term = termLabel(deal.from || nameTerm?.from || '', deal.to || nameTerm?.to || '', today)
  const phaseCount = countPhases(tree)
  const deliverableCount = countDeliverables(tree)

  return (
    <Card className="border-0 bg-transparent px-0 py-0 shadow-none">
      <SectionHead title="跨境合同审查" hint="项目事实 + 外国法条核验（真查真取）" />
      <StatStrip className="mt-2.5 grid-cols-2 sm:grid-cols-4">
        <StatCell label="合同期限" value={term} />
        <StatCell label="已设阶段" value={`${phaseCount}`} />
        <StatCell label="交付物" value={`${deliverableCount}`} />
        <StatCell
          label="合同金额"
          value={deal.amount ?? '—'}
          tone={deal.amountNum != null && deal.amountNum > 0 ? 'blue' : undefined}
        />
      </StatStrip>

      <p className="mt-2 flex items-start gap-1.5 text-[10.5px] leading-[1.65] text-muted-foreground">
        <Scale className="mt-[2px] size-3 flex-none" />
        <span>
          合同原文请用左侧文档栏打开（真文件）；审查结论不再由本页虚构——逐条审查走 Bot，
          法条依据用下面这张卡现查。
        </span>
      </p>

      <div className="mt-3.5">
        <ForeignLawVerifyCard />
      </div>
    </Card>
  )
}

/** 合同期限一句话（没填就直说，不猜） */
function termLabel(from: string, to: string, today: string): string {
  if (!from && !to) return '未填写'
  if (!to) return `${from} 起`
  const t = new Date(`${to}T00:00:00`)
  const n = new Date(`${today}T00:00:00`)
  if (Number.isNaN(t.getTime()) || Number.isNaN(n.getTime())) return `${from} → ${to}`
  const days = Math.round((t.getTime() - n.getTime()) / 86400000)
  if (days < 0) return '已届满'
  return `剩 ${days} 天`
}

function countPhases(nodes: PhaseNode[]): number {
  return nodes.reduce((n, x) => n + 1 + countPhases(x.folders), 0)
}

function countDeliverables(nodes: PhaseNode[]): number {
  return nodes.reduce((n, x) => n + x.deliverables.length + countDeliverables(x.folders), 0)
}
