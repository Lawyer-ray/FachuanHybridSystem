/**
 * 全局演示遥控条：盖在真页面底部的「站表 + 讲稿 + 计时 + 切站 + 退出」。
 *
 * 边界：它不演内容，只报站。屏幕上的内容是**真页面**（真路由、真组件、真数据），切站一律
 * `window.location.assign(path)` 整页跳真路由，不做 SPA 内跳、不给页面塞演示态；`path` 为
 * null 的站（首页新建项目弹窗、时间跳板）只切当前站，不触发跳转。
 *
 * 站表不在这里：`./stations` 是全场唯一节奏来源（10 站的讲稿、预算、真路由），本文件只
 * re-export 一个 `DEMO_STATIONS` 别名给外部用。为什么不另立一份：两份站表必然漂移，而且
 * 这条和控制台页必须讲同一套词。
 *
 * 控制台路由（/demo/litigation）不出条：那一页自带站导航与计时，两条导航同时在场会打架；
 * 更要紧的是左右键会把控制台窗口本身 assign 到真路由，控制台的进度就丢了。
 *
 * 当前站与已用时间落在 sessionStorage：跳站整页刷新、组件每次重挂载，不落盘就会每跳一站
 * 回到第一站、计时归零；进度键与 demo-mode 同命名空间但互不管辖，退出时本文件自己抹掉。
 * 讲稿只上屏不朗读（人在讲，字幕会让观众读字幕）；样式只用设计令牌及其透明度修饰，不写 hex。
 */

import { useCallback, useEffect, useState } from 'react'
import { useLocation } from 'react-router'

import { ChevronLeft, ChevronRight, X } from 'lucide-react'

import { cn } from '@/lib/utils'

import { disableDemoMode, isDemoMode } from './demo-mode'
import { STATIONS, TOTAL_SECONDS, type Station } from './stations'

export type { Station }

/** 契约名：遥控条对外的站表入口；数据单源在 `./stations` 的 STATIONS，这里只是别名 */
export const DEMO_STATIONS: Station[] = STATIONS

/** 控制台路由（与 ROUTES.demoLitigation 同值；本文件按 import 白名单不引 @/app/paths） */
const DEMO_CONSOLE_PATH = '/demo/litigation'

/** 进度存储键：与 demo-mode 的 `fachuan.demo` 同一命名空间，但各管各的 */
const STATION_KEY = 'fachuan.demo.station'
const ELAPSED_KEY = 'fachuan.demo.elapsed'

function mmss(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

function dotClass(current: number, dot: number): string {
  if (dot === current) return 'bg-background'
  return dot < current ? 'bg-background/50' : 'bg-background/20'
}

function readProgress(key: string): string | null {
  if (typeof window === 'undefined') return null
  try {
    return window.sessionStorage.getItem(key)
  } catch {
    return null
  }
}

function writeProgress(key: string, value: string): void {
  try {
    window.sessionStorage.setItem(key, value)
  } catch {
    // 隐私模式写不进去：本次演示照常，只是跳站后回到第一站
  }
}

function dropProgress(key: string): void {
  try {
    window.sessionStorage.removeItem(key)
  } catch {
    // 删不掉不阻断退出：开关已被 disableDemoMode 清掉，条本来就渲染不出来
  }
}

/** 首帧恢复上一次落盘的站；找不到（或换了站表）就从第一站起 */
function initialStationIndex(): number {
  const found = STATIONS.findIndex((station) => station.id === readProgress(STATION_KEY))
  return found >= 0 ? found : 0
}

function initialElapsed(): number {
  const raw = readProgress(ELAPSED_KEY)
  const parsed = raw ? Number.parseInt(raw, 10) : 0
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
}

/** 输入框内不劫持左右键（主持人可能在页内表单里打字） */
function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable
}

export function DemoCuebar() {
  const { pathname } = useLocation()
  // 非演示会话整条不渲染：带钩子的实现全部下沉到 DemoCuebarLive，这类连计时器都不起
  if (!isDemoMode()) return null
  // 控制台页不进遥控条：见文件头「控制台路由不出条」
  if (pathname === DEMO_CONSOLE_PATH) return null
  return <DemoCuebarLive />
}

