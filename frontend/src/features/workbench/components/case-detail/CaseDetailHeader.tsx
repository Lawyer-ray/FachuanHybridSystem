import { ChevronLeft, MoreHorizontal, Sparkles } from 'lucide-react'
import { Link, useNavigate } from 'react-router'

import { caseDetail, projectDetail, projectEdit } from '@/app/paths'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import type { DeadlineCandidate } from '../deal-detail/detail-domain'
import {
  crumbName,
  deadlineChipClasses,
  deadlineChipView,
  nearestDeadline,
} from '../deal-detail/detail-domain'
import { CaseNo } from '../deal-detail/ui'
import type { DealCase } from '../../types'

/** 菜单分组标题：小号大写字距标签，不做成可点的 disabled 菜单项（读屏不会当成动作） */
const MENU_GROUP_LABEL = 'px-2 py-1.5 text-micro font-[650] tracking-[0.05em] text-muted-foreground'

/**
 * 案件详情页页头：沿用 new-litigation-visualization 的 V8 顶栏语法——
 * 返回箭头 + 宋体大标题（文件标题用宋体、正文黑体）+ 状态 pill + 一行 meta；
 * 右侧动作按「主操作深色实底、次操作描边、低频收进 ⋯ 菜单」两层。
 *
 * 设计纪律（visual-style.md）：
 * - 平面，无阴影无渐变；层级靠字号、留白和 1px 线；
 * - 状态只用中性灰点，只有真正的例外才给颜色；
 * - 标题用宋体，正文保持无衬线。
 */
