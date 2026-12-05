/**
 * 全局演示遥控条（17 步单屏镜像模式，挂在 AppShell 底部）。
 *
 * 边界：
 * - 只在 `getDemoMode() === 'step'` 且非 `/demo/litigation`、`/demo/live` 时渲染；
 * - **任何演示栈端口上都不渲染**（`isDemoPort()`）：那里由 6 幕 actor 的胶囊 ▶ 驱动；
 * - `live` 模式下自动隐藏，保证业务真页面零演示条视觉干扰；
 * - 与 4:55 右下角倒计时协同：左侧留白、右侧预留倒计时悬浮空间，绝不重叠；
 * - 响应全局 `DEMO_SPACE_ADVANCE_EVENT`（按空格推进下一步），在真页面与控制台之间丝滑衔接；
 * - 主持人自己用顶部菜单跳页时，按当前 URL 反推步号（见 `step-match.ts`），不靠手动对齐。
 */

import { useCallback, useEffect, useState } from 'react'
import { useLocation } from 'react-router'

import { ChevronLeft, ChevronRight, Compass, LayoutDashboard, X } from 'lucide-react'

import { cn } from '@/lib/utils'

import {
  DEFAULT_DEMO_CONTEXT,
  DEMO_CONTEXT_MISSING_MESSAGE,
  fetchDemoContext,
  isDemoContextReady,
  type DemoContext,
} from './demo-api'
import {
  DEMO_SPACE_ADVANCE_EVENT,
  DEMO_STATE_EVENT,
  disableDemoMode,
  getDemoMode,
  isDemoPort,
  getDemoStepIndex,
  setDemoMode,
  setDemoStepIndex,
  startTimerIfIdle,
} from './demo-mode'
import { DEMO_STEPS, resolveStepRoute, STATIONS, type Station } from './stations'
import { matchStepIndexByLocation } from './step-match'

export type { Station }

/** 契约名：兼容既有单测与外部引用 */
export const DEMO_STATIONS: Station[] = STATIONS

const DEMO_CONSOLE_PATH = '/demo/litigation'
const DEMO_LIVE_PATH = '/demo/live'

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable
}

export function DemoCuebar() {
  const { pathname } = useLocation()
  const [mode, setMode] = useState(getDemoMode)

  useEffect(() => {
    const sync = () => setMode(getDemoMode())
    window.addEventListener(DEMO_STATE_EVENT, sync)
    return () => window.removeEventListener(DEMO_STATE_EVENT, sync)
  }, [])

  // 演示栈的驱动线已收敛成"胶囊一颗 ▶ 播当前页"（6 幕 / actor）。遥控条是 17 步主台的旧入口，
  // 两条一起挂在真页面上时，屏幕左下角一条「1/17」、右下角一条胶囊，观众会看混。
  // ⚠️ 判据是**端口白名单**（`DEMO_STACK_PORTS`）：新开演示栈时忘了把端口加进去，这里就会
  // 放行——2026-12-06 的 5096 上用户看到的就是这条早该消失的提示栏 + 「怎么自己跳进操作播放」，
  // 两件事同一个根因。加端口时同时改 `demo-mode.ts` 的白名单与本文件的守卫测试。
  if (isDemoPort()) return null
  if (mode !== 'step') return null
  if (pathname === DEMO_CONSOLE_PATH || pathname === DEMO_LIVE_PATH) return null
  return <DemoCuebarLive />
}

