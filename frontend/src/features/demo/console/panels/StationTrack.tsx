/**
 * 控制台左侧「演出轨道」：9 站竖向时间轴 + 预算计。
 *
 * ## 为什么不是一列按钮
 *
 * 原来这里是 9 个并排的圆角按钮，缺口是**看不出节奏**：`34s` 只是一串灰色数字，
 * 主持人上台前没法一眼回答「哪一站最费时间」「现在烧掉多少预算」。轨道把三件事
 * 放到同一个视觉语言里：站序（节点）、时长（右侧时长条，宽度按时长占比）、
 * 当前位置（节点实心 + 预算计推进）。
 *
 * ## 为什么节点用阿拉伯数字、不用站名里的 ①②③
 *
 * 站名本身就带圈码（`① 预处理`）。节点再印一遍圈码，同一行会出现两个「①」。
 * 所以节点只承担「第几站」，圈码留在可访问名里（屏幕阅读器与既有测试都按
 * `① 预处理` 认按钮），视觉上站名从圈码后面接。
 *
 * ## 边界的取舍
 *
 * 1. **只读 `stations/steps` 两个数组**：不 import stations 模块，避免控制台与站点
 *    定义互相引用；数据全由 `DemoConsolePage` 传入。
 * 2. **时长条宽度按最大站时长归一**，不是绝对秒数：绝对比例下 12s 的站只有 3px，
 *    看着像渲染坏了；归一后「谁最费时间」仍然一眼可见（最长那条必定顶满）。
 * 3. **展开只发生在当前站**：同时展开多站会让 9 站列表变成十几行，主持人点错行。
 */

import { Check, ChevronRight } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { DemoStep, Station } from '../stations'

const ACTION_BADGE: Record<DemoStep['action'], string> = {
  goto: '真页面',
  reveal: '展示帧',
  run: '真执行',
  wait: '跳板',
}

/** 圈码 → 空：站名的可访问名保留圈码，视觉上由节点里的数字承担序号。 */
const CIRCLED_PREFIX = /^[①②③④⑤⑥⑦⑧⑨⑩]\s*/u

/** 现场总预算（秒），与右下角 4:55 倒计时同源。 */
const SHOW_BUDGET_SECONDS = 295

export interface StationTrackProps {
  stations: Station[]
  steps: DemoStep[]
  currentStationId: string
  currentStepNo: number
  onJumpStation: (station: Station) => void
  onJumpStep: (stepNo: number) => void
}

