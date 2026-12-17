/**
 * 0 依赖的步骤播放器：按剧本顺序执行，支持**播放**与**引导**两种模式。
 *
 * - 播放：引擎自己移光标、自己点、自己输入；
 * - 引导：引擎只**高亮目标 + 说下一步做什么**，真正的点击/输入由用户完成；
 *   非交互步骤（say / do）仍然自动跑，所以「点完核验按钮 → 真的去查法源」是连着的。
 *
 * 为什么以「步」为原子：每一步都要等真实 DOM（打开文档、等编辑器就绪、等核验回来），
 * 纯时间轴算不出「元素什么时候出现」。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import type { Beat, Scenario, StageActions, Step } from '../types'
import type { CursorsApi } from './cursors'
import { appendChar, centerOf, dispatchClick, focusTarget, prefersReducedMotion, setNativeValue, setText, waitForTarget } from './dom'

export type PlayerStatus = 'idle' | 'playing' | 'paused' | 'done' | 'error'
export type DemoMode = 'auto' | 'guide'

export interface GuideState {
  target: string
  hint: string
  kind: 'click' | 'type'
}

export interface PlayerState {
  status: PlayerStatus
  beatIndex: number
  stepIndex: number
  speed: number
  progress: number
  error: string
}

const DEFAULT_ACTOR = 'zhang' as const

export function useDemoPlayer({
  scenario,
  actions,
  cursors,
  onSay,
  onBeat,
  mode,
}: {
  scenario: Scenario
  actions: StageActions
  cursors: React.RefObject<CursorsApi | null>
  onSay: (text: string, actor?: string) => void
  onBeat?: (beat: Beat, index: number) => void
  mode: DemoMode
}) {
  const [state, setState] = useState<PlayerState>({
    status: 'idle',
    beatIndex: 0,
    stepIndex: 0,
    speed: 1,
    progress: 0,
    error: '',
  })
  const [guide, setGuide] = useState<GuideState | null>(null)
  const runRef = useRef(0)
  const pausedRef = useRef(false)
  const speedRef = useRef(1)
  const skipRef = useRef(false)
  const curRef = useRef({ beat: 0, step: 0 })
  const modeRef = useRef<DemoMode>(mode)
  const lastTarget = useRef('')
  const guideDone = useRef<(() => void) | null>(null)
  const guideFill = useRef<(() => void) | null>(null)
  const actionsRef = useRef(actions)
  const sayRef = useRef(onSay)
  const beatRef = useRef(onBeat)
  useEffect(() => {
    // **不要**在这里把 modeRef 同步回 mode prop：begin() 先 start('guide')、
    // 再等 React 把 mode 状态渲染下来，中间会插进一次带旧 prop 的 effect，
    // 把刚设好的 guide 覆盖回 auto（真机踩过：引导模式第一屏就自己点下去了）。
    actionsRef.current = actions
    sayRef.current = onSay
    beatRef.current = onBeat
  }, [actions, onSay, onBeat])

  // 卸载即停：不然上一轮（或上一页）的循环会在后台继续点，测试里两个 demo
  // 同时驱动同一份 DOM，日志和结果全串。
  useEffect(() => {
    return () => {
      runRef.current += 1
      pausedRef.current = true
      guideDone.current?.()
    }
  }, [])

  const sleep = useCallback((ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms / speedRef.current)), [])

  const gate = useCallback(async (run: number) => {
    while (pausedRef.current && run === runRef.current) {
      await new Promise((r) => window.setTimeout(r, 80))
    }
  }, [])

  /** 引导模式：等用户真的点了目标（或点了「帮我填」/「跳过」） */
  const waitForUser = useCallback((g: GuideState, el: HTMLElement, expectText?: string) => {
    return new Promise<void>((resolve) => {
      setGuide(g)
      let timer = 0
      let settled = false
      const finish = () => {
        if (settled) return
        settled = true
        document.removeEventListener('click', onClick, true)
        if (timer) window.clearInterval(timer)
        guideDone.current = null
        guideFill.current = null
        setGuide(null)
        resolve()
      }
      const onClick = (e: MouseEvent) => {
        if (el === e.target || el.contains(e.target as Node)) finish()
      }
      if (g.kind === 'click') {
        document.addEventListener('click', onClick, true)
        // 兜底：用户提前把这一步做掉了（按钮已禁用/目标已消失），不要卡在引导上
        timer = window.setInterval(() => {
          const gone = !el.isConnected
          const disabled = (el as HTMLButtonElement).disabled === true
          if (gone || disabled) finish()
        }, 500)
      } else {
        timer = window.setInterval(() => {
          const value = el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement ? el.value : (el.textContent ?? '')
          if (value.trim().length >= Math.min(6, expectText?.length ?? 6)) finish()
        }, 200)
      }
      guideDone.current = finish
      guideFill.current = expectText
        ? () => {
            if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) setNativeValue(el, expectText)
            else el.textContent = expectText
            finish()
          }
        : null
    })
  }, [])

  const exec = useCallback(
    async (step: Step, run: number) => {
      if (run !== runRef.current) return
      const guiding = modeRef.current === 'guide'
      switch (step.do) {
        case 'move': {
          lastTarget.current = step.to
          const el = await waitForTarget(step.to)
          const p = centerOf(el)
          await cursors.current?.move(step.actor ?? DEFAULT_ACTOR, p.x, p.y, step.ms ?? 520)
          return
        }
        case 'click': {
          const targetId = step.to || lastTarget.current
          if (!targetId) throw new Error('click 步骤缺少目标')
          lastTarget.current = targetId
          const el = await waitForTarget(targetId)
          const p = centerOf(el)
          await cursors.current?.move(step.actor ?? DEFAULT_ACTOR, p.x, p.y, 420)
          if (guiding) {
            const label = (el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent || '')
              .trim()
              .replace(/\s+/g, ' ')
              .slice(0, 18)
            await waitForUser(
              { target: targetId, kind: 'click', hint: label ? `请点击「${label}」` : '请点击高亮区域' },
              el,
            )
            return
          }
          await cursors.current?.press(step.actor ?? DEFAULT_ACTOR)
          dispatchClick(el)
          await sleep(140)
          return
        }
        case 'type': {
          const el = await waitForTarget(step.to)
          focusTarget(el)
          if (guiding) {
            await waitForUser({ target: step.to, kind: 'type', hint: `请在这里输入：${step.text}` }, el, step.text)
            return
          }
          if (prefersReducedMotion()) {
            setText(el, step.text)
            return
          }
          cursors.current?.setTyping(step.actor ?? DEFAULT_ACTOR, true)
          const per = 1000 / (step.cps ?? 18)
          for (const ch of step.text) {
            if (run !== runRef.current) break
            await gate(run)
            appendChar(el, ch)
            await sleep(per)
          }
          cursors.current?.setTyping(step.actor ?? DEFAULT_ACTOR, false)
          return
        }
        case 'wait':
          // 引导模式下不替用户「等」：下一步的高亮应该马上出现
          if (!guiding) await sleep(step.ms)
          return
        case 'say':
          sayRef.current(step.text, step.actor)
          await sleep(260)
          return
        case 'do': {
          const fn = actionsRef.current[step.action]
          if (!fn) throw new Error(`演示动作未注册：${step.action}`)
          await fn()
          return
        }
        default:
          return
      }
    },
    [cursors, gate, sleep, waitForUser],
  )

  const loop = useCallback(
    async (run: number) => {
      try {
        for (let b = 0; b < scenario.beats.length; b += 1) {
          if (run !== runRef.current) return
          const beat = scenario.beats[b]
          if (!beat) continue
          curRef.current = { beat: b, step: 0 }
          setState((s) => ({ ...s, beatIndex: b, progress: progressValue(scenario, b, 0) }))
          beatRef.current?.(beat, b)
          for (let s = 0; s < beat.steps.length; s += 1) {
            if (run !== runRef.current) return
            if (skipRef.current) break
            await gate(run)
            if (skipRef.current) break
            curRef.current = { beat: b, step: s }
            setState((st) => ({ ...st, stepIndex: s, progress: progressValue(scenario, b, s) }))
            const step = beat.steps[s]
            if (!step) continue
            await exec(step, run)
          }
          skipRef.current = false
        }
        if (run === runRef.current) setState((s) => ({ ...s, status: 'done', progress: 1 }))
      } catch (err) {
        if (run !== runRef.current) return
        pausedRef.current = true
        setState((s) => ({ ...s, status: 'error', error: err instanceof Error ? err.message : String(err) }))
      }
    },
    [exec, gate, scenario],
  )

  const start = useCallback(
    (nextMode: DemoMode = mode) => {
      modeRef.current = nextMode
      runRef.current += 1
      const run = runRef.current
      pausedRef.current = false
      skipRef.current = false
      curRef.current = { beat: 0, step: 0 }
      setState({ status: 'playing', beatIndex: 0, stepIndex: 0, speed: speedRef.current, progress: 0, error: '' })
      void loop(run)
    },
    [loop, mode],
  )

  const pause = useCallback(() => {
    pausedRef.current = true
    setState((s) => (s.status === 'playing' ? { ...s, status: 'paused' } : s))
  }, [])

  const resume = useCallback(() => {
    pausedRef.current = false
    setState((s) => (s.status === 'paused' ? { ...s, status: 'playing' } : s))
  }, [])

  const toggle = useCallback(() => {
    if (state.status === 'error') {
      start()
      return
    }
    if (pausedRef.current) resume()
    else pause()
  }, [pause, resume, start, state.status])

  const setSpeed = useCallback((v: number) => {
    speedRef.current = v
    setState((s) => ({ ...s, speed: v }))
  }, [])

  const skipBeat = useCallback(() => {
    if (state.status !== 'playing' && state.status !== 'paused') return
    skipRef.current = true
    pausedRef.current = false
    setState((s) => ({ ...s, status: 'playing' }))
  }, [state.status])

  const stop = useCallback(() => {
    runRef.current += 1
    pausedRef.current = false
    guideDone.current?.()
    setGuide(null)
    setState((s) => ({ ...s, status: 'idle', progress: 0, error: '' }))
  }, [])

  const guideSkip = useCallback(() => guideDone.current?.(), [])
  const guideFillNow = useCallback(() => guideFill.current?.(), [])

  return { state, guide, start, pause, resume, toggle, setSpeed, skipBeat, stop, progress: state.progress, guideSkip, guideFillNow }
}

function progressValue(scenario: Scenario, beat: number, step: number): number {
  const total = scenario.beats.reduce((n, b) => n + b.steps.length, 0)
  if (!total) return 0
  const before = scenario.beats.slice(0, beat).reduce((n, b) => n + b.steps.length, 0)
  return (before + step) / total
}
