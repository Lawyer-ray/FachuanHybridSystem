/**
 * 一幕一个按钮的播放器：按一下 → 跳路由 → 光标飞过去 → 点/打字/等 → 停住等你讲完。
 *
 * ## 三条硬语义（现场全靠它们不慌）
 *
 * 1. **按了必进下一幕**：不管当前在跑、在暂停、还是刚被你手动点乱，`next()` 都先作废
 *    当前这一轮（令牌失效），再从头播下一幕。不做「继续 / 重播」的歧义选择。
 * 2. **真鼠标随时接管**：监听 `pointermove`（位移 > 40px）与 `pointerdown` → 就地暂停，
 *    胶囊显示「已暂停·你接管」。脚本自己的点击走 `element.click()`，**不会触发
 *    pointerdown**，所以不会被自己误判成「用户动了」。
 * 3. **找不到目标只跳过、不卡死**：页面结构会变，某一拍找不到元素就记一条 note 继续下一拍。
 *    演示宁可少演一下，也不能停在半路等人按 F5。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'

import { getAccessToken } from '@/lib/token'

import { fetchDemoContext, runDemoActionWithFallback } from '../demo-api'
import { DEMO_ACT_GOTO_EVENT, DEMO_ACT_NEXT_EVENT } from '../demo-mode'
import { ACTS } from './acts'
import { centerOf, clickElement, pressKey, waitForMedia, waitForSettled, waitForTarget, sleep, typeInto } from './dom'
import type { Act, ActRouteIds, ActorCursorState, Cue } from './types'

export type ActorPhase = 'idle' | 'running' | 'paused' | 'done'

/** 拖拽中的「文件卡片」：只在 drag 这一拍存在，落点后消失（纯视觉，上传是真请求） */
export interface DragGhost {
  label: string
  active: boolean
}

const CURSOR_POS_KEY = 'fachuan.demo.actor.cursorPos'
const CURSOR_HIDDEN_KEY = 'fachuan.demo.actor.cursorHidden'
const SPEED_KEY = 'fachuan.demo.actor.speed'
/** 真鼠标位移超过这个距离就认为「人要接手了」（触控板抖动远小于它） */
const INTERRUPT_PX = 40

function readStorage(key: string, fallback: string): string {
  try {
    return window.localStorage.getItem(key) ?? fallback
  } catch {
    return fallback
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // 隐私模式 / 存储禁用：记不住就算了，不影响播放
  }
}

/**
 * 把一份演示 PDF **真上传**成材料包，返回新包 id。
 *
 * 为什么走 `fetch` 而不是复用 `inboxApi`：actor 属于 demo feature，跨 feature 引
 * `features/material-prep/api` 会踩仓库「禁止跨 feature 深路径 import」的红线；
 * 这里只借共享的 `getAccessToken()`，URL 与字段名照抄 `inbox-packs.ts`（`messages/upload` + `files`）。
 *
 * 失败返回 null：演示里宁可少演一次上传，也不能把整幕卡死。
 */
async function uploadDemoPdf(
  fileUrl: string,
  filename: string,
  subject: string | undefined,
  alive: () => boolean,
): Promise<number | null> {
  try {
    const res = await fetch(fileUrl)
    if (!res.ok) return null
    const blob = await res.blob()
    if (!alive()) return null
    const form = new FormData()
    form.append('files', new File([blob], filename, { type: 'application/pdf' }))
    if (subject) form.append('subject', subject)
    const token = getAccessToken()
    const created = await fetch('/api/v1/inbox/messages/upload', {
      method: 'POST',
      body: form,
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    })
    if (!created.ok) return null
    const data = (await created.json()) as { id?: number; data?: { id?: number } }
    return data.id ?? data.data?.id ?? null
  } catch {
    return null
  }
}