export function StationTrack({
  stations,
  steps,
  currentStationId,
  currentStepNo,
  onJumpStation,
  onJumpStep,
}: StationTrackProps) {
  const currentIdx = stations.findIndex((s) => s.id === currentStationId)
  const longest = Math.max(...stations.map((s) => s.seconds), 1)
  const plannedSeconds = stations.reduce((n, s) => n + s.seconds, 0)
  // 预算计推进到「当前站结束」为止：主持人念完这一站才吃掉这一站的预算
  const burnedSeconds = stations.slice(0, Math.max(0, currentIdx + 1)).reduce((n, s) => n + s.seconds, 0)
  const burnPct = Math.min(100, Math.round((burnedSeconds / SHOW_BUDGET_SECONDS) * 100))

  return (
    <aside className="flex flex-col overflow-hidden rounded-[12px] border border-border bg-card/70">
      {/* 预算计：把「4:55 够不够」变成一根能看的进度条，而不是脑算 9 个秒数 */}
      <div className="border-b border-border/80 px-3 pb-2.5 pt-3">
        <div className="flex items-baseline gap-1.5">
          <span className="text-[9.5px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">Run of show</span>
          <span className="ml-auto font-mono text-[10px] tabular-nums text-muted-foreground">
            {burnedSeconds}/{SHOW_BUDGET_SECONDS}s
          </span>
        </div>
        <div className="mt-1.5 h-[3px] w-full overflow-hidden rounded-full bg-secondary">
          <div
            className="h-full rounded-full bg-foreground transition-[width] duration-500 ease-out"
            style={{ width: `${burnPct}%` }}
          />
        </div>
        <p className="mt-1 text-[10px] leading-tight text-muted-foreground">
          {stations.length} 站 · {steps.length} 步 · 已排 {plannedSeconds}s
        </p>
      </div>

      <ol className="flex flex-col px-2 py-2">
        {stations.map((station, idx) => {
          const stationSteps = steps.filter((st) => st.stationId === station.id)
          const active = station.id === currentStationId
          const past = currentIdx >= 0 && idx < currentIdx
          const name = station.label.replace(CIRCLED_PREFIX, '')
          const barPct = Math.max(12, Math.round((station.seconds / longest) * 100))

          return (
            <li key={station.id} className="relative">
              {/* 连接线：连到下一个节点，最后一站不画（否则末端悬空一截） */}
              {idx < stations.length - 1 ? (
                <span
                  aria-hidden
                  className={cn(
                    'absolute left-[15px] top-[26px] h-[calc(100%-26px)] w-px',
                    past ? 'bg-foreground/30' : 'bg-border',
                  )}
                />
              ) : null}

              <button
                type="button"
                onClick={() => onJumpStation(station)}
                aria-label={`${station.label} · ${station.seconds} 秒`}
                aria-current={active ? 'step' : undefined}
                className={cn(
                  'group flex w-full items-center gap-2 rounded-[9px] py-1.5 pl-0.5 pr-1.5 text-left transition-colors',
                  active ? 'bg-secondary/70' : 'hover:bg-secondary/40',
                )}
              >
                <span
                  className={cn(
                    'relative z-[1] grid size-[26px] shrink-0 place-items-center rounded-full border font-mono text-[11px] font-semibold tabular-nums transition-colors',
                    active
                      ? 'border-foreground bg-foreground text-background'
                      : past
                        ? 'border-foreground/25 bg-card text-foreground/70'
                        : 'border-border bg-card text-muted-foreground',
                  )}
                >
                  {past ? <Check className="size-3" aria-hidden /> : idx + 1}
                </span>

                <span className="min-w-0 flex-1">
                  <span
                    className={cn(
                      'block truncate text-[11.5px] leading-tight',
                      active ? 'font-semibold text-foreground' : past ? 'text-foreground/70' : 'text-muted-foreground',
                    )}
                  >
                    {name}
                  </span>
                  {/* 时长条：宽度按最长站归一，长度差就是「谁最费时间」 */}
                  <span className="mt-1 flex items-center gap-1.5" aria-hidden>
                    <span className="h-[2.5px] w-[46px] overflow-hidden rounded-full bg-border/70">
                      <span
                        className={cn('block h-full rounded-full', active ? 'bg-foreground' : 'bg-muted-foreground/45')}
                        style={{ width: `${barPct}%` }}
                      />
                    </span>
                    <span className="font-mono text-[9.5px] tabular-nums text-muted-foreground">{station.seconds}s</span>
                  </span>
                </span>
              </button>

              {active && stationSteps.length > 0 ? (
                <ol className="mb-1.5 ml-[34px] flex flex-col gap-0.5 border-l border-border pl-2">
                  {stationSteps.map((st) => {
                    const isCur = st.stepNo === currentStepNo
                    return (
                      <li key={st.id}>
                        <button
                          type="button"
                          onClick={() => onJumpStep(st.stepNo - 1)}
                          aria-current={isCur ? 'step' : undefined}
                          className={cn(
                            'flex w-full items-center gap-1.5 rounded-[6px] px-1.5 py-1 text-left text-[10.5px] transition-colors',
                            isCur
                              ? 'bg-foreground text-background'
                              : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground',
                          )}
                        >
                          <span className={cn('font-mono text-[9.5px] tabular-nums', isCur ? 'text-background/70' : 'opacity-60')}>
                            {String(st.stepNo).padStart(2, '0')}
                          </span>
                          <span className="truncate">{st.title}</span>
                          <span
                            className={cn(
                              'ml-auto shrink-0 rounded px-1 text-[8.5px]',
                              isCur ? 'bg-background/20 text-background' : 'bg-secondary text-muted-foreground',
                            )}
                          >
                            {ACTION_BADGE[st.action]}
                          </span>
                          {isCur ? <ChevronRight className="size-3 shrink-0" aria-hidden /> : null}
                        </button>
                      </li>
                    )
                  })}
                </ol>
              ) : null}
            </li>
          )
        })}
      </ol>

      <p className="border-t border-border/70 px-3 py-2 text-[9.5px] leading-relaxed text-muted-foreground">
        回车 / → 下一步 · ← 上一步 · A 自动 · L 展厅 · Esc 回单步
      </p>
    </aside>
  )
}
