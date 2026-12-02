/**
 * 全局 4 分 50 秒悬浮倒计时（固定右下角，所有页面默认出现，支持一键隐藏与空格模式）。
 *
 * 行为契约：
 * 1. 默认可见，未启动时停在 `04:55`（295s）；
 * 2. 任意鼠标首次点击（capture 阶段 `pointerdown`，排除倒计时自身控制按钮）自动开始倒计时；
 * 3. 开启「空格模式」（默认开启）时，敲击 `Space`（输入框外）等同于一次点击：
 *    - 倒计时未启动则立即启动；
 *    - 若处于演示 step 模式，派发 `DEMO_SPACE_ADVANCE_EVENT` 推进到下一步；
 *    - 否则若存在标记 `[data-demo-space-target]` 或当前焦点按钮，触发点击；
 *    - 输入框里**正在打字**（聚焦后改过内容）时空格归输入框；只是被自动聚焦、
 *      还没改过内容的输入框仍然推进演示（见 `isUntouchedEditable` 的原因说明）；
 * 4. 倒计时起点落 `localStorage`，跨静态页（intro/open-source）、控制台、真页面与多标签页无缝续接；
 * 5. live 模式下收起态兼作「回演示台」小圆点，不干扰业务页面视觉。
 */

import { isDemoStack } from './demo-mode'
import { useEffect, useState } from 'react'

