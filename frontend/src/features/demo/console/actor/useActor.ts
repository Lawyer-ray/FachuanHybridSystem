/**
 * 一幕一个按钮的播放器：按一下 → 跳路由 → 光标飞过去 → 点/打字/等 → 停住等你讲完。
 *
 * ## 三条硬语义（现场全靠它们不慌）
 *
 * 1. **按了必进下一幕**：不管当前在跑、在暂停、还是刚被你手动点乱，`next()` 都先作废
 *    当前这一轮（令牌失效），再从头播下一幕。不做「继续 / 重播」的歧义选择。
 * 2. **鼠标默认不接管**（2026-12-05 起）：现场误触一下鼠标，一幕就停在中途；而「已暂停」
 *    之后按 ▶ 是**往下翻一幕**（不是续播），等于误触一下就废掉这一幕。所以默认**不听**
 *    `pointermove` / `pointerdown`（开关：下面的 `MOUSE_TAKEOVER`）。脚本自己的点击走
 *    `element.click()`，本来就不会触发 pointerdown。
 * 3. **找不到目标只跳过、不卡死**：页面结构会变，某一拍找不到元素就打一条 `console.warn`
 *    （拍注另进 `window.__demoCues` 审计数组）然后继续下一拍。
 *    演示宁可少演一下，也不能停在半路等人按 F5。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'

import { fetchDemoContext, resetDemoShowState, runDemoActionWithFallback } from '../demo-api'
import { DEMO_ACT_NEXT_EVENT, DEMO_ACT_PLAY_EVENT, isDemoStack, startTimerIfIdle } from '../demo-mode'
import { ACTS } from './acts'
import { cardForAct } from './cards'
import { returnToOpening } from './return-to-opening'
import { useActCard } from './use-act-card'
import { useBootAct } from './use-boot-act'
import { useMouseTakeover } from './use-mouse-takeover'
import { uploadDemoPdf } from './upload-demo-pdf'
import {
  centerOf,
  clickElement,
  closeOpenDialogs,
  pressKey,
  sleep,
  typeInto,
  waitForMedia,
  waitForSettled,
  waitForTarget,
} from './dom'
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
 * 剧本每拍的初始倍速。**演示栈固定 2×**；非演示栈读 localStorage（默认 1）。
 *
 * 为什么要单独一个函数：这是「台上快慢」的唯一开关，测试要能直接验，
 * 而不是靠跑完整一幕去观察耗时。
 */
export function initialActorSpeed(): number {
  if (typeof window !== 'undefined' && isDemoStack()) return 2
  const raw = Number(readStorage(SPEED_KEY, '1'))
  return Number.isFinite(raw) && raw > 0 ? raw : 1
}

