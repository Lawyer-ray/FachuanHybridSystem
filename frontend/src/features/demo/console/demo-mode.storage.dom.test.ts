// @vitest-environment jsdom
/**
 * `demo-mode.ts` 的浏览器一侧：两个存储作用域、端口白名单、开场页 autostart、慢放档。
 *
 * ## 为什么这些断言值得存在（每条都对应一次现场/真机教训）
 *
 * 1. **端口白名单是手维的**（`DEMO_STACK_PORTS` = 5092 / 5095 / 5096）：白名单写成
 *    「非 5090 就算演示栈」时，5091（nginx）与 5093（仿真机）打开 /login 会静默去打
 *    auto-login，开发库 403，排查极费劲。`isDemoPort()` 用于「这条实例是不是演示栈」，
 *    `isDemoStack()` 额外认 sessionStorage 里的演示模式——两者语义不同，测试要分别钉。
 *    断言**按数组循环**，所以加端口不用改测试；但「忘了加端口」只能靠 `demo-mode.ts`
 *    白名单旁的注释与 runbook 兜（5096 就是这么漏的，2026-12-06）。
 * 2. **`off` 必须同时清掉模式和步号**：只清模式，下一个人打开还停在上一次的第 12 步。
 * 3. **`?demoAct=` 非法值不许 clamp**：`/reg?demoAct=99` 应该「没要求」，不是默默演最后一幕。
 * 4. **autostart 读一次就删**：`bootedRef` + 读删共同保证 StrictMode 双挂载/刷新不重播第一幕。
 * 5. **演示栈固定 fast 档**（2026-12-04 起；2026-12-03 曾是 normal）：胶囊上三档按钮已删，键值一旦被点过就永远
 *    留在那台机器上、屏幕上又看不出来——所以演示栈必须无视 localStorage。
 * 6. **隐私模式下 getItem/setItem 会抛**：抛出去等于「一开演示就白屏」，一律吞掉。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  DEMO_COUNTDOWN_SECONDS,
  DEMO_PACE_FACTOR,
  DEMO_SPACE_ADVANCE_EVENT,
  DEMO_STACK_PORTS,
  DEMO_STATE_EVENT,
  consumeActAutostart,
  countdownState,
  demoActFromLocation,
  disableDemoMode,
  dispatchDemoSpaceAdvance,
  enableDemoMode,
  getDemoMode,
  getDemoPace,
  getDemoStepIndex,
  getTimerStartedAt,
  isDemoMode,
  isDemoPort,
  isDemoStack,
  pacedMs,
  requestActAutostart,
  resetTimer,
  setDemoMode,
  setDemoPace,
  setDemoStepIndex,
  startTimerIfIdle,
} from './demo-mode'

const MODE_KEY = 'fachuan.demo'
const STEP_KEY = 'fachuan.demo.step'
const TIMER_KEY = 'fachuan.demo.timer.startedAt'
const PACE_KEY = 'fachuan.demo.pace'
const AUTOSTART_KEY = 'fachuan.demo.autostart'

/** 演示栈端口：临时把 `window.location` 换成只改了 port 的替身（jsdom 里它是可重定义的） */
function atPort(port: string): () => void {
  const original = window.location
  Object.defineProperty(window, 'location', { value: { ...original, port }, writable: true, configurable: true })
  return () => {
    Object.defineProperty(window, 'location', { value: original, writable: true, configurable: true })
  }
}

/** 把地址栏换成 `search`（空串 = 无查询参数），供 `demoActFromLocation()` 读默认值 */
function setSearch(search: string): void {
  window.history.replaceState({}, '', search === '' ? '/' : `/${search}`)
}

const listeners: Array<[string, EventListener]> = []
function listen(event: string): ReturnType<typeof vi.fn> {
  const spy = vi.fn()
  window.addEventListener(event, spy)
  listeners.push([event, spy as unknown as EventListener])
  return spy
}

