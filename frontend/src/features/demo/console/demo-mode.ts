/**
 * 演示模式与 4:55 全局倒计时状态管理（纯存储层，SSR / 隐私模式全兜底）。
 *
 * 两个存储作用域刻意分开：
 * 1. `sessionStorage`：当前标签页的演示模式（off / step / auto / live）与当前步号（0..19），
 *    关掉标签页即自动复位，避免隔天打开真业务页还挂着演示条；
 * 2. `localStorage`：4:55 倒计时起点、隐藏状态、演示速度档位——跨静态开场页（intro.html）、
 *    控制台、真业务页、收尾页（open-source.html）与多标签页无缝同步。
 */

export type DemoMode = 'off' | 'step' | 'auto' | 'live'

const DEMO_MODE_KEY = 'fachuan.demo'
const DEMO_STEP_KEY = 'fachuan.demo.step'

export const DEMO_COUNTDOWN_SECONDS = 295 // 4 分 55 秒
export const TIMER_STARTED_AT_KEY = 'fachuan.demo.timer.startedAt'
export const TIMER_HIDDEN_KEY = 'fachuan.demo.timer.hidden'

/**
 * 「当前是不是跑在演示栈上」——按**端口**判断，因为演示栈和 dev 栈是同一个前端产物，
 * 只有端口能区分（后端代理目标由 VITE_API_TARGET 决定，前端在运行时看不到）。
 *
 * 为什么是白名单而不是「非 5090 就算」：5091 被 nginx 占、5093 被 prototypes 仿真机占，
 * 误判成演示栈会让那些实例在打开 /login 时静默去打 auto-login（开发库会 403），
 * 诊断起来极其费劲。加一个新演示端口时**必须**同时加进这里，否则新端口上
 * `/demo/*` 之外的真业务页不会自动补登录态，现场会看到登录框。
 */
export const DEMO_STACK_PORTS: readonly string[] = ['5092', '5095']

/** 只看端口白名单（不看 sessionStorage 里的演示模式）：用于"这台实例是不是 5095/5092" */
export function isDemoPort(): boolean {
  if (typeof window === 'undefined') return false
  return DEMO_STACK_PORTS.includes(window.location.port)
}

export function isDemoStack(): boolean {
  if (typeof window === 'undefined') return false
  if (DEMO_STACK_PORTS.includes(window.location.port)) return true
  try {
    return window.sessionStorage.getItem(DEMO_MODE_KEY) !== null
  } catch {
    return false
  }
}

export const DEMO_STATE_EVENT = 'fachuan-demo-state'

/**
 * 「下一幕」全局事件：开场介绍页上的按钮与右下角胶囊按的是**同一个动作**。
 *
 * 为什么不用键盘/直接调 hook：按钮长在控制台里，胶囊长在 actor 里，两边各有自己的
 * React 树；用一个自定义事件把它们接到同一条 `next()` 上，避免出现「点封面按钮只
 * 翻控制台的步、胶囊却在数 7 幕」两套计数器。
 */
export const DEMO_ACT_NEXT_EVENT = 'fachuan-demo-act-next'

/** 导航栏点了某一幕：只把 actor 的"当前幕"对齐过去（不播动画） */
export const DEMO_ACT_GOTO_EVENT = 'fachuan-demo-act-goto'
export const DEMO_SPACE_ADVANCE_EVENT = 'fachuan-demo-space-advance'

function notifyStateChange(): void {
  if (typeof window === 'undefined') return
  try {
    window.dispatchEvent(new CustomEvent(DEMO_STATE_EVENT))
  } catch {
    // 忽略非浏览器环境异常
  }
}

export function getDemoMode(): DemoMode {
  if (typeof window === 'undefined') return 'off'
  try {
    const raw = window.sessionStorage.getItem(DEMO_MODE_KEY)
    if (raw === '1' || raw === 'step') return 'step'
    if (raw === 'auto' || raw === 'live') return raw
    return 'off'
  } catch {
    return 'off'
  }
}

export function isDemoMode(): boolean {
  return getDemoMode() !== 'off'
}

export function setDemoMode(mode: DemoMode): void {
  if (typeof window === 'undefined') return
  try {
    if (mode === 'off') {
      window.sessionStorage.removeItem(DEMO_MODE_KEY)
      window.sessionStorage.removeItem(DEMO_STEP_KEY)
    } else {
      window.sessionStorage.setItem(DEMO_MODE_KEY, mode === 'step' ? '1' : mode)
    }
    notifyStateChange()
  } catch {
    // 存储禁用时静默退化
  }
}

export function enableDemoMode(): void {
  const current = getDemoMode()
  if (current === 'off') setDemoMode('step')
}

export function disableDemoMode(): void {
  setDemoMode('off')
}

export function getDemoStepIndex(): number {
  if (typeof window === 'undefined') return 0
  try {
    const raw = window.sessionStorage.getItem(DEMO_STEP_KEY)
    const parsed = raw ? Number.parseInt(raw, 10) : 0
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0
  } catch {
    return 0
  }
}

export function setDemoStepIndex(index: number): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.setItem(DEMO_STEP_KEY, String(Math.max(0, Math.floor(index))))
    notifyStateChange()
  } catch {
    // 忽略存储异常
  }
}

