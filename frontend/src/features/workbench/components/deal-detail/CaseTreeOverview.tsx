import { useMemo, useState } from 'react'
import { ChevronRight } from 'lucide-react'

import type { DealCase } from '../../types'
import { branchLabel, caseBranches, lineName } from './detail-domain'
import { Card, StateDot } from './ui'

/**
 * 项目总览：**一棵可展开的树**（项目 → 子项目/程序线 → 子项目里的案件）。
 *
 * ═══ 为什么是树，不是一个扁平清单 ═══
 * 一个委托的真实形态是分层的：一桩事（案组）下面挂着一审 / 二审 / 执行，另一桩事
 * 下面还挂着自己的两审。扁平清单（`CaseOverview` 那版）把三层压成一层，于是同一
 * 条线的程序链要在每行重画一遍、同一条线的案名要念 N 遍——用户的原话：
 * 「一个大项目下面有很多子项目，子项目又有很多子子项目」。
 *
 * 所以这里按层级铺：
 * - 顶层：这条卡片自己（项目）+ 案件数/在办数；
 * - 第二层：程序线（`▾ 线名 一审 → 二审 → 执行 · 3 个案件`），可折叠；
 * - 第三层：这条线上的每个案件（阶段 · 状态 · 案号 · 机构），点行滚到下方那张案件卡。
 *
 * ═══ 单案的线不再套两层 ═══
 * 系列案里十几条线各只有一个案件，套「线 → 案件」两层会白白翻倍行数、行前还多一个
 * 三角。所以**单案的线直接铺一行**（那一行就是那个案件），层级只在真有分支时才出现。
 *
 * ═══ 与下方案件卡的分工 ═══
 * 这里是**索引**（一眼看全 + 跳转），案件卡是**详情**（当事人 / 日志 / 材料）。
 * 索引不重复卡里的东西：不画当事人、不画标的额，只留定位用的阶段、案号、机构。
 */
export function CaseTreeOverview({ cases, onJump }: { cases: DealCase[]; onJump: (caseId: number) => void }) {
  const branches = useMemo(() => caseBranches(cases), [cases])
  const done = cases.filter((c) => c.done).length
  /** 折叠的是「线」，用线首案的 id 作键（线本身没有 id） */
  const [closed, setClosed] = useState<ReadonlySet<number>>(() => new Set())
  const toggle = (key: number) =>
    setClosed((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  return (
    <Card className="mb-[18px] px-5 py-[13px] max-[680px]:px-3.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        {/* 不写「N 条程序线」：没录 previous_case 的案件各自成线，真实线数不可知 */}
        <span className="text-[13.5px] font-[620] tabular-nums">{cases.length} 个案件</span>
        <span className="text-xs text-muted-foreground tabular-nums">
          {cases.length - done} 在办 · {done} 已结
        </span>
      </div>

      <div role="tree" aria-label="项目总览" className="mt-1 flex flex-col">
        {branches.map((line) =>
          line.length === 1 && line[0] ? (
            <SingleCaseRow key={line[0].id} c={line[0]} onJump={onJump} />
          ) : (
            <LineBranch
              key={line[0]?.id ?? 0}
              line={line}
              closed={closed.has(line[0]?.id ?? 0)}
              onToggle={() => toggle(line[0]?.id ?? 0)}
              onJump={onJump}
            />
          ),
        )}
      </div>
    </Card>
  )
}

/** 一条程序线：父行（线名 + 程序链）+ 可折叠的案件行 */
function LineBranch({
  line,
  closed,
  onToggle,
  onJump,
}: {
  line: DealCase[]
  closed: boolean
  onToggle: () => void
  onJump: (caseId: number) => void
}) {
  const name = lineName(line) || line[0]?.cause || '未命名程序线'
  return (
    <div>
      <button
        type="button"
        aria-expanded={!closed}
        onClick={onToggle}
        title={name}
        className="flex w-full cursor-pointer items-center gap-1.5 rounded-[8px] px-1.5 py-[5px] text-left transition-colors hover:bg-secondary"
      >
        <ChevronRight
          className={'size-3.5 flex-none text-muted-foreground/60 transition-transform ' + (closed ? '' : 'rotate-90')}
        />
        <span className="min-w-0 flex-1 truncate text-[12.5px] font-[620] text-secondary-foreground">{name}</span>
        <span className="flex-none text-[11px] text-muted-foreground tabular-nums">{branchLabel(line)}</span>
      </button>
      {!closed && (
        <div className="mt-px mb-1 ml-[13px] border-l border-border-light pl-2">
          {line.map((c) => (
            <CaseLeaf key={c.id} c={c} onJump={onJump} />
          ))}
        </div>
      )}
    </div>
  )
}

/** 线上的一个案件（第三层）：阶段 · 状态 · 案号 · 机构 */
function CaseLeaf({ c, onJump }: { c: DealCase; onJump: (caseId: number) => void }) {
  return (
    <button
      type="button"
      onClick={() => onJump(c.id)}
      title={'跳到 ' + c.name}
      className="flex w-full cursor-pointer items-center gap-2 rounded-[7px] px-1.5 py-[4px] text-left transition-colors hover:bg-secondary"
    >
      <StateDot state={c.done ? 'done' : 'cur'} size={7} />
      <span className="flex-none text-[11.5px] font-[620] text-secondary-foreground">{c.proc}</span>
      <span className="flex-none text-[11px] text-muted-foreground">{c.st}</span>
      <span className="min-w-0 flex-1 truncate text-[11.5px] text-muted-foreground tabular-nums">
        {c.numbers[0] ?? ''}
      </span>
      <span className="max-w-[240px] flex-none truncate text-[11px] text-muted-foreground/80 max-[680px]:hidden">
        {c.auth}
      </span>
    </button>
  )
}

/**
 * 单案的线：**一行就是全部**（没有可展开的子层，硬套两行只是让系列案翻倍）。
 * 案名放在这里——这一层没有线名可借用，不写案名就只剩「一审」两个字。
 */
function SingleCaseRow({ c, onJump }: { c: DealCase; onJump: (caseId: number) => void }) {
  return (
    <button
      type="button"
      onClick={() => onJump(c.id)}
      title={'跳到 ' + c.name}
      className="flex w-full cursor-pointer items-center gap-2.5 rounded-[8px] px-1.5 py-[5px] text-left transition-colors hover:bg-secondary"
    >
      <StateDot state={c.done ? 'done' : 'cur'} size={9} />
      <span className="flex-none text-[11.5px] font-[620] text-secondary-foreground">{c.proc}</span>
      <span className="flex-none text-[11px] text-muted-foreground">{c.st}</span>
      <span className="min-w-0 flex-1 truncate text-[12px]">{c.name}</span>
      <span className="max-w-[240px] flex-none truncate text-[11px] text-muted-foreground/80 max-[680px]:hidden">
        {c.auth}
      </span>
    </button>
  )
}