export function useActor() {
  const navigate = useNavigate()
  const [actIdx, setActIdx] = useState(-1)
  const [phase, setPhase] = useState<ActorPhase>('idle')
  /**
   * 剧本每一拍的倍速。**演示栈固定 2×**（2026-12-04：pacedMs 那类动画已经是 ×0.5 快档，
   * 而每拍的 wait/settle 还按 1× 走，整体就偏慢——一场 4:55 装不下）。
   *
   * 非演示栈（5090 开发）仍读 localStorage，方便对着真页面调节奏。
   * 注意：`settle` 也走同一个 `pace()`，所以点击后的等待同样减半；点击本身还有
   * `waitForTarget(..., 5000)` 兜底——目标没画出来会等，不会点空。
   */
  const [speed, setSpeedState] = useState(initialActorSpeed)
  const [cursorHidden, setCursorHidden] = useState(() => readStorage(CURSOR_HIDDEN_KEY, '0') === '1')
  const [ghost, setGhost] = useState<DragGhost>({ label: '', active: false })
  const [cursor, setCursor] = useState<ActorCursorState>(() => ({
    x: Number(readStorage(CURSOR_POS_KEY, '1200').split(',')[0]) || 1200,
    y: Number(readStorage(CURSOR_POS_KEY, '1200,600').split(',')[1]) || 600,
    pulse: 0,
  }))
  /** 幕前过场卡（状态 + 闸门都在这个 hook 里，见 `use-act-card.ts`） */
  const {
    card: actCard,
    cardRef: actCardRef,
    dismiss: dismissActCard,
    show: showActCard,
  } = useActCard()

  /** 令牌：每次 next() 自增；所有 await 之后都要 `alive()` 校验，过期就整段作废 */
  const tokenRef = useRef(0)
  /**
   * 光标所在的这一幕是否已经演过。
   * - 按 ▶ = **播当前页**：没演过就演它；演过了再按才往下走一幕；
   * - 重来（`↺`）把它清回 -1——
   *   "你点名了哪一页，▶ 就演那一页"，不靠隐形的计数器猜。
   */
  const lastPlayedRef = useRef(-1)
  const speedRef = useRef(speed)
  // 写入放 effect：render 期改 ref 会让「同一帧渲染两次」这类未来优化出现读旧值的坑
  useEffect(() => {
    speedRef.current = speed
  }, [speed])

  const aliveOf = useCallback((token: number) => () => tokenRef.current === token, [])

  const pause = useCallback(() => {
    tokenRef.current += 1
    setPhase('paused')
  }, [])

  useMouseTakeover({ onTakeover: pause, suspended: actCardRef })

  const moveCursorTo = useCallback((x: number, y: number) => {
    setCursor((prev) => ({ ...prev, x, y }))
    writeStorage(CURSOR_POS_KEY, `${Math.round(x)},${Math.round(y)}`)
  }, [])

  const pulse = useCallback(() => setCursor((prev) => ({ ...prev, pulse: prev.pulse + 1 })), [])

  /** 执行一拍；返回 false 表示「这一拍没找到目标，已跳过」 */
  const playCue = useCallback(
    async (cue: Cue, alive: () => boolean, ids: ActRouteIds): Promise<void> => {
      // ⚠ 台上**不显示**任何说明/讲稿文案（2026-12-06 主办方要求：演示时那条提示条多余）。
      // 拍注只落审计数组与 devtools，画面上只剩光标、过场卡和那颗 ▶。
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
        // 光标先飞到「材料区」右上角 → 亮出文件卡片 → 松手
        setGhost({ label: cue.filename, active: true })
        moveCursorTo(window.innerWidth - 260, window.innerHeight - 220)
        await sleep(pace(420), alive)
        moveCursorTo(window.innerWidth / 2 - 120, 260)
        await sleep(pace(760), alive)
        moveCursorTo(window.innerWidth / 2, 300)
        await sleep(pace(360), alive)
        pulse()
        setGhost({ label: '', active: false })
        if (cue.reusePack) {
          // 只演拖拽，不真上传：落到种子包（开演前 reset 已把它清回「未切分」）
          void navigate(`/material-prep/${ids.packId}`)
          await waitForSettled(alive, 12000)
          await sleep(pace(300), alive)
          return
        }
        const uploaded = cue.fileUrl ? await uploadDemoPdf(cue.fileUrl, cue.filename, cue.subject, alive) : null
        if (!uploaded) {
          console.warn('[demo] 上传失败，跳过这一拍：', cue.note)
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
      // optional 的那一拍只等 1.5s：它本来就可能不存在（上一场已经点过），
      // 等满 5s 只会让「重演同一幕」多出一次没必要的停顿。
      const el = await waitForTarget(cue.target, alive, cue.kind === 'click' && cue.optional ? 1500 : 5000)
      if (!el) {
        if (cue.kind === 'click' && cue.optional) {
          await sleep(pace(250), alive)
          return
        }
        console.warn('[demo] 没找到目标，跳过这一拍：', cue.note)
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
        // 已经摊开着就不再点：这一下本意是「点开」，再点会把它收起来（重演同一幕时会遇到）。
        // 光标已经飞到这一行上了（`centerOf` 也把它滚进了视野），观众看到的仍是「停在
        // 这一条上」，只是不会再点出一个反面效果。
        if (cue.skipIfExpanded && el.getAttribute('aria-expanded') === 'true') {
          await sleep(pace(250), alive)
          return
        }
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
      // ① 过场卡**先亮**，在任何 await 之前：开场页「进入演示」要直接落到卡上。
      //    卡要是等上下文/路由回来才亮，观众第一屏看到的就是收件箱骨架。
      const cardSpec = cardForAct(act.id)
      const cardWait = cardSpec ? showActCard(cardSpec) : null
      // ① 第一幕的**起跑线**：把种子包的草稿清回「未切分」（`draft_state = {}`）。
      //    和取上下文并发，卡盖着，观众看不到这一段。
      //    幂等、毫秒级、**不删识别任务** —— 「自动分段」照样命中复用、秒出 33 段
      //    （见 `demo_litigation_service.reset_show_state` 的「为什么不清任务表」）。
      //    放在这里而不是只放在 ↻ 上：从开场页「进入演示」、幕次导航跳回 01 再按 ▶，
      //    也都得回到「它还没切过」的画面，否则台词对着已经切好的 33 段说。
      const startLine = act.no === 1 ? resetDemoShowState() : null
      const ctx = await fetchDemoContext()
      // 复位必须**在下一次读草稿之前完成**（第一拍 drag 要过 ~1.2s 才把包点开），
      // 所以这里 await，而不是 fire-and-forget。
      if (startLine) await startLine
      let ids: ActRouteIds = { contractId: 1, packId: 1, caseId: 1 }
      if (ctx) {
        ids = {
          contractId: ctx.contract_id ?? 1,
          packId: ctx.pack_message_id ?? 1,
          caseId: ctx.case_id ?? 1,
        }
      }
      if (!alive()) return
      // 上一幕可能刻意停在弹窗/抽屉上（如第 2 幕的新建项目）：先收干净再走。
      // 不收的话，`z-[130]` 的 Radix 对话框会把整幕盖住——观众看到的是上一幕的画面。
      await closeOpenDialogs(alive)
      if (!alive()) return
      // 幕首路由：剧本自己写 goto 也照样能过（这里只兜「忘了写」的幕）。
      // 落地后**必须等页面把内容画出来**再开演——原来只 sleep(900)，实测项目页/阅读器
      // 要 1.5–8s 才出数据，于是假光标在空白页上就开始动（用户原话：很诡异）。
      // ② 卡盖的就是这段加载——卡不增加时长，它是替换；反过来做（卡先、导航后）
      //    会把空白屏从卡前面挪到卡后面，等于白加一次等待。
      void navigate(act.route(ids))
      if (cardWait) {
        await cardWait
        if (!alive()) return
      }
      await waitForSettled(alive, 12000)
      await sleep(Math.round(350 / speedRef.current), alive)
      for (const cue of act.cues) {
        if (!alive()) return
        await playCue(cue, alive, ids)
      }
      if (!alive()) return
      setPhase('done')
    },
    [aliveOf, navigate, playCue, showActCard],
  )

  /**
   * 开演第 `index` 幕（0 起）：对齐游标 + 起表 + 跑。
   *
   * ▶ 与「从第 N 幕进入」（`?demoAct=N` / 开场页 autostart）共用这一条路，
   * 免得两处各写一份「谁改 actIdx、谁起表」的账（双份真相）。
   */
  const startAct = useCallback(
    (index: number) => {
      const act = ACTS[index]
      if (!act) return
      // 播放就是起表：控制台那张开场页删掉之后，从静态开场页直进真页面的人
      // 可能忘了先点 ▶；这一下补上，不让 4:55 停在待开始上空转。已起表则原样返回。
      startTimerIfIdle()
      lastPlayedRef.current = index
      setActIdx(index)
      void playAct(act)
    },
    [playAct],
  )

  /**
   * ▶ = 「播放当前页面的内容」。
   *
   * 以前这里是「下一幕 N/M」：主办方看到的是"接下来播第几幕"，而不是"播我眼前这一页"。
   * 现在的三条规则（光标 `actIdx` 由幕次导航对齐）：
   * 1. 光标还没落在任何一幕（刚进演示，`-1`）→ 演第一幕；
   * 2. 光标这一幕**还没演**（导航刚跳到 05 归档）→ 演它；
   * 3. 光标这一幕**刚演完**（`lastPlayedRef === actIdx`）→ 再按就顺下去演下一幕。
   * 这样「一个按钮演到底」和「跳哪页演哪页」都不打架，也不会把已经演过的一幕重播一遍
   * （第 1 幕重播会再上传一份 45 页扫描件）。
   */
  const next = useCallback(() => {
    // 过场卡在屏上：这一下 ▶ 就是「开始」，只散场、不换幕。
    // 不这样拦的话，主持人为了散场按的那一下会顺带把整幕跳过去
    // （`next` 见 `lastPlayedRef === actIdx` 就走 +1 分支）。
    if (actCardRef.current) {
      dismissActCard()
      return
    }
    const target = actIdx < 0 ? 0 : lastPlayedRef.current === actIdx ? actIdx + 1 : actIdx
    if (target >= ACTS.length) {
      setPhase('done')
      return
    }
    startAct(target)
  }, [actCardRef, actIdx, dismissActCard, startAct])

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
    /**
     * 幕次导航点第 N 幕 = **演第 N 幕**，与按 ▶ 完全同一条路（`startAct`）。
     *
     * 以前的语义是"只对齐游标、不跑拍"，然后由导航栏自己 `navigate` 到那一幕的产品页：
     * 屏幕上直接出现真页面，**幕布被整个跳过**——主持人刚点完页码，画面已经跳到产品里了，
     * 没有那一页讲"以前这事是怎么干的"的空档。现在先亮幕布（`startAct → playAct` 里 show 卡），
     * 真页面在卡背后加载，点掉卡才开始演。
     */
    const onPlayAct = (e: Event) => {
      const no = Number((e as CustomEvent<{ no?: number }>).detail?.no ?? 0)
      if (!Number.isFinite(no) || no <= 0 || no > ACTS.length) return
      // 先作废上一轮再开新的：卡还亮着就换幕时，只收卡不作废的话 `playAct` 的 await 会立刻
      // 放行，旧那一幕的拍接着往下演，画面和高亮的那一幕对不上。
      tokenRef.current += 1
      dismissActCard()
      startAct(no - 1)
    }
    window.addEventListener(DEMO_ACT_PLAY_EVENT, onPlayAct)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener(DEMO_ACT_NEXT_EVENT, next)
      window.removeEventListener(DEMO_ACT_PLAY_EVENT, onPlayAct)
    }
  }, [dismissActCard, next, startAct])

  useBootAct(startAct)

  const restart = useCallback(() => {
    // 卡还亮着就重来：先把卡收掉，否则 `playAct` 那个 await 永远等不到人点，卡会留在屏上
    dismissActCard()
    tokenRef.current += 1
    lastPlayedRef.current = -1
    setActIdx(-1)
    setPhase('idle')
    // ↻ = **回到开场首页**（第一幕之前那张封面）：倒计时退回未开始、草稿复位、
    // 整页跳回 `intro.html`。以前是原地复位（停在原页、表还在走），主持人按了会以为没生效。
    void returnToOpening()
  }, [dismissActCard])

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
    card: actCard,
    dismissCard: dismissActCard,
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