export function useActor() {
  const navigate = useNavigate()
  const [actIdx, setActIdx] = useState(-1)
  const [phase, setPhase] = useState<ActorPhase>('idle')
  const [note, setNote] = useState('')
  const [speed, setSpeedState] = useState(() => Number(readStorage(SPEED_KEY, '1')) || 1)
  const [cursorHidden, setCursorHidden] = useState(() => readStorage(CURSOR_HIDDEN_KEY, '0') === '1')
  const [ghost, setGhost] = useState<DragGhost>({ label: '', active: false })
  const [cursor, setCursor] = useState<ActorCursorState>(() => ({
    x: Number(readStorage(CURSOR_POS_KEY, '1200').split(',')[0]) || 1200,
    y: Number(readStorage(CURSOR_POS_KEY, '1200,600').split(',')[1]) || 600,
    pulse: 0,
  }))

  /** 令牌：每次 next() 自增；所有 await 之后都要 `alive()` 校验，过期就整段作废 */
  const tokenRef = useRef(0)
  const speedRef = useRef(speed)
  // 写入放 effect：render 期改 ref 会让「同一帧渲染两次」这类未来优化出现读旧值的坑
  useEffect(() => {
    speedRef.current = speed
  }, [speed])

  const aliveOf = useCallback((token: number) => () => tokenRef.current === token, [])

  const pause = useCallback(() => {
    tokenRef.current += 1
    setPhase('paused')
    setNote('已暂停 · 你接管')
  }, [])

  // 真鼠标接管：位移 / 按下即为「人来了」
  useEffect(() => {
    let last: { x: number; y: number } | null = null
    const onMove = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return
      if (!last) {
        last = { x: e.clientX, y: e.clientY }
        return
      }
      const dist = Math.hypot(e.clientX - last.x, e.clientY - last.y)
      if (dist >= INTERRUPT_PX && tokenRef.current !== 0) {
        last = { x: e.clientX, y: e.clientY }
        pause()
      } else {
        last = { x: e.clientX, y: e.clientY }
      }
    }
    const onDown = () => {
      if (tokenRef.current !== 0) pause()
    }
    window.addEventListener('pointermove', onMove, { passive: true })
    window.addEventListener('pointerdown', onDown, { passive: true })
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerdown', onDown)
    }
  }, [pause])

  const moveCursorTo = useCallback((x: number, y: number) => {
    setCursor((prev) => ({ ...prev, x, y }))
    writeStorage(CURSOR_POS_KEY, `${Math.round(x)},${Math.round(y)}`)
  }, [])

  const pulse = useCallback(() => setCursor((prev) => ({ ...prev, pulse: prev.pulse + 1 })), [])

  /** 执行一拍；返回 false 表示「这一拍没找到目标，已跳过」 */
  const playCue = useCallback(
    async (cue: Cue, alive: () => boolean, ids: ActRouteIds): Promise<void> => {
      setNote(cue.note)
      // 审计用：把每一拍的开始时间挂到 window，事后能对出「哪一拍在页面还没画完时就跑了」
      const audit = (window as unknown as { __demoCues?: { t: number; kind: string; note: string }[] }).__demoCues ?? []
      audit.push({ t: Date.now(), kind: cue.kind, note: cue.note })
      ;(window as unknown as { __demoCues?: unknown }).__demoCues = audit
      const pace = (ms: number) => Math.round(ms / speedRef.current)

      if (cue.kind === 'goto') {
        const path = typeof cue.path === 'function' ? cue.path(ids) : cue.path
        // `public/` 下的静态页（`.html`）不匹配任何 `<Route>`：走 navigate() 会被
        // `router.tsx` 的 `path="*"` 兜底扔回首页。这类目标只能整页跳转。
        if (path.endsWith('.html') || path.startsWith('/demo-litigation/')) {
          window.location.assign(path)
          return
        }
        void navigate(path)
        // 路由 100ms 就换了，但数据可能还要几秒：等骨架退场再演下一拍
        await waitForSettled(alive, 9000)
        await sleep(pace(250), alive)
        return
      }
      if (cue.kind === 'call') {
        // 三处「本来就要等」的例外：自动分段 / 归档生成 / 短信提交，直接打演示接口
        // 超时兜底用默认 3 秒：三处例外（自动分段/归档生成/短信提交）也走同一套
        // 「超时就上预置终态截图」的保险，避免现场白屏
        await runDemoActionWithFallback(cue.action)
        await sleep(pace(600), alive)
        return
      }
      if (cue.kind === 'wait') {
        await sleep(pace(cue.ms), alive)
        return
      }
      if (cue.kind === 'press') {
        pressKey(cue.key)
        await sleep(pace(500), alive)
        return
      }
      if (cue.kind === 'drag') {
        // 光标先飞到「材料区」右上角 → 亮出文件卡片 → 松手（真上传）→ 跳进新材料包
        setGhost({ label: cue.filename, active: true })
        moveCursorTo(window.innerWidth - 260, window.innerHeight - 220)
        await sleep(pace(420), alive)
        moveCursorTo(window.innerWidth / 2 - 120, 260)
        await sleep(pace(760), alive)
        moveCursorTo(window.innerWidth / 2, 300)
        await sleep(pace(360), alive)
        pulse()
        const uploaded = await uploadDemoPdf(cue.fileUrl, cue.filename, cue.subject, alive)
        setGhost({ label: '', active: false })
        if (!uploaded) {
          setNote(`${cue.note}（上传失败，跳过）`)
          await sleep(pace(320), alive)
          return
        }
        void navigate(`/material-prep/${uploaded}`)
        await waitForSettled(alive, 9000)
        await sleep(pace(300), alive)
        return
      }

      // 点之前先等页面真的画出来：阅读器的页卡是图片，正文为空时它也可能"已经稳定"
      if (cue.kind === 'click' || cue.kind === 'scroll') await waitForMedia(alive, 4000)
      const el = await waitForTarget(cue.target, alive, 5000)
      if (!el) {
        setNote(`${cue.note}（没找到目标，跳过）`)
        await sleep(pace(320), alive)
        return
      }
      const { x, y } = centerOf(el)
      if (cue.kind === 'scroll') {
        moveCursorTo(x, y)
        await sleep(pace(700), alive)
        return
      }
      moveCursorTo(x, y)
      await sleep(pace(650), alive)
      if (cue.kind === 'click') {
        if (!alive()) return
        pulse()
        clickElement(el)
        await sleep(pace(cue.settle ?? 700), alive)
        return
      }
      if (cue.kind === 'type') {
        await typeInto(el as HTMLInputElement | HTMLTextAreaElement, cue.text, alive, pace(45))
        await sleep(pace(280), alive)
      }
    },
    [moveCursorTo, navigate, pulse],
  )

  const playAct = useCallback(
    async (act: Act) => {
      const token = ++tokenRef.current
      const alive = aliveOf(token)
      setPhase('running')
      let ids: ActRouteIds = { contractId: 1, packId: 1, caseId: 1 }
      const ctx = await fetchDemoContext()
      if (ctx) {
        ids = {
          contractId: ctx.contract_id ?? 1,
          packId: ctx.pack_message_id ?? 1,
          caseId: ctx.case_id ?? 1,
        }
      }
      if (!alive()) return
      // 幕首路由：剧本自己写 goto 也照样能过（这里只兜「忘了写」的幕）。
      // 落地后**必须等页面把内容画出来**再开演——原来只 sleep(900)，实测项目页/阅读器
      // 要 1.5–8s 才出数据，于是假光标在空白页上就开始动（用户原话：很诡异）。
      void navigate(act.route(ids))
      await waitForSettled(alive, 12000)
      await sleep(Math.round(350 / speedRef.current), alive)
      for (const cue of act.cues) {
        if (!alive()) return
        await playCue(cue, alive, ids)
      }
      if (!alive()) return
      setPhase('done')
      setNote(`${act.title} · 演完（按胶囊进下一幕）`)
    },
    [aliveOf, navigate, playCue],
  )

  const next = useCallback(() => {
    const nextIdx = actIdx + 1
    if (nextIdx >= ACTS.length) {
      setPhase('done')
      setNote('已经是最后一幕了')
      return
    }
    setActIdx(nextIdx)
    const act = ACTS[nextIdx]
    if (act) void playAct(act)
  }, [actIdx, playAct])

  /**
   * 键盘兜底：`n` = 下一幕。
   *
   * 为什么必须有一条键盘通路：原生 `<dialog showModal()>` 走的是浏览器 **top layer**，
   * 任何 z-index（哪怕 9999）都压不过它——幕里一旦留下一个模态框，胶囊就点不动了
   * （实测第 2 幕「新建项目」弹窗就是这个情形：点击超时、胶囊被遮罩吃掉）。
   * 键盘不受 top layer 影响，所以「按了必进下一幕」这条承诺由它兜底。
   * 在输入框里打字时不触发（否则用户打 n 就跳幕了）。
   */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'n' && e.key !== 'N') return
      const el = document.activeElement
      const typing =
        el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || (el as HTMLElement)?.isContentEditable
      if (typing || e.metaKey || e.ctrlKey || e.altKey) return
      e.preventDefault()
      next()
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener(DEMO_ACT_NEXT_EVENT, next)
    const onGoto = (e: Event) => {
      const no = Number((e as CustomEvent<{ no?: number }>).detail?.no ?? 0)
      if (!Number.isFinite(no) || no <= 0) return
      // 手动跳幕：只把游标挪过去，不跑拍（现场问答/回看用）
      setActIdx(Math.min(ACTS.length, no) - 1)
      setPhase('idle')
      setNote('')
    }
    window.addEventListener(DEMO_ACT_GOTO_EVENT, onGoto)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener(DEMO_ACT_NEXT_EVENT, next)
      window.removeEventListener(DEMO_ACT_GOTO_EVENT, onGoto)
    }
  }, [next])

  const restart = useCallback(() => {
    tokenRef.current += 1
    setActIdx(-1)
    setPhase('idle')
    setNote('')
  }, [])

  const setSpeed = useCallback((v: number) => {
    setSpeedState(v)
    writeStorage(SPEED_KEY, String(v))
  }, [])

  const toggleCursor = useCallback(() => {
    setCursorHidden((prev) => {
      writeStorage(CURSOR_HIDDEN_KEY, prev ? '0' : '1')
      return !prev
    })
  }, [])

  return {
    acts: ACTS,
    actIdx,
    phase,
    note,
    cursor,
    ghost,
    cursorHidden,
    speed,
    next,
    restart,
    setSpeed,
    toggleCursor,
  }
}