import { Eye, EyeOff, Keyboard, RotateCcw, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import { DemoPaceSwitch } from './DemoPaceSwitch'
import { isInsidePaceSwitch } from './demo-pace-keys'

import {
  DEMO_COUNTDOWN_SECONDS,
  DEMO_STATE_EVENT,
  dispatchDemoSpaceAdvance,
  getDemoMode,
  getTimerStartedAt,
  isSpaceModeEnabled,
  isTimerHidden,
  resetTimer,
  setDemoMode,
  setSpaceModeEnabled,
  setTimerHidden,
  startTimerIfIdle,
  type DemoMode,
} from './demo-mode'

function formatCountdown(remainingSeconds: number): string {
  const negative = remainingSeconds < 0
  const abs = Math.abs(remainingSeconds)
  const mins = Math.floor(abs / 60)
  const secs = abs % 60
  const body = `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
  return negative ? `-${body}` : body
}

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
}

function isInsideTimerControls(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && target.closest('[data-demo-timer-root="1"]') !== null
}

/** 聚焦时的内容快照挂在元素上，用于判断「聚焦之后到底有没有被改过」。 */
const NATIVE_SPACE_INPUT_TYPES = new Set(['checkbox', 'radio', 'button', 'submit', 'reset', 'file', 'range'])

function stampBaseline(el: HTMLElement): void {
  const editableValue = el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' ? (el as HTMLInputElement).value : el.textContent
  el.dataset.demoSpaceBaseline = editableValue ?? ''
}

/**
 * 判断「这个输入框只是被自动聚焦，主持人还没碰过」。
 *
 * 为什么不能只判 `isEditableElement` 就 return：
 * - 第 2 步的真实新建项目弹窗会自动聚焦案由输入框，此时按空格**完全没有反应**——
 *   现场主持人只会以为键盘坏了，这是最难救的那种事故（2026-12-01 实跑复现）。
 * - 反过来，无脑抢空格会让「正在输入」的人打不出空格。所以判据不是「是否聚焦」，
 *   而是「聚焦之后有没有改过内容」：改过就归输入框，没改过就推进演示。
 *
 * 边界：
 * - `SELECT` 永远不抢（空格在那里是展开下拉，语义固定）；
 * - 只在演示 step/auto 模式下生效（见调用处），日常使用完全保持旧行为；
 * - 首次聚焦若没来得及打快照（元素在监听器挂载前就聚焦了），按「没改过」处理，
 *   因为 keydown 早于 input —— 此刻内容必然还是聚焦时的原样。
 */
function isUntouchedEditable(el: HTMLElement): boolean {
  if (el.tagName === 'SELECT') return false
  // 这些控件的空格是它自己的语义（勾选/单选/按下去），抢了就是改操作、不是推演示
  if (el instanceof HTMLInputElement && NATIVE_SPACE_INPUT_TYPES.has(el.type)) return false
  const current =
    el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' ? (el as HTMLInputElement).value : el.isContentEditable ? (el.textContent ?? '') : null
  if (current === null) return false
  const baseline = el.dataset.demoSpaceBaseline
  if (baseline === undefined) {
    stampBaseline(el)
    return true
  }
  return baseline === current
}

function triggerSpaceClickFallback(): void {
  const marked = document.querySelector<HTMLElement>('[data-demo-space-target="1"]')
  if (marked) {
    marked.click()
    return
  }
  const active = document.activeElement
  if (active instanceof HTMLElement && !isEditableElement(active) && !isInsideTimerControls(active)) {
    if (active.tagName === 'BUTTON' || active.tagName === 'A') {
      active.click()
    }
  }
}

/** 三档的顺序按「观众感知」从慢到快排，不跟存储枚举的顺序走 */
export function DemoCountdownOverlay() {
  const [startedAt, setStartedAt] = useState<number | null>(getTimerStartedAt)
  const [hidden, setHidden] = useState<boolean>(isTimerHidden)
  const [spaceMode, setSpaceMode] = useState<boolean>(isSpaceModeEnabled)
  const [mode, setMode] = useState<DemoMode>(getDemoMode)
  const [nowMs, setNowMs] = useState<number>(() => Date.now())

  // 同步跨组件 / 跨标签页状态
  useEffect(() => {
    const sync = () => {
      setStartedAt(getTimerStartedAt())
      setHidden(isTimerHidden())
      setSpaceMode(isSpaceModeEnabled())
      setMode(getDemoMode())
      setNowMs(Date.now())
    }
    window.addEventListener(DEMO_STATE_EVENT, sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener(DEMO_STATE_EVENT, sync)
      window.removeEventListener('storage', sync)
    }
  }, [])

  // 每 250ms 刷新显示，防止跨秒跳帧
  useEffect(() => {
    if (startedAt === null) return
    const timer = window.setInterval(() => setNowMs(Date.now()), 250)
    return () => window.clearInterval(timer)
  }, [startedAt])

  // 首次鼠标点击自动启动 4:55 倒计时
  useEffect(() => {
    if (startedAt !== null) return
    const onPointerDown = (event: PointerEvent) => {
      if (event.button !== 0 && event.pointerType === 'mouse') return
      if (isInsideTimerControls(event.target)) return
      const ts = startTimerIfIdle(Date.now())
      setStartedAt(ts)
      setNowMs(ts)
    }
    window.addEventListener('pointerdown', onPointerDown, true)
    return () => window.removeEventListener('pointerdown', onPointerDown, true)
  }, [startedAt])

  // 回车 = 现场唯一要记的键：**第一次回车开倒计时，之后每次回车推进一幕**。
  //
  // 为什么只在这一处实现：控制台与遥控条都监听 `DEMO_SPACE_ADVANCE_EVENT`，
  // 在它们各自那里再挂一次 Enter 会变成「一次回车走两步」。这里统一派发，
  // 谁挂在页面上谁响应。
  //
  // 为什么 `preventDefault()`：回车在焦点按钮上会触发那个按钮（"创建项目"/"确认日期"…），
  // 现场只想让回车推进演示，不想顺手点到别的动作。
  // 例外：输入框里的回车归输入框（正在填案由/备注时不能被抢）。
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Enter' || event.metaKey || event.ctrlKey || event.altKey || event.repeat) return
      if (isInsidePaceSwitch(event.target)) return
      // 输入框里的回车归输入框——但「被弹窗自动聚焦、还没打字」的空框例外：
      // 第 2 幕新建项目、第 4 幕 OA 机器人面板都会自动聚焦输入框，不放开的话
      // 回车在那两幕就"没反应"（实测卡在 step 3）。判据与空格那条同源。
      if (isEditableElement(event.target)) {
        if (!(event.target instanceof HTMLElement) || !isUntouchedEditable(event.target)) return
      }
      event.preventDefault()

      if (getTimerStartedAt() === null) {
        const ts = startTimerIfIdle(Date.now())
        setStartedAt(ts)
        setNowMs(ts)
        return
      }

      const currentMode = getDemoMode()
      if (currentMode === 'step' || currentMode === 'auto') {
        dispatchDemoSpaceAdvance()
      } else {
        triggerSpaceClickFallback()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  // 空格模式：敲空格等同鼠标点击（首次启动倒计时 + 推进下一步或点击主目标）
  useEffect(() => {
    if (!spaceMode) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.code !== 'Space' && event.key !== ' ') return
      if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return
      // 焦点在「演示速度」旋钮上：这一下空格是确认档位，不能再顺手推进一步
      if (isInsidePaceSwitch(event.target)) return

      const currentMode = getDemoMode()
      const demoAdvancing = currentMode === 'step' || currentMode === 'auto'
      if (isEditableElement(event.target)) {
        // 非演示态：输入框里的空格永远归输入框（与旧行为一致）
        if (!demoAdvancing) return
        // 演示态：只有「真在打字」的输入框才让出空格，自动聚焦的空框照样推进
        if (!(event.target instanceof HTMLElement) || !isUntouchedEditable(event.target)) return
      }
      event.preventDefault()

      if (getTimerStartedAt() === null) {
        const ts = startTimerIfIdle(Date.now())
        setStartedAt(ts)
        setNowMs(ts)
      }

      if (demoAdvancing) {
        dispatchDemoSpaceAdvance()
      } else {
        triggerSpaceClickFallback()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [spaceMode])

  // 记住每个输入框「刚聚焦时」的内容，空格判据全靠它（capture：焦点事件不冒泡到 window 的冒泡阶段）
  useEffect(() => {
    const onFocusIn = (event: FocusEvent) => {
      const target = event.target
      if (target instanceof HTMLElement && isEditableElement(target)) stampBaseline(target)
    }
    window.addEventListener('focusin', onFocusIn, true)
    return () => window.removeEventListener('focusin', onFocusIn, true)
  }, [])

  const elapsedSeconds = startedAt === null ? 0 : Math.floor((nowMs - startedAt) / 1000)
  // 演示栈（5095/5092）上右下角只留**一簇**控件：倒计时数字由 ActsCapsule 画。
  // 本组件仍然挂载并跑完所有 hooks（空格推进、首次交互启动都靠它），自己那条不再画数字，
  // 只保留速度旋钮（见 `DemoPaceSwitch`）。
  const mergedIntoActor = isDemoStack()

  const remaining = DEMO_COUNTDOWN_SECONDS - elapsedSeconds
  const warn = remaining <= 30 && remaining > 10
  const urgent = remaining <= 10

  const handleToggleHidden = () => {
    const next = !hidden
    setTimerHidden(next)
    setHidden(next)
  }

  const handleToggleSpace = () => {
    const next = !spaceMode
    setSpaceModeEnabled(next)
    setSpaceMode(next)
  }

  const handleReset = () => {
    resetTimer()
    setStartedAt(null)
    setNowMs(Date.now())
  }

  const handleBackToStep = () => {
    setDemoMode('step')
    window.location.assign('/demo/litigation')
  }

  if (hidden) {
    return (
      <div
        data-demo-timer-root="1"
        className="fixed right-3 bottom-3 z-[110] flex items-center gap-1.5"
      >
        {mode === 'live' ? (
          <button
            type="button"
            onClick={handleBackToStep}
            title="回到 17 步演示台"
            aria-label="回到 17 步演示台"
            className="grid size-6 place-items-center rounded-full border border-border bg-foreground/80 text-[10px] font-semibold text-background shadow-md backdrop-blur hover:bg-foreground"
          >
            演
          </button>
        ) : null}
        <button
          type="button"
          onClick={handleToggleHidden}
          title="显示 4:55 倒计时"
          aria-label="显示 4:55 倒计时"
          className={cn(
            'inline-flex items-center gap-1 rounded-full border border-border px-2 py-1 font-mono text-[11px] font-semibold tabular-nums shadow-md backdrop-blur transition-colors',
            urgent
              ? 'bg-status-red text-white'
              : warn
                ? 'bg-status-yellow text-foreground'
                : 'bg-background/90 text-foreground hover:bg-background',
          )}
        >
          <Eye className="size-3" />
          <span>{formatCountdown(remaining)}</span>
        </button>
        {/* 倒计时收起了，速度旋钮仍要留着：现场讲快讲慢是另一件事 */}
        {mergedIntoActor ? <DemoPaceSwitch /> : null}
      </div>
    )
  }

  if (mergedIntoActor) {
    // 演示栈上数字已并进胶囊，这里只剩贴着胶囊下方的速度旋钮；
    // 外层仍挂 `data-demo-timer-root`，让点击旋钮不被当成「首次交互」去启动 4:55。
    return (
      <div data-demo-timer-root="1" className="fixed right-4 bottom-4 z-[110] flex items-center gap-1.5">
        <DemoPaceSwitch />
      </div>
    )
  }

  return (
    <div
      data-demo-timer-root="1"
      role="region"
      aria-label="演示倒计时"
      className={cn(
        'fixed right-4 bottom-4 z-[110] flex items-center gap-2 rounded-full border px-3 py-1.5 shadow-xl backdrop-blur transition-colors',
        urgent
          ? 'border-status-red bg-status-red text-white'
          : warn
            ? 'border-status-yellow bg-status-yellow-bg text-foreground'
            : 'border-border bg-foreground/95 text-background',
      )}
    >
      <Timer className={cn('size-3.5 shrink-0', startedAt !== null && !urgent && 'animate-pulse')} />
      <span className="font-mono text-[15px] font-bold tracking-tight tabular-nums">
        {formatCountdown(remaining)}
      </span>
      <span
        className={cn(
          'text-[10px]',
          urgent ? 'text-white/85' : warn ? 'text-foreground/70' : 'text-background/55',
        )}
      >
        {startedAt === null ? '按回车开始' : remaining < 0 ? '已超时' : '倒计时'}
      </span>

      <button
        type="button"
        onClick={handleToggleSpace}
        title={spaceMode ? '按回车：第一次开倒计时，之后每次回车推进一幕（空格为备用）' : '按回车推进演示'}
        aria-pressed={spaceMode}
        className={cn(
          'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium transition-colors',
          spaceMode
            ? urgent
              ? 'bg-white/20 text-white'
              : warn
                ? 'bg-foreground text-background'
                : 'bg-background/20 text-background'
            : 'opacity-45 hover:opacity-80',
        )}
      >
        <Keyboard className="size-3" />
        <span>空格</span>
      </button>

      {mode === 'live' ? (
        <button
          type="button"
          onClick={handleBackToStep}
          className={cn(
            'rounded-full px-2 py-0.5 text-[10px] font-medium transition-colors',
            urgent ? 'bg-white/20 text-white' : warn ? 'bg-foreground/15 text-foreground' : 'bg-background/15 text-background hover:bg-background/25',
          )}
        >
          回演示
        </button>
      ) : null}

      <button
        type="button"
        onClick={handleReset}
        title="重置 4:55 倒计时"
        aria-label="重置倒计时"
        className="grid size-6 place-items-center rounded-full opacity-75 hover:bg-white/15 hover:opacity-100"
      >
        <RotateCcw className="size-3" />
      </button>

      <button
        type="button"
        onClick={handleToggleHidden}
        title="隐藏倒计时"
        aria-label="隐藏倒计时"
        className="grid size-6 place-items-center rounded-full opacity-75 hover:bg-white/15 hover:opacity-100"
      >
        <EyeOff className="size-3" />
      </button>
    </div>
  )
}