beforeEach(() => {
  window.sessionStorage.clear()
  window.localStorage.clear()
  setSearch('')
})

afterEach(() => {
  while (listeners.length > 0) {
    const [event, spy] = listeners.pop()!
    window.removeEventListener(event, spy)
  }
  vi.restoreAllMocks()
  window.sessionStorage.clear()
  window.localStorage.clear()
})

describe('端口白名单：演示栈判定（白名单之外一律不算）', () => {
  it('默认的非演示端口（jsdom 3000）不算演示栈', () => {
    expect(isDemoPort()).toBe(false)
    expect(isDemoStack()).toBe(false)
  })

  it('白名单里每个端口都认，加白名单时不用再改测试', () => {
    for (const port of DEMO_STACK_PORTS) {
      const restore = atPort(port)
      try {
        expect(isDemoPort()).toBe(true)
        expect(isDemoStack()).toBe(true)
      } finally {
        restore()
      }
    }
  })

  it('5091 / 5093 / 5090 都不算：被 nginx、仿真机、日常 dev 栈占着，误判会静默 auto-login', () => {
    for (const port of ['5090', '5091', '5093']) {
      const restore = atPort(port)
      try {
        expect(isDemoPort()).toBe(false)
      } finally {
        restore()
      }
    }
  })

  it('isDemoStack 额外认 sessionStorage 里的演示模式（非演示端口上也能开演示）', () => {
    window.sessionStorage.setItem(MODE_KEY, '1')
    expect(isDemoPort()).toBe(false)
    expect(isDemoStack()).toBe(true)
  })

  it('sessionStorage 读不了时 isDemoStack 当作「不是演示栈」，不抛', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(isDemoStack()).toBe(false)
  })
})

describe('演示模式：getDemoMode 归一化', () => {
  it('没存过 → off', () => {
    expect(getDemoMode()).toBe('off')
    expect(isDemoMode()).toBe(false)
  })

  it('历史值 `1` 与 `step` 都归一成 step（老版本存的是 1）', () => {
    window.sessionStorage.setItem(MODE_KEY, '1')
    expect(getDemoMode()).toBe('step')
    window.sessionStorage.setItem(MODE_KEY, 'step')
    expect(getDemoMode()).toBe('step')
  })

  it('auto / live 原样返回，isDemoMode 为真', () => {
    window.sessionStorage.setItem(MODE_KEY, 'auto')
    expect(getDemoMode()).toBe('auto')
    expect(isDemoMode()).toBe(true)
    window.sessionStorage.setItem(MODE_KEY, 'live')
    expect(getDemoMode()).toBe('live')
  })

  it('不认识的值 → off（旧版本/手改存储不冒充演示模式）', () => {
    window.sessionStorage.setItem(MODE_KEY, 'yes-please')
    expect(getDemoMode()).toBe('off')
  })

  it('存储读不了 → off', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(getDemoMode()).toBe('off')
  })
})

describe('演示模式：写入与关闭', () => {
  it('step 落成历史值 `1`（兼容旧读法），并广播状态变化', () => {
    const changed = listen(DEMO_STATE_EVENT)
    setDemoMode('step')
    expect(window.sessionStorage.getItem(MODE_KEY)).toBe('1')
    expect(changed).toHaveBeenCalledTimes(1)
  })

  it('auto / live 原样落盘', () => {
    setDemoMode('auto')
    expect(window.sessionStorage.getItem(MODE_KEY)).toBe('auto')
    setDemoMode('live')
    expect(window.sessionStorage.getItem(MODE_KEY)).toBe('live')
  })

  it('off 同时清掉模式与步号（否则下一个人打开停在上次的第 12 步）', () => {
    setDemoMode('live')
    setDemoStepIndex(11)
    disableDemoMode()
    expect(window.sessionStorage.getItem(MODE_KEY)).toBeNull()
    expect(window.sessionStorage.getItem(STEP_KEY)).toBeNull()
    expect(getDemoMode()).toBe('off')
  })

  it('enableDemoMode：从 off 打开到 step', () => {
    enableDemoMode()
    expect(getDemoMode()).toBe('step')
  })

  it('enableDemoMode：已经是 auto 时不被降级回 step', () => {
    setDemoMode('auto')
    enableDemoMode()
    expect(getDemoMode()).toBe('auto')
  })

  it('存储写不了时静默退化（隐私模式不炸页面）', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    expect(() => setDemoMode('step')).not.toThrow()
    expect(getDemoMode()).toBe('off')
  })
})