export function getTimerStartedAt(): number | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(TIMER_STARTED_AT_KEY)
    if (!raw) return null
    const parsed = Number.parseInt(raw, 10)
    return Number.isFinite(parsed) && parsed > 0 ? parsed : null
  } catch {
    return null
  }
}

export function startTimerIfIdle(now = Date.now()): number {
  const existing = getTimerStartedAt()
  if (existing !== null) return existing
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(TIMER_STARTED_AT_KEY, String(now))
      notifyStateChange()
    } catch {
      // 忽略存储异常
    }
  }
  return now
}

export function resetTimer(): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.removeItem(TIMER_STARTED_AT_KEY)
    notifyStateChange()
  } catch {
    // 忽略存储异常
  }
}

export function isTimerHidden(): boolean {
  if (typeof window === 'undefined') return false
  try {
    return window.localStorage.getItem(TIMER_HIDDEN_KEY) === '1'
  } catch {
    return false
  }
}

export function setTimerHidden(hidden: boolean): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(TIMER_HIDDEN_KEY, hidden ? '1' : '0')
    notifyStateChange()
  } catch {
    // 忽略存储异常
  }
}

export function dispatchDemoSpaceAdvance(): void {
  if (typeof window === 'undefined') return
  try {
    window.dispatchEvent(new CustomEvent(DEMO_SPACE_ADVANCE_EVENT))
  } catch {
    // 忽略非浏览器环境异常
  }
}

/**
 * 从 localStorage 的启动时间算出当前倒计时状态（胶囊与悬浮条共用同一份口径）。
 *
 * 为什么放这里而不是各自算：现场只有**一条**右下角控件（第 5095 演示栈），
 * 数字与"是否超时"必须同源；两份实现迟早一个显示 -21:18、一个显示 04:55。
 */
export function countdownState(now: number = Date.now()): { remaining: number; started: boolean } {
  let startedAt = 0
  try {
    startedAt = Number(window.localStorage.getItem(TIMER_STARTED_AT_KEY) || '0')
  } catch {
    // localStorage 被禁用（隐私模式 / 站点数据清理）时保持初值 0 = 未启动。
    // 这里**不能**再写 `startedAt = 0`：初值已是 0，赋值是原子的，catch 看不到半写状态，
    // eslint 的 no-useless-assignment 会把它当成死赋值（v10 起是 error）。
  }
  if (!startedAt) return { remaining: DEMO_COUNTDOWN_SECONDS, started: false }
  const elapsed = Math.floor((now - startedAt) / 1000)
  return { remaining: DEMO_COUNTDOWN_SECONDS - elapsed, started: true }
}

export function resetCountdown(now: number = Date.now()): void {
  try {
    window.localStorage.setItem(TIMER_STARTED_AT_KEY, String(now))
  } catch {
    // 存储禁用：记不住就算了
  }
}

/* ────────────────────────────── 演示慢放（讲解节奏） ────────────────────────────── */

/**
 * 「现场要跟着讲」这件事的唯一旋钮。
 *
 * 为什么必须有它：多数演示动画是按"没人看"的节奏写的（扫描回放 450ms/页 → 12 页
 * 4.4 秒演完），而主持人这一段要讲 20-30 秒。没有慢放，观众只能看到结果闪一下，
 * 讲稿里"它会一页一页识别"这句话没有对应画面。
 *
 * 为什么是**倍率**而不是给每处写死第二个常量：所有动画都以「正常速度的毫秒数」
 * 为唯一真相（`SCAN_PAGE_MS = 450` 之类），慢放只在这一层乘一个系数。否则每加一处
 * 动画就要记得再加一个"慢速版常量"，迟早有一处忘了改、现场快得像没演。
 */
export type DemoPace = 'slow' | 'normal' | 'fast'

const DEMO_PACE_KEY = 'fachuan.demo.pace'

/** 慢放档位 → 时长系数（`slow` = 时长 ×2）。数字越小越慢，名字按"观众视角"起 */
export const DEMO_PACE_FACTOR: Readonly<Record<DemoPace, number>> = {
  slow: 2,
  normal: 1,
  fast: 0.5,
}

export const DEMO_PACE_LABEL: Readonly<Record<DemoPace, string>> = {
  slow: '慢放',
  normal: '正常',
  fast: '快',
}

/**
 * 当前档位。演示栈默认**慢放**——现场第一件事不是点按钮，是开口讲。
 * 非演示栈（开发/生产）默认正常，避免把真实业务的过渡动画拖慢。
 */
export function getDemoPace(): DemoPace {
  if (typeof window === 'undefined') return 'normal'
  try {
    const raw = window.localStorage.getItem(DEMO_PACE_KEY)
    if (raw === 'slow' || raw === 'normal' || raw === 'fast') return raw
  } catch {
    // 存储禁用：退回默认
  }
  return isDemoStack() ? 'slow' : 'normal'
}

export function setDemoPace(pace: DemoPace): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(DEMO_PACE_KEY, pace)
    notifyStateChange()
  } catch {
    // 存储禁用：这一次会话内不生效，但不该炸页面
  }
}

/** 按当前档位把「正常时长」换算成「实际时长」（动画都用它，别自己乘） */
export function pacedMs(normalMs: number, pace: DemoPace = getDemoPace()): number {
  return Math.round(normalMs * DEMO_PACE_FACTOR[pace])
}
