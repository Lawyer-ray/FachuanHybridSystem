/**
 * 演示模式与 4:55 全局倒计时状态管理（纯存储层，SSR / 隐私模式全兜底）。
 *
 * 两个存储作用域刻意分开：
 * 1. `sessionStorage`：当前标签页的演示模式（off / step / auto / live）与当前步号（0..19），
 *    关掉标签页即自动复位，避免隔天打开真业务页还挂着演示条；
 * 2. `localStorage`：4:55 倒计时起点、隐藏状态、空格模式开关——跨静态开场页（intro.html）、
 *    控制台、真业务页、收尾页（open-source.html）与多标签页无缝同步。
 */

export type DemoMode = 'off' | 'step' | 'auto' | 'live'

const DEMO_MODE_KEY = 'fachuan.demo'
const DEMO_STEP_KEY = 'fachuan.demo.step'

export const DEMO_COUNTDOWN_SECONDS = 295 // 4 分 55 秒
export const TIMER_STARTED_AT_KEY = 'fachuan.demo.timer.startedAt'
export const TIMER_HIDDEN_KEY = 'fachuan.demo.timer.hidden'
export const TIMER_SPACE_MODE_KEY = 'fachuan.demo.timer.spaceMode'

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

export function isSpaceModeEnabled(): boolean {
  if (typeof window === 'undefined') return true
  try {
    return window.localStorage.getItem(TIMER_SPACE_MODE_KEY) !== '0'
  } catch {
    return true
  }
}

export function setSpaceModeEnabled(enabled: boolean): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(TIMER_SPACE_MODE_KEY, enabled ? '1' : '0')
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
    startedAt = 0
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
