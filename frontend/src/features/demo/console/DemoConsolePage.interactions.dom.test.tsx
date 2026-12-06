// @vitest-environment jsdom
/**
 * 控制台的**步进引擎与快捷键**（渲染冒烟在 `DemoConsolePage.dom.test.tsx`，这里不重复）。
 *
 * ## 为什么这些断言值得存在
 *
 * 控制台是主持人在台上唯一会碰的界面，它出错的方式都很具体：
 *
 * 1. **上下文没就绪就按回车**：`executeStep` 必须把目标步挂进 `pendingStepRef` 并**原地等**，
 *    就绪后立刻补执行。少了这一等，会用占位 id（contract/case/pack = 1）拼出 `/projects/1`，
 *    现场点下去就是 404 空包——这条实测踩到过，所以单独钉。
 * 2. **取不到上下文必须显式报警**：`role="alert"` 那一条是主持人唯一能看到的「数据没 seed」。
 * 3. **auto 模式只在控制台内自动播**：下一步是真页面就自动暂停并给出提示；
 *    下一步不存在（最后一步）就立刻关掉，不许空转。
 * 4. **run 步只打一次后端**：进出同一步不许重复触发 `generate_contract` + `oa_filing`，
 *    否则彩排里同一份合同会被生成两遍（后端日志就会对不上）。
 * 5. **快捷键边界**：`→ / ← / A / L / Esc` 在输入框里、带修饰键时一律不抢；
 *    首尾步不许越界。
 * 6. **`?deck=1` 是同一路由的分流**：放映单是现场第一个打开的页面，绝不能 404。
 *
 * 后端接口全部 mock（单测不联网）；`window.location.assign` 用替身（jsdom 不实现导航）。
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoConsolePage } from './DemoConsolePage'
import { DEFAULT_DEMO_CONTEXT, DEMO_CONTEXT_MISSING_MESSAGE, type DemoContext } from './demo-api'
import { DEMO_SPACE_ADVANCE_EVENT, disableDemoMode, getDemoMode, getDemoStepIndex, setDemoStepIndex } from './demo-mode'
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

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

/** 冲干净挂载后的异步链（fetch 上下文 → setState → 重渲染）：只走微任务，不动真实时间 */
async function flush(): Promise<void> {
  await act(async () => {})
}

/** 假定时器下推进 `ms`（不依赖真实时间） */
async function tick(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

function nextButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: /下一步/ }) as HTMLButtonElement
}

function prevButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: /上一步/ }) as HTMLButtonElement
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
  vi.useRealTimers()
  vi.clearAllMocks()
  disableDemoMode()
})

