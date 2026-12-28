import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'

import { litigationProjectList, nonLitigationProjectList, projectEdit, projectList } from '@/app/paths'

import type { WorkbenchDeal } from '../../types'
import type { DeadlineCandidate, StepState } from './detail-domain'
import {
  crumbName,
  deadlineChipClasses,
  deadlineChipView,
  headerMetaParts,
  nearestDeadline,
} from './detail-domain'
import { ProjectMemoryDrawer } from './ProjectMemoryDrawer'
import { ActionButton, MetaLine, StateDot } from './ui'

/**
 * 安静页头：面包屑（项目 / 短名）+ 合同名主标题 + meta 单行 + 动作区。
 * **对话**入口只在导航栏（全局侧边栏），页头不再放重复入口；动作区里的
 * 「AI 上下文」不是对话入口，而是本项目 AI 笔记的只读抽屉（见 ProjectMemoryDrawer）。
 * 主标题即合同名（建档时的全称），领域身份不另造名称；标题不限宽——限宽会留下
 * 一大片「标题够不着、按钮够不着」的空白（长案名 3 行折行时尤其明显）。
 */
export function DetailHeader({
  deal,
  stageChips,
  deadlines,
  today,
  onOpenActions,
  extraActions,
}: {
  deal: WorkbenchDeal
  /**
   * 合同勾选的**全部**代理阶段（按程序序）+ 各自状态。
   *
   * 只在顶部既不画进度条也不画程序图时传（single / none）：单案时进度条整块隐藏，
   * 「这个委托约定了哪些程序」就只剩这里能看见——那是律师在编辑页亲手选的，
   * 不能因为「一个案就一个阶段」而消失。画了进度条（chain）或程序图（multi）时传
   * undefined，避免同一事实在页头、泳道列头、案件卡头三处重复。
   */
  stageChips?: Array<{ stage: string; state: StepState }>
  /**
   * 页头「最近期限」chip 的候选期限（与右栏 `DetailRail` 同一份数据）。
   * 不传则页头不显示 chip（向后兼容）；有值时只取未完成里最近一条，>7 天与无期限不占位。
   */
  deadlines?: DeadlineCandidate[]
  /** 今天（本地零点）；与 `deadlines` 成对传，用于算距今天数 */
  today?: Date
  /**
   * 打开「办理」抽屉（**项目级**：OA 立案 / 项目归档）。
   *
   * 这两个动作作用在整个委托上（OA 一个卷、归档整个项目结案），跟审级无关，
   * 所以入口必须在**项目**这一层，而不是只能从某张案件卡里钻进去——
   * 从案件卡进去时它看起来像「一审的 OA 立案」，二审就会有人去重复建卷。
   */
  onOpenActions?: () => void
  /**
   * 页面级补充动作（与「项目办理 / 编辑 / AI 上下文」同一排）。
   *
   * 收在这里而不是在左栏再摆一张卡：这些动作只需要一个入口，说明细节归各自的
   * 弹窗，常驻正文只会把主内容（服务事项流 / 阶段表）往下推一屏。
   */
  extraActions?: ReactNode
}) {
  /** 抽屉开关留在页头（谁渲染触发器谁持状态）：抽屉自身不碰导航，纯只读面板 */
  const [memoryOpen, setMemoryOpen] = useState(false)
  /** 最近期限 chip：复用右栏同一套 `nearestDeadline` / `deadlineChipView` 判据 */
  const near = deadlines && today ? nearestDeadline(deadlines, today) : null
  const chip = deadlineChipView(near)
  const chipCls = chip ? deadlineChipClasses(chip.tone) : null
  // 面包屑「项目」按合同诉讼/非诉归属指到对应一级入口；无 lit 时回全部项目兼容页
  const projectListPath =
    typeof deal.lit === 'boolean'
      ? deal.lit
        ? litigationProjectList()
        : nonLitigationProjectList()
      : projectList()
  const goDeadlines = () => {
    const el = document.getElementById('rail-deadlines')
    if (!el) return
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ?? false
    el.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  }

  return (
    <>
      <nav className="mb-3.5 flex flex-wrap items-center gap-x-[7px] gap-y-0.5 text-small text-muted-foreground">
        <Link to={projectListPath} className="flex-none transition-colors hover:text-foreground">
          项目
        </Link>
        <span className="flex-none">/</span>
        <span className="min-w-0 break-words font-[550] text-foreground" title={deal.client}>
          {crumbName(deal.client)}
        </span>
      </nav>

      {/* 窄屏：标题与动作各占一整行。此前它是「标题 flex-1 + 动作 ml-auto」，
          手机上 flex 会先把标题压成一条窄柱去容纳四个按钮，标题于是折成七八行 */}
      <div className="mb-4">
        {/* 标题行：标题与动作并排（窄屏各自占一整行，见两个 max-[680px] 分支） */}
        <div className="flex flex-wrap items-start gap-[18px] max-[680px]:gap-2.5">
          <div className="min-w-0 flex-1 max-[680px]:basis-full">
            <h1 className="text-display leading-[1.4] font-[760] tracking-[-0.022em] break-all max-[680px]:text-title">
              {deal.client}
            </h1>
          </div>
          <div className="ml-auto flex flex-wrap gap-2 pt-1.5 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full max-[680px]:pt-0">
            {/* 主按钮位给「项目办理」：它是本页唯一能真正完成一件事的动作，
                且作用域是**整个委托**（一张网立案 / 担保在案件卡上，不在这） */}
            {onOpenActions && (
              <ActionButton dark title="OA 立案 / 项目归档：作用在整个委托，跟审级无关" onClick={onOpenActions}>
                项目办理
              </ActionButton>
            )}
            {/* 放在「办理」之后：它是一次**导航**，不是本页的创建动作——所以渲染成真锚点
                （可中键开新标签）。页头主按钮位留给真能完成的事，不再给占位动作 */}
            <ActionButton title="改项目名称 / 案型 / 状态 / 服务期 / 收费 / 代理阶段" to={projectEdit(deal.id)}>
              编辑
            </ActionButton>
            <ActionButton title="本项目所有 AI 笔记（同团队可见）" onClick={() => setMemoryOpen(true)}>
              AI 上下文
            </ActionButton>
            {extraActions}
            {/* 这里不再放「＋ 新增期限 / ＋ 记项目日志」：右栏「期限」节和每张案件卡
                已有对应入口，页头再来一份只是重复。页头只留「编辑」（导航）与
                「AI 上下文」（只读抽屉） */}
          </div>
        </div>

        {/* 案型 / 状态与代理阶段**同一行**：两者都是「这是个什么委托」的一行事实，
            拆两行时代理阶段看着像下面内容块的标题。
            这一行**不放在标题列里**：标题列被右侧动作挤得只剩一半宽，
            带上建档编号后「meta + 三个阶段 chip」会理所当然地折行——
            用整宽渲染，一行放得下才叫同一行。窄屏仍可折行（flex-wrap）。 */}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
          <MetaLine
            parts={headerMetaParts(deal)}
            className="text-body leading-[1.8] text-muted-foreground tabular-nums"
          />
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
      </div>

      <ProjectMemoryDrawer open={memoryOpen} onOpenChange={setMemoryOpen} contractId={deal.id} />
    </>
  )
}
