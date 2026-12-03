// @vitest-environment jsdom
/**
 * 控制台页面**兜底分支**的残差（渲染冒烟见 `DemoConsolePage.dom.test.tsx`，
 * 步进 / 快捷键 / auto / run 步见 `DemoConsolePage.interactions.dom.test.tsx`；本文件不重跑它们）。
 *
 * ## 这里补的是「主路径都对」之后仍然会咬人的四种情形
 *
 * 1. **手打坏的 `?step=`**：地址栏是主持人现场救场唯一的输入口（`?step=12` 直接跳某一幕），
 *    手滑打成 `?step=999` / `?step=abc` / `?step=-3` 都不能白屏、也不许被 clamp 到末步
 *    （末步是收尾开源页，静默演完最后一场比报错更糟）。约定是**回落**到 sessionStorage
 *    里的步号，与 `demo-mode.parseActNo` 的「非法一律当没要求、不 clamp」同一口径。
 * 2. **富文本里敲 → 不许被步进抢**：`isTypingTarget` 除 INPUT/TEXTAREA/SELECT 还认
 *    `isContentEditable`（起诉状正文、意见栏都是 contenteditable）。jsdom 不实现
 *    `isContentEditable`，所以这里按浏览器语义补上该属性再打键。
 * 3. **无关按键不许被全局 keydown 吞**：`q` / `Tab` / `Enter` 既不推进也不 `preventDefault`
 *    ——`preventDefault` 一多，页面上别的输入控件就哑了。对照组钉住「认的键确实会拦」。
 * 4. **StrictMode 双挂载**：React 开发期 effect 会跑两遍。第 3 步是
 *    「先 `generate_contract`、再 `oa_filing`」的 run 步，双挂载若重复触发，彩排里同一份
 *    委托代理合同会被生成两遍（后端日志与 OA 案号都会对不上）。
 *
 * ## 结构上测不到的 7 个分支（不改源码无法执行，报告里已列原因）
 *
 * - L49 `typeof window !== 'undefined'` 的 false 侧：本文件必须是 jsdom 环境（`.dom.` 命名），
 *   真 SSR 需要 node 环境文件；
 * - L80 `DEMO_STEPS[stepIdx] ?? DEMO_STEPS[0]` 的兜底：`stepIdx` 只来自 `initialStepIndex`
 *   （`Math.min(getDemoStepIndex(), len-1)`，而 `getDemoStepIndex` 已把负数/NaN 归 0）与
 *   `executeStep` 的 clamp，恒在 `[0, 16]` 内；
 * - L143 `if (!step) return`：同上，`DEMO_STEPS[clamped]` 恒存在；
 * - L249 `if (foundIdx >= 0)` 的 false 侧：`STATIONS` 里 10 站**每站都有步**，
 *   `jumpToStation` 的入参只来自左侧轨道，`findIndex` 不可能返回 -1；
 * - L255 `currentStation.id === 'prep' ? '/{packId}'`：prep 站只有第 1 步，那一步自带
 *   `routeTemplate`，`directHref` 永远走不到站 `path` 这一支；
 * - L256 `currentStation.id === 'project' ? '/'`：能走到第三层三元的只有 `path: null` 的
 *   ④ AI 起草 / ⑩ MCP 工具面，而 project 站 `path` 非空；
 * - L382 `currentStation.kind === 'skip'`：`STATIONS` 10 站 **kind 全是 `'scene'`**，
 *   `SkipCard` 目前是死代码。
 *
 * 后端接口全部 mock（单测不联网）；`window.location.assign` 用替身（jsdom 不实现导航）。
 */

import { StrictMode } from 'react'

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoConsolePage } from './DemoConsolePage'
import { DEFAULT_DEMO_CONTEXT, type DemoContext } from './demo-api'
import { disableDemoMode, getDemoMode, setDemoStepIndex } from './demo-mode'
import { DEMO_STEPS } from './stations'

const demoApi = vi.hoisted(() => ({
  fetchDemoContext: vi.fn(),
  runDemoActionWithFallback: vi.fn(),
  fetchFinalArchivePdfUrl: vi.fn(),
}))
vi.mock('./demo-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./demo-api')>()
  return {
    ...actual,
    fetchDemoContext: demoApi.fetchDemoContext,
    runDemoActionWithFallback: demoApi.runDemoActionWithFallback,
    fetchFinalArchivePdfUrl: demoApi.fetchFinalArchivePdfUrl,
  }
})

/** 真实存在的上下文（id 不是占位 1，`isDemoContextReady` 才认） */
const READY_CTX: DemoContext = { ...DEFAULT_DEMO_CONTEXT, contract_id: 42, case_id: 7, pack_message_id: 9, court_sms_id: 11 }

/** 把地址栏摆到控制台；`query` 是 `?step=` / `?deck=1` 这类参数 */
function openAt(query: string | null): void {
  window.history.replaceState({}, '', `/demo/litigation${query ?? ''}`)
}

