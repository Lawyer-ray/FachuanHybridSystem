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

/**
 * 「当前是不是跑在演示栈上」——按**端口**判断，因为演示栈和 dev 栈是同一个前端产物，
 * 只有端口能区分（后端代理目标由 VITE_API_TARGET 决定，前端在运行时看不到）。
 *
 * 为什么是白名单而不是「非 5090 就算」：5091 被 nginx 占、5093 被 prototypes 仿真机占，
 * 误判成演示栈会让那些实例在打开 /login 时静默去打 auto-login（开发库会 403），
 * 诊断起来极其费劲。
 *
 * 每个端口各是谁（后端端口也一并写在这里，换线时不用再翻脚本）：
 *
 * | 端口 | 栈 | 后端 | 数据 |
 * |:--|:--|:--|:--|
 * | 5092 | 彩排 / 主题演示线（`make demo-frontend`） | 8004 | `fachuan_demo` |
 * | 5095 | 比赛现场（`make match-demo-frontend`） | 8005 | `fachuan_match_demo` |
 * | 5096 | 匿名化验证栈（anon-demo，全假素材先演通） | 8006 | `fachuan_anon_demo` |
 *
 * ⚠️ **新开一个演示端口必须同时加进这里**，漏加的现场症状不是「少个功能」，而是三件怪事一起出现：
 * ① 左下角冒出旧的 17 步遥控条（它按 `isDemoPort()` 自判空，见 `DemoCuebar.tsx`）；
 * ② 6 幕 actor 的胶囊 ▶ / 幕次导航 / 过场卡**看运气**：`DemoActor` 认 `isDemoStack()`（端口
 *    或 `sessionStorage['fachuan.demo']`），所以同一个端口上「刚走过开场页的标签页」有、
 *    「新开的标签页」没有——彩排时最容易踩成「这台怎么没有演示控件」；
 * ③ 真业务页不自动补登录态（`shouldTryDemoAutoLogin()`），现场会看到登录框。
 * 2026-12-06 的 5096 就是这么漏的（runbook 里写了 5096，代码里没加）：用户在那台上同时看到
 * 左下角「10/17」那条早该消失的提示栏（= 上面的①）与「每一幕不给我看 PPT、自己跳进操作播放」
 * （那一半是另一个根因：过场卡闸门里的 1.2s 自动散场，见 `actor/use-act-card.ts`）。
 *
 * 守卫：`demo-mode.storage.dom.test.ts` 与 `DemoCuebar.dom.test.tsx` 都**按这个数组循环**，
 * 所以往数组里加端口不需要再补测试——但「忘了加端口」只能靠这条注释 + runbook 兜。
 */
export const DEMO_STACK_PORTS: readonly string[] = ['5092', '5095', '5096']

/** 只看端口白名单（不看 sessionStorage 里的演示模式）：用于"这台实例是不是演示栈" */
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
 * 「下一幕」全局事件：任何长在 actor 之外的按钮（控制台、外部脚本）与右下角胶囊
 * 按的是**同一个动作**。
 *
 * 为什么不用键盘/直接调 hook：按钮长在 actor 之外的 React 树里，用一个自定义事件
 * 把它们接到同一条 `next()` 上，避免出现「外部按钮只翻控制台的步、胶囊却在数 7 幕」
 * 两套计数器。开场介绍页删掉之后，它的主力调用点没了，但入口保留：
 * 现场临时脚本 / 控制台按钮都还能靠它推进一幕。
 */
export const DEMO_ACT_NEXT_EVENT = 'fachuan-demo-act-next'

/** 导航栏点了某一幕：**演那一幕**（先亮幕布，卡背后开始加载那一幕的真页面） */
export const DEMO_ACT_PLAY_EVENT = 'fachuan-demo-act-play'

/**
 * 「从第几幕进入」的两种入口：
 *
 * | 入口 | 谁用 | 怎么写 |
 * |:--|:--|:--|
 * | URL `?demoAct=0` | **回到开场**（第一幕之前那张封面页） | `/?demoAct=0` |
 * | URL `?demoAct=N`（1–6） | **排练单幕 / 现场救场** | 地址栏里直接打，比如 `/?demoAct=5` |
 * | URL `?demoAct=7` | **收尾的开源页**（= 幕次导航上的「07 开源」） | `/?demoAct=7` |
 * | sessionStorage | 开场页点「进入演示」（静态页没法带内存态） | `requestActAutostart(1)` |
 *
 * 两者读一次就消费（`bootedRef` + 读删），所以 StrictMode 双挂载、刷新页面都不会重播第一幕。
 * 注意 `?demoAct=N` **活不过开演那一刻**：每一幕开演都会 `navigate()` 到自己的落地路由，
 * 查询参数随之消失。要重演这一幕就再打一次地址（或按胶囊的 ↻）。
 *
 * 为什么开场页那条走 sessionStorage 而不是也拼 URL：那一页 `intro.html` 是静态 HTML，
 * 拼参数也能做，但存储这条路可以随手带一个幕号（以后要加「从归档开始看」的按钮就只改这页），
 * 而 URL 参数是给人在地址栏里打的，两者语义不同。
 */