describe('DemoConsolePage：入口与初始步号', () => {
  it('?step=<0-based> 直达那一步', async () => {
    openAt('?step=2')
    render(<DemoConsolePage />)
    await flush()
    expect(screen.getByText(`第 3 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })

  it('没有 ?step 时回落到 sessionStorage 里的步号（真页面上按空格回到控制台）', async () => {
    setDemoStepIndex(2)
    openAt(null)
    render(<DemoConsolePage />)
    await flush()
    expect(screen.getByText(`第 3 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })

  it('?deck=1 走同一路由的另一面：放映单（不新开一条会 404 的路由）', async () => {
    openAt('?deck=1')
    render(<DemoConsolePage />)
    await flush()
    expect(screen.getByRole('heading', { name: '诉讼线演示 · 放映单' })).toBeTruthy()
    // 放映单的每条链接都用实时 id 拼，不是写死的 /projects/1
    expect(screen.getAllByRole('link', { name: /预处理 · 收到 45 页乱序扫描件/ })[0]?.getAttribute('href')).toBe(
      '/material-prep/9?demoFlow=preprocess',
    )
  })
})

describe('DemoConsolePage：上下文就绪前不许拿占位 id 拼路由', () => {
  it('取不到上下文：顶部显式报警（role=alert），不静默用 1,1,1', async () => {
    demoApi.fetchDemoContext.mockResolvedValue(null)
    openAt('?step=0')
    render(<DemoConsolePage />)
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain(DEMO_CONTEXT_MISSING_MESSAGE)
  })

  it('上下文就绪：不报警，「进入真实产品页」用真实 pack id', async () => {
    openAt('?step=0')
    render(<DemoConsolePage />)
    await flush()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('link', { name: /进入真实产品页/ }).getAttribute('href')).toBe(
      '/material-prep/9?demoFlow=preprocess',
    )
  })

  it('上下文没回来就按「下一步」：先挂起，就绪后立刻补执行那一步（不 404 到 /projects/1）', async () => {
    const slow = deferred<DemoContext>()
    demoApi.fetchDemoContext.mockReturnValue(slow.promise)
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(nextButton())
    await flush()
    // 仍停在第 1 步：没有就拿占位 id 拼 /material-prep/1
    expect(screen.getByText(`第 1 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
    expect(nav.assign).not.toHaveBeenCalled()

    await act(async () => {
      slow.resolve(READY_CTX)
    })
    expect(nav.assign).toHaveBeenCalledWith('/material-prep/9?demoAction=new-project')
    expect(screen.getByText(`第 2 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })
})

describe('DemoConsolePage：步进与首尾边界', () => {
  it('「下一步」跨站跳到真页面：整页 assign 到模板解析后的路由', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(nextButton())
    await flush()
    expect(nav.assign).toHaveBeenCalledWith('/material-prep/9?demoAction=new-project')
    expect(getDemoStepIndex()).toBe(1)
  })

  it('空间键（全局事件）与控制台的「下一步」是同一个动作', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    act(() => {
      window.dispatchEvent(new CustomEvent(DEMO_SPACE_ADVANCE_EVENT))
    })
    await flush()
    expect(nav.assign).toHaveBeenCalledWith('/material-prep/9?demoAction=new-project')
  })

  it('最后一步：→ / 空格不再推进（不会把步号推到 17 之后）', async () => {
    openAt(`?step=${DEMO_STEPS.length - 1}`)
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.keyDown(window, { key: 'ArrowRight' })
    act(() => {
      window.dispatchEvent(new CustomEvent(DEMO_SPACE_ADVANCE_EVENT))
    })
    await flush()
    expect(nav.assign).not.toHaveBeenCalled()
    expect(screen.getByText(`第 ${DEMO_STEPS.length} / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })

  it('第 1 步：← 不再回退（不会出现负步号）', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.keyDown(window, { key: 'ArrowLeft' })
    await flush()
    expect(nav.assign).not.toHaveBeenCalled()
    expect(screen.getByText(`第 1 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })

  it('← 是「留在控制台里退一步」：不整页跳（否则退一步就白屏重载）', async () => {
    openAt('?step=5')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.keyDown(window, { key: 'ArrowLeft' })
    await flush()
    expect(nav.assign).not.toHaveBeenCalled()
    expect(screen.getByText(`第 5 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })
})

describe('DemoConsolePage：站导航（左侧演出轨道）', () => {
  it('点站名跳到该站第一步；点站内某一步直达那一步', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: /③ 合同与 OA · 36 秒/ }))
    await flush()
    expect(screen.getByText(/③ 合同与 OA · #3/)).toBeTruthy()

    // 该站展开的步列表里点第 4 步（真页面步）→ 整页跳到真实项目列表
    fireEvent.click(screen.getByRole('button', { name: /04.*OA 案号自动回填机器人/ }))
    await flush()
    expect(nav.assign).toHaveBeenCalledWith('/projects?oaBot=1')
  })
})

describe('DemoConsolePage：auto 模式只在控制台内自动播', () => {
  it('下一步是真页面：自动暂停并说明原因（不把人扔到真页面上不管）', async () => {
    openAt('?step=0')
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: /Auto 控制台/ }))
    await flush()
    expect(screen.getByText(/为真页面，auto 已自动暂停/)).toBeTruthy()
    // 已经自动关掉了：按钮回到未运行的文案
    expect(screen.getByRole('button', { name: /Auto 控制台/ })).toBeTruthy()
  })

  it('下一步是控制台内的步：3.2 秒后自动推进一格', async () => {
    vi.useFakeTimers()
    // 第 12 步（真页面）→ 第 13 步（run：微信桥接）属于控制台内的步
    openAt('?step=11')
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: /Auto 控制台/ }))
    await tick(3_199)
    expect(screen.getByText(`第 12 / ${DEMO_STEPS.length} 步`)).toBeTruthy()

    await tick(1)
    expect(screen.getByText(`第 13 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
    expect(demoApi.runDemoActionWithFallback).toHaveBeenCalledWith('court_sms_bridge')
  })

  it('已经在最后一步：auto 立即关掉，不空转', async () => {
    openAt(`?step=${DEMO_STEPS.length - 1}`)
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: /Auto 控制台/ }))
    await flush()
    expect(screen.getByRole('button', { name: /Auto 控制台/ })).toBeTruthy()
    expect(screen.queryByText(/为真页面/)).toBeNull()
  })
})

describe('DemoConsolePage：run 步只打一次后端', () => {
  it('落到 run 步自动跑「先出合同、再回填案号」，进出同一步不重复触发', async () => {
    // 第 3 步（index 2）是 oa-contract-filing：业务上必须先生成合同、再派 BOT 立案
    openAt('?step=2')
    render(<DemoConsolePage />)
    await flush()
    expect(demoApi.runDemoActionWithFallback).toHaveBeenNthCalledWith(1, 'generate_contract')
    expect(demoApi.runDemoActionWithFallback).toHaveBeenNthCalledWith(2, 'oa_filing')
    // 运行结果回填到面板文案上（主持人据此念「合同已生成」）
    expect(await screen.findByRole('button', { name: /已生成：委托代理合同.docx/ })).toBeTruthy()

    fireEvent.click(prevButton())
    await flush()
    fireEvent.click(nextButton())
    await flush()
    // 回到同一步只允许 executeStep 再跑一遍，effect 不许叠第二轮
    expect(demoApi.runDemoActionWithFallback).toHaveBeenCalledTimes(4)
  })

  it('面板上的按钮能单独触发一次动作（真页面上的「执行四步桥接」）', async () => {
    // 第 13 步（index 12）是微信桥接的 run 步：进页面会自动跑一次，按钮仍要能再手动触发一次
    openAt('?step=12')
    render(<DemoConsolePage />)
    await flush()
    const before = demoApi.runDemoActionWithFallback.mock.calls.length

    fireEvent.click(screen.getByRole('button', { name: /执行四步桥接/ }))
    await flush()
    expect(demoApi.runDemoActionWithFallback.mock.calls.length).toBe(before + 1)
    expect(demoApi.runDemoActionWithFallback).toHaveBeenLastCalledWith('court_sms_bridge')
  })

  it('归档站的「打开 Final PDF」：没取到卷宗就什么都不打开（不开空窗口）', async () => {
    openAt('?step=13')
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: /打开 Final PDF/ }))
    await waitFor(() => expect(demoApi.fetchFinalArchivePdfUrl).toHaveBeenCalledTimes(1))
    expect(open).not.toHaveBeenCalled()
    open.mockRestore()
  })
})