/** jsdom 不实现导航：只替换 assign 的 `window.location` 替身，afterEach 统一还原 */
const restores: Array<() => void> = []
function stubNavigation(): { assign: ReturnType<typeof vi.fn> } {
  const assign = vi.fn()
  const original = window.location
  Object.defineProperty(window, 'location', { value: { ...original, assign }, writable: true, configurable: true })
  restores.push(() => {
    Object.defineProperty(window, 'location', { value: original, writable: true, configurable: true })
  })
  return { assign }
}

/** 冲干净挂载后的异步链（fetch 上下文 → setState → 重渲染）：只走微任务，不动真实时间 */
async function flush(): Promise<void> {
  await act(async () => {})
}

/** 步号徽章形如「第 12 / 17 步」 */
function stepBadge(stepNo: number): string {
  return `第 ${stepNo} / ${DEMO_STEPS.length} 步`
}

beforeEach(() => {
  disableDemoMode()
  demoApi.fetchDemoContext.mockResolvedValue(READY_CTX)
  demoApi.fetchFinalArchivePdfUrl.mockResolvedValue(null)
  demoApi.runDemoActionWithFallback.mockImplementation((action: string) =>
    Promise.resolve({
      success: true,
      action,
      elapsed_ms: 12,
      summary: `${action} 完成`,
      case_number: 'OA-2026-0418',
      filename: '委托代理合同.docx',
    }),
  )
})

afterEach(() => {
  while (restores.length > 0) restores.pop()!()
  window.history.replaceState({}, '', '/')
  vi.clearAllMocks()
  disableDemoMode()
})

describe('DemoConsolePage：手打坏的 ?step= 一律回落，不白屏也不 clamp 到末步', () => {
  it('非数字 / 越界 / 负数都退到 sessionStorage 里的步号（末步是收尾页，不许静默演到那儿）', async () => {
    for (const raw of ['abc', '999', '-3']) {
      setDemoStepIndex(4)
      openAt(`?step=${raw}`)
      const view = render(<DemoConsolePage />)
      await flush()
      // 回落的是「遥控条推进到的那一幕」（第 5 步），不是第 1 步、也不是末步
      expect(screen.getByText(stepBadge(5))).toBeTruthy()
      view.unmount()
    }
  })
})

describe('DemoConsolePage：富文本（contenteditable）里敲字不许被步进抢', () => {
  it('起诉状正文那种 contenteditable 里按 → / ← 都不推进；同样的键从 window 出发才会推进', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(
      <>
        <div data-testid="rich-editor" contentEditable suppressContentEditableWarning>
          民 事 起 诉 状
        </div>
        <DemoConsolePage />
      </>,
    )
    await flush()

    // jsdom 不实现 isContentEditable（HTMLElement.prototype 上没有这个属性），
    // 按浏览器语义补上：contenteditable 元素上 isContentEditable 为 true
    const editor = screen.getByTestId('rich-editor')
    Object.defineProperty(editor, 'isContentEditable', { value: true })

    fireEvent.keyDown(editor, { key: 'ArrowRight' })
    fireEvent.keyDown(editor, { key: 'ArrowLeft' })
    await flush()
    expect(nav.assign).not.toHaveBeenCalled()
    expect(screen.getByText(stepBadge(1))).toBeTruthy()

    // 对照组：同一个按键从 window 出发就被步进接住 —— 证明上面「没动」是因为目标在富文本里，
    // 而不是事件根本没冒泡到 window 的监听上
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    await flush()
    expect(nav.assign).toHaveBeenCalledWith('/material-prep/9?demoAction=new-project')
  })
})

describe('DemoConsolePage：无关按键不许被全局 keydown 吞掉', () => {
  it('q / Tab / Enter 既不推进也不 preventDefault；认的键（→）才拦', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    for (const key of ['q', 'Tab', 'Enter']) {
      const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
      act(() => {
        window.dispatchEvent(event)
      })
      expect(event.defaultPrevented).toBe(false)
    }
    await flush()
    expect(nav.assign).not.toHaveBeenCalled()
    expect(screen.getByText(stepBadge(1))).toBeTruthy()
    expect(getDemoMode()).toBe('step')

    // 对照：控制台认的键确实会 preventDefault（否则浏览器默认行为会跟演示步进打架）
    const handled = new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true })
    act(() => {
      window.dispatchEvent(handled)
    })
    await flush()
    expect(handled.defaultPrevented).toBe(true)
  })
})

describe('DemoConsolePage：StrictMode 双挂载', () => {
  it('开发期 effect 跑两遍也不重复打后端：第 3 步仍只生成一次合同 + 立案一次', async () => {
    openAt('?step=2')
    render(
      <StrictMode>
        <DemoConsolePage />
      </StrictMode>,
    )
    await flush()

    // 双挂载下上下文会被拉两次（React 已知行为），但业务动作必须只走一遍
    expect(demoApi.fetchDemoContext).toHaveBeenCalledTimes(2)
    expect(demoApi.runDemoActionWithFallback.mock.calls.map(([action]) => action)).toEqual([
      'generate_contract',
      'oa_filing',
    ])
    expect(screen.getByText(stepBadge(3))).toBeTruthy()
  })
})