describe('步号', () => {
  it('没存过 → 0', () => {
    expect(getDemoStepIndex()).toBe(0)
  })

  it('写入时向下取整并夹到 ≥0（负数步号会让 DEMO_STEPS[-1] 变 undefined）', () => {
    setDemoStepIndex(3.9)
    expect(window.sessionStorage.getItem(STEP_KEY)).toBe('3')
    setDemoStepIndex(-5)
    expect(window.sessionStorage.getItem(STEP_KEY)).toBe('0')
  })

  it('存了非法值 / 负数 → 读回 0', () => {
    window.sessionStorage.setItem(STEP_KEY, 'abc')
    expect(getDemoStepIndex()).toBe(0)
    window.sessionStorage.setItem(STEP_KEY, '-2')
    expect(getDemoStepIndex()).toBe(0)
  })

  it('写步号也广播状态变化（挂着的演示控件据此重算）', () => {
    const changed = listen(DEMO_STATE_EVENT)
    setDemoStepIndex(4)
    expect(changed).toHaveBeenCalledTimes(1)
    expect(getDemoStepIndex()).toBe(4)
  })

  it('存储读不了 → 0；写不了 → 不抛', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(getDemoStepIndex()).toBe(0)
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    expect(() => setDemoStepIndex(2)).not.toThrow()
  })
})

describe('4:55 倒计时起点', () => {
  it('没起表 / 空串 / 0 / 非法值一律 null', () => {
    expect(getTimerStartedAt()).toBeNull()
    window.localStorage.setItem(TIMER_KEY, '')
    expect(getTimerStartedAt()).toBeNull()
    window.localStorage.setItem(TIMER_KEY, '0')
    expect(getTimerStartedAt()).toBeNull()
    window.localStorage.setItem(TIMER_KEY, 'yesterday')
    expect(getTimerStartedAt()).toBeNull()
  })

  it('起表只写一次：第二次 startTimerIfIdle 返回原起点', () => {
    const first = startTimerIfIdle(1_700_000_000_000)
    expect(first).toBe(1_700_000_000_000)
    expect(window.localStorage.getItem(TIMER_KEY)).toBe('1700000000000')
    expect(startTimerIfIdle(1_700_000_060_000)).toBe(1_700_000_000_000)
  })

  it('起表与复位都广播状态变化（右下角胶囊靠它重画）', () => {
    const changed = listen(DEMO_STATE_EVENT)
    startTimerIfIdle(1_700_000_000_000)
    expect(changed).toHaveBeenCalledTimes(1)
    resetTimer()
    expect(changed).toHaveBeenCalledTimes(2)
    expect(getTimerStartedAt()).toBeNull()
  })

  it('存储写不了时仍返回本次传入的 now（这一次会话内照常走表）', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    expect(startTimerIfIdle(1_700_000_000_000)).toBe(1_700_000_000_000)
  })

  it('存储读不了 → null（隐私模式当作没起表）', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(getTimerStartedAt()).toBeNull()
  })

  it('隐私模式下 countdownState 仍给满额 04:55（读不了存储不等于超时）', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(countdownState()).toEqual({ remaining: DEMO_COUNTDOWN_SECONDS, started: false })
  })
})