function DemoCuebarLive() {
  const { pathname, search } = useLocation()
  const [stepIdx, setStepIdx] = useState<number>(() => Math.min(getDemoStepIndex(), DEMO_STEPS.length - 1))
  const [ctx, setCtx] = useState<DemoContext>(DEFAULT_DEMO_CONTEXT)
  // 遥控条的下一步直接跳真页面：取不到上下文时跳过去的是空包，必须在条上就报警
  const [ctxMissing, setCtxMissing] = useState(false)

  // 主持人手动跳页后，遥控条自己认领「这是第几步」：只写步号，不跳转、不改 URL。
  //
  // 锚点取 sessionStorage 里的步号，不取 `stepIdx` state，也不取 ref：
  // · 写进依赖：按空格推进时 state 先变、页面后变，于是会用旧 URL 把刚推进的一步反推回去；
  // · 用 ref 跨过依赖：ref 得在渲染期间赋值，`react-hooks/refs` 直接报错禁止。
  // storage 与 state 始终是同一处写入的（见 navigateToStep），读它就是读当前步号。
  useEffect(() => {
    const anchor = Math.min(getDemoStepIndex(), DEMO_STEPS.length - 1)
    const matched = matchStepIndexByLocation(pathname, search, DEMO_STEPS, anchor)
    if (matched === null || matched === anchor) return
    setStepIdx(matched)
    setDemoStepIndex(matched)
  }, [pathname, search])

  useEffect(() => {
    let alive = true
    void fetchDemoContext().then((data) => {
      if (!alive) return
      if (isDemoContextReady(data)) setCtx(data)
      else setCtxMissing(true)
    })
    return () => {
      alive = false
    }
  }, [])

  const step = DEMO_STEPS[stepIdx] ?? DEMO_STEPS[0]!
  const station = STATIONS.find((s) => s.id === step.stationId)

  const navigateToStep = useCallback(
    (nextIdx: number) => {
      const clamped = Math.max(0, Math.min(DEMO_STEPS.length - 1, nextIdx))
      const target = DEMO_STEPS[clamped]
      if (!target) return
      startTimerIfIdle()
      setStepIdx(clamped)
      setDemoStepIndex(clamped)

      if (target.action === 'goto' && target.routeTemplate) {
        const url = resolveStepRoute(target.routeTemplate, {
          contractId: ctx.contract_id,
          caseId: ctx.case_id,
          packId: ctx.pack_message_id,
          courtSmsId: ctx.court_sms_id,
        })
        if (url !== window.location.pathname + window.location.search) {
          window.location.assign(url)
        }
        return
      }
      // 非 goto（展示帧 / run / 跳板）一律带 step 回到控制台无缝衔接
      window.location.assign(`${DEMO_CONSOLE_PATH}?step=${clamped}`)
    },
    [ctx],
  )

  const move = useCallback((delta: number) => navigateToStep(stepIdx + delta), [navigateToStep, stepIdx])

  useEffect(() => {
    const onSpaceAdvance = () => move(1)
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onSpaceAdvance)
    return () => window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onSpaceAdvance)
  }, [move])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (isTypingTarget(event.target)) return
      if (event.key === 'ArrowRight') {
        event.preventDefault()
        move(1)
      } else if (event.key === 'ArrowLeft') {
        event.preventDefault()
        move(-1)
      } else if (event.key === 'l' || event.key === 'L') {
        event.preventDefault()
        setDemoMode('live')
        window.location.assign(DEMO_LIVE_PATH)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [move])

  const exit = () => {
    disableDemoMode()
    window.location.reload()
  }

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-3 z-[95] flex justify-start px-4 pr-[280px]">
      <div
        role="region"
        aria-label="演示遥控条"
        className="pointer-events-auto flex w-full max-w-[920px] items-center gap-2.5 rounded-[14px] border border-border bg-foreground px-3 py-2 text-background shadow-xl"
      >
        <span className="shrink-0 rounded-full bg-background/15 px-2 py-0.5 font-mono text-[11px] font-semibold tabular-nums">
          {step.stepNo}/{DEMO_STEPS.length}
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="shrink-0 text-[12px] font-semibold">{station?.label ?? '收尾'} · {step.title}</span>
          </div>
          <div className="truncate text-[11.5px] text-background/80">{step.cue}</div>
          {ctxMissing ? (
            <div className="truncate text-[11px] font-medium text-status-yellow">{DEMO_CONTEXT_MISSING_MESSAGE}</div>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => move(-1)}
            disabled={stepIdx === 0}
            aria-label="上一站"
            className="grid size-7 place-items-center rounded-full text-background/75 hover:bg-background/15 hover:text-background disabled:opacity-30"
          >
            <ChevronLeft className="size-4" />
          </button>
          <button
            type="button"
            onClick={() => move(1)}
            disabled={stepIdx >= DEMO_STEPS.length - 1}
            aria-label="下一站"
            className={cn(
              'inline-flex items-center gap-1 rounded-full bg-background px-2.5 py-1 text-[11px] font-semibold text-foreground hover:opacity-90 disabled:opacity-35',
            )}
          >
            下一步
            <ChevronRight className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => window.location.assign(`${DEMO_CONSOLE_PATH}?step=${stepIdx}`)}
            title="回到控制台"
            className="grid size-7 place-items-center rounded-full text-background/75 hover:bg-background/15 hover:text-background"
          >
            <LayoutDashboard className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => {
              setDemoMode('live')
              window.location.assign(DEMO_LIVE_PATH)
            }}
            title="进入 Live 展厅 (L)"
            className="grid size-7 place-items-center rounded-full text-background/75 hover:bg-background/15 hover:text-background"
          >
            <Compass className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={exit}
            className="ml-0.5 flex shrink-0 items-center gap-1 rounded-full bg-background/10 px-2 py-1 text-[11px] font-medium hover:bg-background/20"
          >
            <X className="size-3" />
            退出演示
          </button>
        </div>
      </div>
    </div>
  )
}