describe('DemoConsolePage：快捷键边界', () => {
  it('A 切 auto、Esc 收回单步模式', async () => {
    // 第 12 步的下一步是控制台内的 run 步，auto 能真的跑起来（第 1 步会立刻自动暂停）
    openAt('?step=11')
    render(<DemoConsolePage />)
    await flush()

    fireEvent.keyDown(window, { key: 'a' })
    await flush()
    expect(screen.getByRole('button', { name: /Auto 运行中/ })).toBeTruthy()

    fireEvent.keyDown(window, { key: 'Escape' })
    await flush()
    expect(screen.getByRole('button', { name: /Auto 控制台/ })).toBeTruthy()
    expect(getDemoMode()).toBe('step')
    expect(screen.getByText(`第 12 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
  })

  it('L 键进 Live 展厅：先写 live 模式，再整页跳', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.keyDown(window, { key: 'L' })
    expect(getDemoMode()).toBe('live')
    expect(nav.assign).toHaveBeenCalledWith('/demo/live')
  })

  it('带 ⌘ / Ctrl / Alt 的按键不拦（浏览器快捷键优先）', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.keyDown(window, { key: 'ArrowRight', metaKey: true })
    fireEvent.keyDown(window, { key: 'ArrowRight', ctrlKey: true })
    fireEvent.keyDown(window, { key: 'ArrowRight', altKey: true })
    navigateAndExpectNoJump(nav.assign)
  })

  it('输入框 / 文本域 / 下拉里敲 → 都不推进（律师正在填表，不许被演示步进抢走）', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(
      <>
        <input aria-label="备注" />
        <textarea aria-label="意见" />
        <select aria-label="类型">
          <option>甲</option>
        </select>
        <DemoConsolePage />
      </>,
    )
    await flush()

    for (const label of ['备注', '意见', '类型']) {
      fireEvent.keyDown(screen.getByLabelText(label), { key: 'ArrowRight' })
      fireEvent.keyDown(screen.getByLabelText(label), { key: 'ArrowLeft' })
    }
    navigateAndExpectNoJump(nav.assign)
  })

  it('顶部「Live 展厅 (L)」按钮：写 live 模式并整页跳展厅', async () => {
    openAt('?step=0')
    const nav = stubNavigation()
    render(<DemoConsolePage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: /Live 展厅 \(L\)/ }))
    expect(getDemoMode()).toBe('live')
    expect(nav.assign).toHaveBeenCalledWith('/demo/live')
  })
})

describe('DemoConsolePage：真实产品页入口按站点类型拼路由', () => {
  it('项目步用 contractId；法院步用 caseId；没有真页面可进的站不显示入口', async () => {
    // 第 3 步（index 2）在 ③ 合同与 OA 站：站路由里没有占位符，直接照抄
    openAt('?step=2')
    const first = render(<DemoConsolePage />)
    await flush()
    expect(screen.getByRole('link', { name: /进入真实产品页/ }).getAttribute('href')).toBe('/projects?oaBot=1')
    first.unmount()

    // 第 11 步（index 10）在 ⑦ 一张网立案站：/projects/1?demoSection=court → 换成真实 caseId
    openAt('?step=10')
    const second = render(<DemoConsolePage />)
    await flush()
    expect(screen.getByRole('link', { name: /进入真实产品页/ }).getAttribute('href')).toBe('/projects/7?demoSection=court')
    second.unmount()

    // 第 16 步（index 15）是 ⑩ MCP 工具面：没有对应的真页面，入口整条不显示
    openAt('?step=15')
    render(<DemoConsolePage />)
    await flush()
    expect(screen.queryByRole('link', { name: /进入真实产品页/ })).toBeNull()
    expect(screen.getByRole('heading', { name: 'MCP 工具面' })).toBeTruthy()
  })
})

describe('McpSurfacePanel：只留在控制台里的 backstage 页', () => {
  it('数字与工具名都是真的（450 条注册 + 真实工具名 + make mcp-verify 口径）', async () => {
    openAt('?step=15')
    render(<DemoConsolePage />)
    await flush()

    expect(screen.getByText('450')).toBeTruthy()
    expect(screen.getByText('list_cases')).toBeTruthy()
    expect(screen.getByText('create_full_case')).toBeTruthy()
    expect(screen.getByText('… 其余 442 个同构注册')).toBeTruthy()
    // 「线上核对只认一条命令」的边界说明必须留在页面上，不许改成自数一遍
    expect(screen.getAllByText(/make mcp-verify/).length).toBeGreaterThan(0)
  })
})

/** 守卫类断言收在一处：没发生跳转，且步号没动 */
function navigateAndExpectNoJump(assign: ReturnType<typeof vi.fn>): void {
  expect(assign).not.toHaveBeenCalled()
  expect(screen.getByText(`第 1 / ${DEMO_STEPS.length} 步`)).toBeTruthy()
}