const AUTOSTART_KEY = 'fachuan.demo.autostart'

/**
 * 幕号解析。**0 是合法值**：它是「第一幕之前」，也就是开场封面页
 * （和 `fachuan.demo.step = '0'`、胶囊上那颗 ↻ 的语义完全一致，不是新发明）。
 *
 * 非法输入一律当作「没要求」，**不做 clamp**——clamp 会让 `/reg?demoAct=99` 默默开演最后一幕。
 */
function parseActNo(raw: string | null): number | null {
  if (!raw) return null
  const parsed = Number.parseInt(raw, 10)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null
}

/** 开场页点「进入演示」时调用（存储被禁用时静默忽略） */
export function requestActAutostart(actNo = 1): void {
  try {
    window.sessionStorage.setItem(AUTOSTART_KEY, String(actNo))
  } catch {
    // 隐私模式：记不住就只是不自动播，人按一下 ▶ 照旧
  }
}

/** 读一次就删；返回要开演的幕号（1 起），没要求返回 null */
export function consumeActAutostart(): number | null {
  try {
    const raw = window.sessionStorage.getItem(AUTOSTART_KEY)
    if (raw === null) return null
    window.sessionStorage.removeItem(AUTOSTART_KEY)
    return parseActNo(raw)
  } catch {
    return null
  }
}

/**
 * 地址栏里的 `?demoAct=N`：直接落到第 N 幕的过场卡（没做卡的幕就直接开演）。
 * `0` = 回到开场封面、`ACTS.length + 1` = 收尾开源页（边界值都在 `use-boot-act.ts` 里判）。
 *
 * 为什么用查询参数而不是 `/demo-litigation/act/3` 这种真路由：第 2–5 幕的落地地址
 * 带运行时 id（`/projects/{contractId}`、`/material-prep/{packId}`），静态路由拼不出来，
 * 只能由 actor 拿到 `/demo/litigation/context` 后再算。`?demoAct=` 可以搭在任何页面上。
 */
export function demoActFromLocation(search?: string): number | null {
  if (typeof window === 'undefined') return null
  const query = search ?? window.location.search
  if (!query) return null
  try {
    return parseActNo(new URLSearchParams(query).get('demoAct'))
  } catch {
    return null
  }
}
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
 * 数字必须同源；两份实现迟早一个显示 00:00、一个显示 04:55。
 *
 * **归零即停（2026-12-05）**：`remaining` 永远不返回负值。以前超时后屏幕上会是
 * 「-00:35 已超时」——那两样东西观众都能看见，尤其收尾页往往在 5 分钟之后才展示。
 * 现在到 0 就冻结在 00:00，超不超时由主持人自己的表心里有数。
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
  return { remaining: Math.max(0, DEMO_COUNTDOWN_SECONDS - elapsed), started: true }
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

/**
 * 当前档位。**演示栈固定「快速」，连 localStorage 都不看**。
 *
 * 2026-12-03 由固定慢放改为「正常」，2026-12-04 再改为「快速」（×0.5）：整场只有 4:55，
 * 法院短信五段、归档回放、回传核对这些 pacedMs 动画按 ×1 走会把时间吃掉；台上也没人会说
 * "请慢一点"。**要调快慢只改这一行的返回值**（`'slow'` = ×2、`'normal'` = ×1、`'fast'` = ×0.5），
 * 不要恢复三档按钮。
 *
 * 为什么不读存储：胶囊上那三档按钮已经删了（台上只留一颗 ▶），键值一旦被点过就永远留在
 * 那台机器的浏览器里，而屏幕上**没有任何地方能看出来**——固定值比"记得点回来的可调项"可靠。
 * 非演示栈（开发调试）仍按 localStorage，方便对着真产品页调动画。
 */
export function getDemoPace(): DemoPace {
  if (typeof window === 'undefined') return 'normal'
  if (isDemoStack()) return 'fast'
  try {
    const raw = window.localStorage.getItem(DEMO_PACE_KEY)
    if (raw === 'slow' || raw === 'normal' || raw === 'fast') return raw
  } catch {
    // 存储禁用：退回默认
  }
  return 'normal'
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