function DemoCuebarLive() {
  const [index, setIndex] = useState(initialStationIndex)
  const [elapsed, setElapsed] = useState(initialElapsed)
  const station = STATIONS[index] ?? STATIONS[0]!
  const overBudget = elapsed > TOTAL_SECONDS

  // 计时：每秒 +1；超预算只改颜色，不停表（主持人要看超了多少）
  useEffect(() => {
    const timer = window.setInterval(() => setElapsed((used) => used + 1), 1000)
    return () => window.clearInterval(timer)
  }, [])

  // 已用时间每秒落一次盘：跳站是整页刷新，只有写进 sessionStorage 才能跨站连续
  useEffect(() => {
    writeProgress(ELAPSED_KEY, String(elapsed))
  }, [elapsed])

  const goTo = useCallback((next: number) => {
    const target = STATIONS[next]
    if (!target) return
    setIndex(next)
    writeProgress(STATION_KEY, target.id)
    // 已经站在那个真页面上就不再 assign：/projects/1 一站一页共用，重复刷新会清掉页内状态
    if (target.path && target.path !== window.location.pathname) window.location.assign(target.path)
  }, [])

  const step = useCallback((delta: number) => goTo(index + delta), [goTo, index])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
      if (isTypingTarget(event.target)) return
      event.preventDefault()
      step(event.key === 'ArrowRight' ? 1 : -1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [step])

  const exit = () => {
    disableDemoMode()
    dropProgress(STATION_KEY)
    dropProgress(ELAPSED_KEY)
    window.location.reload()
  }

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-0 z-[95] flex justify-center px-4 pb-3">
      <div
        role="region"
        aria-label="演示遥控条"
        className="pointer-events-auto flex w-[min(1180px,96vw)] items-center gap-3 rounded-[14px] border border-border bg-foreground px-3 py-2 text-background shadow-xl"
      >
        {/* 站小圆点：有 path 的站点了走真路由；时间跳板/新建项目点了只切当前站 */}
        <div className="flex shrink-0 items-center">
          {STATIONS.map((item, i) => (
            <button
              key={item.id}
              type="button"
              onClick={() => goTo(i)}
              title={`${item.label} · ${item.seconds}s${item.kind === 'skip' ? ' · 时间跳板' : ''}`}
              aria-label={`跳到 ${item.label}`}
              aria-current={i === index ? 'step' : undefined}
              className="grid size-4 place-items-center rounded-full hover:bg-background/10"
            >
              <span className={cn('size-2 rounded-full transition-colors', dotClass(index, i))} />
            </button>
          ))}
        </div>

        <div className="h-7 w-px shrink-0 bg-background/15" />

        {/* 当前站：名字 + 一句说演什么 + 一句要讲的话 */}
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="shrink-0 text-[12px] font-semibold">{station.label}</span>
            <span className="truncate text-[11px] text-background/55">{station.caption}</span>
          </div>
          <div className="truncate text-[12.5px] text-background/85">{station.cue}</div>
        </div>

        {/* 计时：已用 / 预算，超了变黄但不停表 */}
        <div className="shrink-0 text-right">
          <div className={cn('text-[13px] font-semibold tabular-nums', overBudget && 'text-status-yellow')}>
            {mmss(elapsed)}
            <span className="text-[10.5px] font-normal text-background/45"> / {mmss(TOTAL_SECONDS)}</span>
          </div>
          <div className={cn('text-[10px]', overBudget ? 'text-status-yellow' : 'text-background/40')}>
            {overBudget ? '已超预算 · 建议跳站' : '讲解预算'}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => step(-1)}
            disabled={index === 0}
            aria-label="上一站"
            className="grid size-7 place-items-center rounded-full text-background/70 hover:bg-background/10 hover:text-background disabled:opacity-30"
          >
            <ChevronLeft className="size-4" />
          </button>
          <button
            type="button"
            onClick={() => step(1)}
            disabled={index === STATIONS.length - 1}
            aria-label="下一站"
            className="grid size-7 place-items-center rounded-full text-background/70 hover:bg-background/10 hover:text-background disabled:opacity-30"
          >
            <ChevronRight className="size-4" />
          </button>
        </div>

        <button
          type="button"
          onClick={exit}
          className="flex shrink-0 items-center gap-1 rounded-full bg-background/10 px-2.5 py-1 text-[11px] font-medium hover:bg-background/20"
        >
          <X className="size-3" />
          退出演示
        </button>
      </div>
    </div>
  )
}