describe('开场页 autostart：读一次就删', () => {
  it('默认写第 1 幕，读回一次；第二次已是空', () => {
    requestActAutostart()
    expect(window.sessionStorage.getItem(AUTOSTART_KEY)).toBe('1')
    expect(consumeActAutostart()).toBe(1)
    expect(window.sessionStorage.getItem(AUTOSTART_KEY)).toBeNull()
    expect(consumeActAutostart()).toBeNull()
  })

  it('可以指定幕号（以后「从归档开始看」只改这一页）', () => {
    requestActAutostart(6)
    expect(consumeActAutostart()).toBe(6)
  })

  it('存了非法值：读一次即删，返回 null（当没要求，不 clamp 到最后一幕）', () => {
    window.sessionStorage.setItem(AUTOSTART_KEY, 'act-six')
    expect(consumeActAutostart()).toBeNull()
    expect(window.sessionStorage.getItem(AUTOSTART_KEY)).toBeNull()
  })

  it('存储被禁用：写静默忽略、读返回 null', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    expect(() => requestActAutostart()).not.toThrow()
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(consumeActAutostart()).toBeNull()
  })
})

describe('地址栏 ?demoAct=N', () => {
  it('0 是合法值（回到开场封面），不做「非正数即非法」', () => {
    expect(demoActFromLocation('?demoAct=0')).toBe(0)
  })

  it('1–7 原样解析，其它参数不影响', () => {
    expect(demoActFromLocation('?foo=1&demoAct=5')).toBe(5)
  })

  it('没有 demoAct / 非法 / 负数 / 空查询一律 null（不 clamp，也不猜）', () => {
    expect(demoActFromLocation('?foo=1')).toBeNull()
    expect(demoActFromLocation('?demoAct=abc')).toBeNull()
    expect(demoActFromLocation('?demoAct=-1')).toBeNull()
    expect(demoActFromLocation('')).toBeNull()
  })

  it('不传参时读地址栏（刷新页面后仍能命中 ?demoAct=3）', () => {
    setSearch('?demoAct=3')
    expect(demoActFromLocation()).toBe(3)
  })
})

describe('慢放档位与全局事件', () => {
  it('倍率表就是「时长倍数」：slow=2 / normal=1 / fast=0.5', () => {
    expect(DEMO_PACE_FACTOR.slow).toBe(2)
    expect(DEMO_PACE_FACTOR.normal).toBe(1)
    expect(DEMO_PACE_FACTOR.fast).toBe(0.5)
    expect(pacedMs(2_200)).toBe(2_200)
  })

  it('非演示端口读 localStorage 里的档位', () => {
    window.localStorage.setItem(PACE_KEY, 'slow')
    expect(getDemoPace()).toBe('slow')
    window.localStorage.setItem(PACE_KEY, 'fast')
    expect(getDemoPace()).toBe('fast')
    expect(pacedMs(2_200, getDemoPace())).toBe(1_100)
  })

  it('演示栈固定 fast（2026-12-04 起），连 localStorage 都不看（旧键值不该偷偷生效）', () => {
    window.localStorage.setItem(PACE_KEY, 'slow')
    const restore = atPort('5092')
    try {
      expect(getDemoPace()).toBe('fast')
    } finally {
      restore()
    }
  })

  it('非法档位 / 存储读不了 → normal', () => {
    window.localStorage.setItem(PACE_KEY, 'ludicrous')
    expect(getDemoPace()).toBe('normal')
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(getDemoPace()).toBe('normal')
  })

  it('setDemoPace 落盘并广播；存储写不了也不抛', () => {
    const changed = listen(DEMO_STATE_EVENT)
    setDemoPace('fast')
    expect(window.localStorage.getItem(PACE_KEY)).toBe('fast')
    expect(changed).toHaveBeenCalledTimes(1)
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    expect(() => setDemoPace('slow')).not.toThrow()
  })

  it('dispatchDemoSpaceAdvance 派发的是空格推进事件（控制台与外部脚本共用同一个动作）', () => {
    const advance = listen(DEMO_SPACE_ADVANCE_EVENT)
    dispatchDemoSpaceAdvance()
    expect(advance).toHaveBeenCalledTimes(1)
  })
})
