/**
 * 0 依赖的步骤播放器：按剧本顺序执行，支持暂停 / 倍速 / 跳过本幕 / 中途接管。
 *
 * 为什么不做成纯时间轴：每一步都要等真实 DOM（打开文档、等编辑器就绪、等核验回来），
 * 时间轴算不出「元素什么时候出现」。所以以「步」为原子，进度按已完成步数算。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import type { Beat, Scenario, StageActions, Step } from '../types'
import type { CursorsApi } from './cursors'
import { appendChar, centerOf, dispatchClick, focusTarget, targetElement } from './dom'

export type PlayerStatus = 'idle' | 'playing' | 'paused' | 'done' | 'error'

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
}: {
  scenario: Scenario
  actions: StageActions
  cursors: React.RefObject<CursorsApi | null>
  onSay: (text: string, actor?: string) => void
  onBeat?: (beat: Beat, index: number) => void
}) {
  const [state, setState] = useState<PlayerState>({
    status: 'idle',
    beatIndex: 0,
    stepIndex: 0,
    speed: 1,
    progress: 0,
    error: '',
  })
  const runRef = useRef(0)
  const pausedRef = useRef(false)
  const speedRef = useRef(1)
  const skipRef = useRef(false)
  const curRef = useRef({ beat: 0, step: 0 })
  const actionsRef = useRef(actions)
  const sayRef = useRef(onSay)
  const beatRef = useRef(onBeat)
  useEffect(() => {
    actionsRef.current = actions
    sayRef.current = onSay
    beatRef.current = onBeat
  }, [actions, onSay, onBeat])

  const total = scenario.beats.reduce((n, b) => n + b.steps.length, 0)
  const completed = scenario.beats.slice(0, curRef.current.beat).reduce((n, b) => n + b.steps.length, 0)
  const progress = total ? (completed + curRef.current.step) / total : 0

  const sleep = useCallback((ms: number, run: number) => {
    return new Promise<void>((resolve) => {
      const wait = Math.max(0, ms / speedRef.current)
      window.setTimeout(() => {
        if (run === runRef.current) resolve()
        else resolve()
      }, wait)
    })
  }, [])

  const gate = useCallback(async (run: number) => {
    while (pausedRef.current && run === runRef.current) {
      await new Promise((r) => window.setTimeout(r, 80))
    }
  }, [])

  const exec = useCallback(
    async (step: Step, run: number) => {
      if (run !== runRef.current) return
      switch (step.do) {
        case 'move': {
          const el = targetElement(step.to)
          const p = centerOf(el)
          await cursors.current?.move(step.actor ?? DEFAULT_ACTOR, p.x, p.y, step.ms ?? 520)
          return
        }
        case 'click': {
          const el = step.to ? targetElement(step.to) : null
          if (el) {
            const p = centerOf(el)
            await cursors.current?.move(step.actor ?? DEFAULT_ACTOR, p.x, p.y, 420)
          }
          await cursors.current?.press(step.actor ?? DEFAULT_ACTOR)
          if (el) dispatchClick(el)
          await sleep(140, run)
          return
        }
        case 'type': {
          const el = targetElement(step.to)
          focusTarget(el)
          cursors.current?.setTyping(step.actor ?? DEFAULT_ACTOR, true)
          const per = 1000 / (step.cps ?? 18)
          for (const ch of step.text) {
            if (run !== runRef.current) break
            await gate(run)
            appendChar(el, ch)
            await sleep(per, run)
          }
          cursors.current?.setTyping(step.actor ?? DEFAULT_ACTOR, false)
          return
        }
        case 'wait':
          await sleep(step.ms, run)
          return
        case 'say':
          sayRef.current(step.text, step.actor)
          await sleep(260, run)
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
    [cursors, gate, sleep],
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

  const start = useCallback(() => {
    runRef.current += 1
    const run = runRef.current
    pausedRef.current = false
    skipRef.current = false
    curRef.current = { beat: 0, step: 0 }
    setState({ status: 'playing', beatIndex: 0, stepIndex: 0, speed: speedRef.current, progress: 0, error: '' })
    void loop(run)
  }, [loop])

  const pause = useCallback(() => {
    pausedRef.current = true
    setState((s) => (s.status === 'playing' ? { ...s, status: 'paused' } : s))
  }, [])

  const resume = useCallback(() => {
    pausedRef.current = false
    setState((s) => (s.status === 'paused' ? { ...s, status: 'playing' } : s))
  }, [])

  const toggle = useCallback(() => {
    if (pausedRef.current) resume()
    else pause()
  }, [pause, resume])

  const setSpeed = useCallback((v: number) => {
    speedRef.current = v
    setState((s) => ({ ...s, speed: v }))
  }, [])

  const skipBeat = useCallback(() => {
    skipRef.current = true
    pausedRef.current = false
    setState((s) => ({ ...s, status: 'playing' }))
  }, [])

  const stop = useCallback(() => {
    runRef.current += 1
    pausedRef.current = false
    setState((s) => ({ ...s, status: 'idle', progress: 0, error: '' }))
  }, [])

  return { state, start, pause, resume, toggle, setSpeed, skipBeat, stop, progress }
}

function progressValue(scenario: Scenario, beat: number, step: number): number {
  const total = scenario.beats.reduce((n, b) => n + b.steps.length, 0)
  if (!total) return 0
  const before = scenario.beats.slice(0, beat).reduce((n, b) => n + b.steps.length, 0)
  return (before + step) / total
}