export function CaseDetailHeader({
  c,
  rawName,
  contractId,
  contractName,
  siblings = [],
  deadlines,
  today,
  onDraft,
  onAskBot,
  onOpenActions,
  onLinkPrevious,
}: {
  c: DealCase
  rawName: string
  contractId: number | null
  contractName: string
  /** 同项目其他案件（可选）：页头给一个下拉直接切换，不必回右栏卡片再点 */
  siblings?: Array<{ id: number; name: string; proc: string; done: boolean }>
  /** 页头「最近期限」chip 的候选期限（与右栏 `CaseDetailRail` 同一份数据）；不传不显示 */
  deadlines?: DeadlineCandidate[]
  /** 今天（本地零点）；与 `deadlines` 成对传 */
  today?: Date
  onDraft: () => void
  /** 打开全局真实 Bot 面板（携带本案上下文） */
  onAskBot?: () => void
  onOpenActions?: () => void
  onLinkPrevious: () => void
}) {
  const navigate = useNavigate()
  const near = deadlines && today ? nearestDeadline(deadlines, today) : null
  const chip = deadlineChipView(near)
  const chipCls = chip ? deadlineChipClasses(chip.tone) : null
  const goDeadlines = () => {
    const el = document.getElementById('rail-deadlines')
    if (!el) return
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ?? false
    el.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  }
  return (
    <header className="mb-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-small text-muted-foreground">
        <button
          type="button"
          onClick={() => {
            if (contractId != null) void navigate(projectDetail(contractId))
            else void navigate(-1)
          }}
          aria-label="返回"
          title={contractId != null ? '回到所属项目' : '返回上一页'}
          className="-ml-1 grid size-7 place-items-center rounded-ctl transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:size-11 pointer-coarse:-ml-2"
        >
          <ChevronLeft className="size-4" aria-hidden />
        </button>
        <Link to="/projects" className="transition-colors hover:text-foreground">
          项目
        </Link>
        <span className="text-muted-foreground">/</span>
        {contractId != null ? (
          <Link
            to={projectDetail(contractId)}
            title={contractName}
            className="max-w-[28ch] truncate transition-colors hover:text-foreground"
          >
            {crumbName(contractName, 24)}
          </Link>
        ) : (
          <span className="text-muted-foreground">无所属项目</span>
        )}
        <span className="text-muted-foreground">/</span>
        <span className="min-w-0 break-words font-[550] text-foreground">{crumbName(rawName, 18)}</span>
      </div>

      {/* 窄屏：标题区与操作按钮各占一整行（basis-full），避免操作栏把标题挤成窄柱折成多行 */}
      <div className="mt-1.5 flex flex-wrap items-start gap-x-5 gap-y-2">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1.5 max-[680px]:basis-full">
          <h1
            className="font-serif text-hero leading-[1.3] font-[700] tracking-[0.005em] break-all max-[680px]:text-title"
            title={rawName}
          >
            {rawName}
          </h1>
          <span className="inline-flex flex-none items-center gap-1.5 rounded-pill bg-secondary px-2.5 py-[3px] text-small whitespace-nowrap text-secondary-foreground">
            <span
              aria-hidden
              className={'size-[6px] rounded-full ' + (c.done ? 'bg-muted-foreground/50' : 'bg-status-blue')}
            />
            {c.done ? '已结' : '在办'}
          </span>
          {c.proc && <span className="text-lead font-[650] text-secondary-foreground">{c.proc}</span>}
          {c.numbers.map((n) => (
            <CaseNo key={n}>{n}</CaseNo>
          ))}
        </div>

        <div className="ml-auto flex flex-none flex-wrap items-center gap-2 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full">
          {onAskBot && (
            <button
              type="button"
              onClick={onAskBot}
              title="打开右侧全局 Bot，结合本案卷宗与上下文提问（⌘J）"
              className="flex h-[30px] cursor-pointer items-center gap-1.5 rounded-card border border-border bg-card px-3 text-small font-[550] whitespace-nowrap text-secondary-foreground transition-colors hover:bg-secondary pointer-coarse:h-11"
            >
              <Sparkles className="size-3.5" aria-hidden />
              问 Bot
            </button>
          )}
          {onOpenActions && (
            <button
              type="button"
              onClick={onOpenActions}
              title="本案办理：一张网立案 / 申请担保 / 同步一张网案号 / 所函与用印"
              className="flex h-[30px] items-center rounded-card border border-border bg-card px-3 text-small font-[550] whitespace-nowrap text-secondary-foreground transition-colors hover:bg-secondary pointer-coarse:h-11"
            >
              办理
            </button>
          )}
          <button
            type="button"
            onClick={onDraft}
            title="按文书类型起草一份新文书，落进本案文件夹"
            className="flex h-[30px] items-center rounded-card border border-foreground bg-foreground px-3 text-small font-[600] whitespace-nowrap text-background transition-opacity hover:opacity-85 pointer-coarse:h-11"
          >
            ＋ 生成文书
          </button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label="更多案件操作"
                title="更多操作"
                className="grid size-[30px] place-items-center rounded-card border border-border bg-card text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:size-11"
              >
                <MoreHorizontal className="size-4" aria-hidden />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-[180px]">
              {/* 分组一「本次案件」：关联前序与同项目其他案件（都是「这案怎么定位」） */}
              <DropdownMenuLabel className={MENU_GROUP_LABEL}>本次案件</DropdownMenuLabel>
              <DropdownMenuItem onSelect={onLinkPrevious}>关联前序案件</DropdownMenuItem>
              {siblings.length > 0 && (
                <>
                  <DropdownMenuLabel className={MENU_GROUP_LABEL}>同项目其他案件</DropdownMenuLabel>
                  {siblings.map((s) => (
                    <DropdownMenuItem key={s.id} asChild>
                      <Link to={caseDetail(s.id, contractId)}>
                        {s.proc} · {s.name}
                      </Link>
                    </DropdownMenuItem>
                  ))}
                </>
              )}
              {/* 分组二「项目」：回到项目 / 编辑项目（导航到上一层；无危险项不造假项） */}
              {contractId != null && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuLabel className={MENU_GROUP_LABEL}>项目</DropdownMenuLabel>
                  <DropdownMenuItem asChild>
                    <Link to={projectDetail(contractId)}>回到项目</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link to={projectEdit(contractId)}>编辑项目</Link>
                  </DropdownMenuItem>
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-small text-muted-foreground tabular-nums">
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
        {c.auth && <span className="font-[550] text-secondary-foreground">{c.auth}</span>}
        {c.from && <span>收案 {c.from}</span>}
        {c.cause && <span>{c.cause}</span>}
        {c.target != null && c.target > 0 && <span>标的 {fmtTarget(c.target)}</span>}
        {c.preserv != null && c.preserv > 0 && <span>保全 {fmtTarget(c.preserv)}</span>}
        {c.groupName && <span className="text-muted-foreground">{c.groupName}</span>}
      </div>
    </header>
  )
}

function fmtTarget(n: number): string {
  return `¥${n.toLocaleString('zh-CN')}`
}
