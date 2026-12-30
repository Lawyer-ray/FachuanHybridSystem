import { useState } from 'react'
import { Link } from 'react-router'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { projectEdit } from '@/app/paths'

import type { DealCase, WorkbenchDeal } from '../../types'
import { fmtCNDate, fmtMoney } from '../../domain'
import type { DeadlineCandidate, StepState } from './detail-domain'
import {
  deadlineChipClasses,
  deadlineChipView,
  nearestDeadline,
} from './detail-domain'
import { ProjectMemoryDrawer } from './ProjectMemoryDrawer'
import { ActionButton, StateDot } from './ui'

/**
 * 项目工作台 hero 区：项目名 + 类型/状态徽标 + 当事人/标的额/收案日 + 右侧快捷动作条。
 *
 * 线索来源全是合同层已有事实（`deal` + 案件列表里最早收案日）：不额外发请求。
 * 快捷动作全部走页面已有的回调（新建案件弹窗 / 记日志展开行 / 生成文书弹窗 / 项目办理抽屉），
 * 不新造接口——项目页只做总览与入口，具体案件操作留给 `/projects/:projectId/cases/:caseId`。
 */
export function ProjectWorkbenchHero({
  deal,
  cases,
  stageChips,
  deadlines,
  today,
  onCreateCase,
  onLog,
  onDraft,
  draftDisabled,
  onOpenActions,
}: {
  deal: WorkbenchDeal
  /** 项下案件（取最早收案日与标的汇总；无案件时回退合同标的/指定日期） */
  cases: DealCase[]
  /** 合同勾选的全部代理阶段（仅在顶部不画进度条/程序图时传） */
  stageChips?: Array<{ stage: string; state: StepState }>
  deadlines?: DeadlineCandidate[]
  today?: Date
  /** 新建案件（复用 AddCaseDialog 入口） */
  onCreateCase?: () => void
  /** 记日志：展开主区的一行 QuickCapture */
  onLog?: () => void
  /** 生成文书：打开案件级起草弹窗（需选案件，无案件时不可用） */
  onDraft?: () => void
  draftDisabled?: boolean
  /** 项目办理（OA 立案 / 项目归档） */
  onOpenActions?: () => void
}) {
  const [memoryOpen, setMemoryOpen] = useState(false)
  const near = deadlines && today ? nearestDeadline(deadlines, today) : null
  const chip = deadlineChipView(near)
  const chipCls = chip ? deadlineChipClasses(chip.tone) : null
  const goDeadlines = () => {
    const el = document.getElementById('rail-deadlines')
    if (!el) return
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ?? false
    el.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  }
  const firstFiled = cases
    .map((c) => c.from)
    .filter(Boolean)
    .sort()[0]
  const filed = firstFiled || deal.from
  const target =
    fmtMoney(cases.map((c) => c.target).find((v) => v != null && v > 0)) ?? deal.amount
  const clientParty = deal.parties.client
  const otherParty = deal.parties.other
  return (
    <>
      <nav className="mb-3.5 flex flex-wrap items-center gap-x-[7px] gap-y-0.5 text-small text-muted-foreground">
        <Link to="/projects" className="flex-none transition-colors hover:text-foreground">
          项目
        </Link>
        <span className="flex-none">/</span>
        <span className="min-w-0 break-words font-[550] text-foreground" title={deal.client}>
          {deal.client.length > 18 ? deal.client.slice(0, 18) + '…' : deal.client}
        </span>
      </nav>
      <section
        aria-label="项目概览"
        className="mb-[18px] rounded-panel border border-border bg-card px-5 py-4 shadow-sm max-[680px]:px-3.5"
      >
        <div className="flex flex-wrap items-start gap-x-5 gap-y-3">
          <div className="min-w-0 flex-1 max-[680px]:basis-full">
            <h1 className="text-display leading-[1.35] font-[760] tracking-[-0.02em] break-all max-[680px]:text-title">
              {deal.client}
            </h1>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-muted-foreground">
              {deal.ctype && <StatusBadge tone="neutral">{deal.ctype}</StatusBadge>}
              {deal.statusLabel && (
                <StatusBadge tone={deal.status === 'archived' ? 'neutral' : 'blue'}>
                  {deal.statusLabel}
                </StatusBadge>
              )}
              {deal.filingNo && <span className="tabular-nums">建档 {deal.filingNo}</span>}
              {filed && <span className="tabular-nums">收案 {fmtCNDate(filed)}</span>}
              {chip && chipCls && (
                <button
                  type="button"
                  aria-label={chip.ariaLabel}
                  title={chip.ariaLabel}
                  onClick={goDeadlines}
                  className={
                    'inline-flex flex-none items-center gap-1.5 rounded-pill border px-2 py-[1px] text-meta leading-[1.6] font-[550] whitespace-nowrap tabular-nums transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
                    chipCls.box
                  }
                >
                  <span aria-hidden className={'inline-block size-[8px] flex-none rounded-full ' + chipCls.dot} />
                  {chip.text}
                </button>
              )}
              {stageChips && stageChips.length > 0 && (
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-small text-muted-foreground">
                  <span className="text-meta tracking-[0.04em] text-muted-foreground">代理阶段</span>
                  {stageChips.map((c) => (
                    <span
                      key={c.stage}
                      title={c.state === 'todo' ? '未启动' : c.state === 'done' ? '已结' : '在办'}
                      className={
                        'inline-flex items-center gap-[5px] rounded-ctl border border-border-light px-1.5 py-[1px] ' +
                        (c.state === 'todo' ? 'text-muted-foreground' : 'font-[600] text-secondary-foreground')
                      }
                    >
                      <StateDot state={c.state} size={7} />
                      {c.stage}
                    </span>
                  ))}
                </div>
              )}
            </div>
            <div className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-small text-secondary-foreground">
              {(clientParty || otherParty) && (
                <span className="min-w-0 break-all">
                  当事人 {clientParty}
                  {otherParty && (
                    <>
                      <span className="mx-1.5 text-micro text-muted-foreground">vs</span>
                      {otherParty}
                    </>
                  )}
                </span>
              )}
              {target && (
                <span className="tabular-nums">
                  标的额 <b className="font-[640]">{target}</b>
                </span>
              )}
            </div>
          </div>
          <div
            className="flex flex-wrap items-center gap-2 max-[680px]:w-full max-[680px]:basis-full"
            aria-label="快捷动作"
          >
            {onCreateCase && (
              <ActionButton dark onClick={onCreateCase} title="在当前项目下新建案件（阶段固定为合同的下一程序）">
                ＋ 新建案件
              </ActionButton>
            )}
            {onOpenActions && (
              <ActionButton onClick={onOpenActions} title="OA 立案 / 项目归档：作用在整个委托，跟审级无关">
                项目办理
              </ActionButton>
            )}
            {onDraft && (
              <ActionButton
                onClick={onDraft}
                disabled={draftDisabled}
                title={draftDisabled ? '先新建或选择一个案件再生成文书' : '生成案件文书'}
              >
                生成文书
              </ActionButton>
            )}
            {onLog && (
              <ActionButton
                onClick={onLog}
                title={cases.length === 0 ? '先新建案件才能记案件日志' : '记一条案件日志（写清日期会一并生成期限）'}
                disabled={cases.length === 0}
              >
                ＋ 记日志
              </ActionButton>
            )}
            <ActionButton title="改项目名称 / 案型 / 状态 / 服务期 / 收费 / 代理阶段" to={projectEdit(deal.id)}>
              编辑
            </ActionButton>
            <ActionButton title="本项目所有 AI 笔记（同团队可见）" onClick={() => setMemoryOpen(true)}>
              AI 上下文
            </ActionButton>
          </div>
        </div>
      </section>
      <ProjectMemoryDrawer open={memoryOpen} onOpenChange={setMemoryOpen} contractId={deal.id} />
    </>
  )
}
