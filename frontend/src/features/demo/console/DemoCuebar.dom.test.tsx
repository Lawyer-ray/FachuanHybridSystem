// @vitest-environment jsdom
/**
 * 遥控条的渲染契约。
 *
 * ## 为什么非测不可
 *
 * 它挂在 AppShell 上，**对全体用户生效**：一旦 throw，整棵树白屏，而且只在
 * 「演示模式」下才看得出来，平时跑 CI 也发现不了。所以这里钉三条：
 *
 * 1. 演示模式关闭时返回 null —— 平时任何人都不该看到它；
 * 2. 演示模式打开时渲染出当前站与预算；
 * 3. 在控制台路由上返回 null —— 控制台自带站导航，两条导航同场会打架，
 *    而且左右键会把控制台窗口本身 assign 走；
 * 4. 在**任何**演示栈端口上都返回 null（`DEMO_STACK_PORTS` 循环断言）——
 *    那里由 6 幕 actor 的右下角胶囊驱动，两条计数器同场会让观众看混。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DEMO_STEPS } from './stations'
import { DemoCuebar } from './DemoCuebar'
import { DEFAULT_DEMO_CONTEXT, DEMO_CONTEXT_MISSING_MESSAGE, fetchDemoContext, type DemoContext } from './demo-api'
import {
  DEMO_SPACE_ADVANCE_EVENT,
  DEMO_STACK_PORTS,
  disableDemoMode,
  dispatchDemoSpaceAdvance,
  enableDemoMode,
  getDemoMode,
  getDemoStepIndex,
  setDemoMode,
  setDemoStepIndex,
} from './demo-mode'

/**
 * 取上下文一律走替身：真实现会去打后端（单测不联网），而「取到 / 取不到」
 * 是这条遥控带最要紧的两条分支（取不到时下一步会打开空包，必须在条上报警）。
 */
vi.mock('./demo-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./demo-api')>()
  return { ...actual, fetchDemoContext: vi.fn(() => Promise.resolve(null)) }
})

function renderAt(path: string, extra?: React.ReactNode) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      {extra}
      <DemoCuebar />
    </MemoryRouter>,
  )
}

/** 真实存在的演示上下文（id 都不是占位 1，`isDemoContextReady` 才认） */
const READY_CTX: DemoContext = { ...DEFAULT_DEMO_CONTEXT, contract_id: 42, case_id: 7, pack_message_id: 9, court_sms_id: 11 }

/**
 * jsdom 不实现导航：把 `window.location` 换成只替换了 assign/reload 的替身。
 * 依赖它的用例在 `afterEach` 里统一还原（见 `restores`）。
 */
const restores: Array<() => void> = []
function stubNavigation(url?: string): { assign: ReturnType<typeof vi.fn>; reload: ReturnType<typeof vi.fn> } {
  if (url) window.history.replaceState({}, '', url)
  const assign = vi.fn()
  const reload = vi.fn()
  const original = window.location
  Object.defineProperty(window, 'location', { value: { ...original, assign, reload }, writable: true, configurable: true })
  restores.push(() => {
    Object.defineProperty(window, 'location', { value: original, writable: true, configurable: true })
  })
  return { assign, reload }
}

beforeEach(() => {
  disableDemoMode()
})

afterEach(() => {
  while (restores.length > 0) restores.pop()!()
  window.history.replaceState({}, '', '/')
  disableDemoMode()
  vi.mocked(fetchDemoContext).mockReset()
  vi.mocked(fetchDemoContext).mockResolvedValue(null)
})

describe('DemoCuebar', () => {
  it('演示模式关闭时不渲染任何东西（平时所有用户都看不到）', () => {
    const { container } = renderAt('/projects/1')
    expect(container.textContent).toBe('')
  })

  it('step 模式打开时渲染当前步数（1/16）与站名', () => {
    enableDemoMode()
    const { container } = renderAt('/projects/1')
    expect(container.textContent).toContain('预处理')
    expect(container.textContent).toContain(`1/${DEMO_STEPS.length}`)
  })

  it('live 模式下不渲染遥控条（业务页面零演示条视觉干扰）', () => {
    setDemoMode('live')
    const { container } = renderAt('/projects/1')
    expect(container.textContent).toBe('')
  })

  it('在控制台与 live 展厅路由上不渲染', () => {
    enableDemoMode()
    expect(renderAt('/demo/litigation').container.textContent).toBe('')
    expect(renderAt('/demo/live').container.textContent).toBe('')
  })
})

describe('步号反推（主持人手动跳页后遥控条自己对齐）', () => {
  // 为什么要单测这一条：它只在「主持人手动点菜单」这条路径上生效，单靠空格推进的
  // 彩排永远走不到；而它一旦写错，就会把按空格推进的一步反推回去（见组件里的 ref 注释）。
  it('落回已走过的真实页面时，步号按 URL 反推而不是停在旧值', async () => {
    enableDemoMode()
    setDemoStepIndex(5) // 假装主持人已经在第 6 步
    const { container } = renderAt('/projects/42?demoSection=evidence')
    await Promise.resolve()
    expect(container.textContent).toContain(`6/${DEMO_STEPS.length}`)
    expect(getDemoStepIndex()).toBe(5)
  })

  it('query 不同就不算同一步：/projects?oaBot=1 应认领第 4 步（OA 回填机器人）', async () => {
    enableDemoMode()
    setDemoStepIndex(12)
    const { container } = renderAt('/projects?oaBot=1')
    await Promise.resolve()
    expect(container.textContent).toContain(`4/${DEMO_STEPS.length}`)
  })

  it('第 2 步改成在预处理页上开弹窗后，仍能按 URL 认领（query 区分同一路径的两步）', async () => {
    enableDemoMode()
    setDemoStepIndex(8)
    const { container } = renderAt('/material-prep/111?demoAction=new-project')
    await Promise.resolve()
    expect(container.textContent).toContain(`2/${DEMO_STEPS.length}`)
    // 同一个 pathname、但带 demoFlow 的那一条属于第 1 步，不能被第 2 步抢走
    setDemoStepIndex(8)
    const other = renderAt('/material-prep/111?demoFlow=preprocess')
    await Promise.resolve()
    expect(other.container.textContent).toContain(`1/${DEMO_STEPS.length}`)
  })

  it('认领不到任何一步时保持原步号（不退回第 1 步）', async () => {
    enableDemoMode()
    setDemoStepIndex(9)
    const { container } = renderAt('/some/unknown/page')
    await Promise.resolve()
    expect(container.textContent).toContain(`10/${DEMO_STEPS.length}`)
    expect(getDemoStepIndex()).toBe(9)
  })
})

/*
 * ═══ 下面两组为什么非测不可 ═══
 * 遥控条是**挂在 AppShell 上、对全体用户生效**的全局控件，而它的价值全在「下一步按钮
 * 把人带到哪」：目标算错一步，观众看到的就是错页面；`window.location.assign` 用占位 id
 * 拼路由，会直接 404 到一个空项目（实测踩到过）。所以这里逐条钉：
 *   · 步号指针（按钮 / 空格事件 / 方向键）走的是同一条 `navigateToStep`；
 *   · 已经在目标 URL 上时**不重复整页跳**（否则按一下闪一次白屏）；
 *   · 快捷键在输入框里/带修饰键时一律不抢；
 *   · 取不到上下文时条上直接报警，且迟到/已切走的响应不许再报警。
 */

describe('DemoCuebar：演示栈端口上整条隐藏（胶囊已接管驱动线）', () => {
  /*
   * 断言**按 `DEMO_STACK_PORTS` 循环**，不再写死某一个端口：
   * 原来这条只钉了 5095，于是 5096 漏进白名单时测试照旧全绿——用户却在 5096 上看到
   * 左下角这条早该消失的提示栏（2026-12-06 实测）。白名单是唯一真相，测试就得跟着它走。
   */
  it('每个演示端口上即使 step 模式开着也不渲染（一屏两条计数器观众会看混）', () => {
    enableDemoMode()
    const original = window.location
    try {
      for (const port of DEMO_STACK_PORTS) {
        Object.defineProperty(window, 'location', { value: { ...original, port }, writable: true, configurable: true })
        expect(renderAt('/projects/1').container.textContent, `端口 ${port} 上遥控条还在渲染`).toBe('')
      }
    } finally {
      Object.defineProperty(window, 'location', { value: original, writable: true, configurable: true })
    }
  })
})

describe('DemoCuebar：上下文未就绪必须当场报警', () => {
  it('取不到上下文：条上显示统一措辞（下一步会打开空包）', async () => {
    enableDemoMode()
    stubNavigation()
    renderAt('/projects/1')
    expect(await screen.findByText(DEMO_CONTEXT_MISSING_MESSAGE)).toBeTruthy()
  })

  it('上下文就绪：不报警，且用真实 id 拼下一步的 URL', async () => {
    enableDemoMode()
    vi.mocked(fetchDemoContext).mockResolvedValue(READY_CTX)
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    expect(screen.queryByText(DEMO_CONTEXT_MISSING_MESSAGE)).toBeNull()
    // 「下一步」按钮的可访问名是「下一站」（见组件的 aria-label）
    fireEvent.click(screen.getByRole('button', { name: '下一站' }))
    // 第 2 步的模板 /material-prep/{packId}?demoAction=new-project
    expect(nav.assign).toHaveBeenLastCalledWith('/material-prep/9?demoAction=new-project')
  })

  it('切到 live 后迟到的上下文不许报警（切回来不冒「数据未就绪」）', async () => {
    enableDemoMode()
    let resolveSlow: (ctx: DemoContext) => void = () => undefined
    vi.mocked(fetchDemoContext)
      .mockReturnValueOnce(new Promise<DemoContext>((resolve) => (resolveSlow = resolve)))
      .mockResolvedValue(READY_CTX)
    stubNavigation()
    renderAt('/projects/1')

    // live 模式下遥控带整条卸载（alive=false），迟到的响应落到 `if (!alive) return`
    act(() => setDemoMode('live'))
    await act(async () => resolveSlow(READY_CTX))
    expect(screen.queryByRole('region', { name: '演示遥控条' })).toBeNull()

    act(() => setDemoMode('step'))
    await act(async () => {})
    expect(screen.queryByText(DEMO_CONTEXT_MISSING_MESSAGE)).toBeNull()
    expect(screen.getByRole('region', { name: '演示遥控条' })).toBeTruthy()
  })
})

describe('DemoCuebar：推进与导航', () => {
  it('空格推进事件与控制台按的是同一个动作：跳到下一步的落地页并写步号', async () => {
    enableDemoMode()
    vi.mocked(fetchDemoContext).mockResolvedValue(READY_CTX)
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    act(() => dispatchDemoSpaceAdvance())
    expect(nav.assign).toHaveBeenCalledTimes(1)
    expect(nav.assign).toHaveBeenCalledWith('/material-prep/9?demoAction=new-project')
    expect(getDemoStepIndex()).toBe(1)
  })

  it('→ 推进一步、← 退回上一步，两条都拦掉浏览器默认滚动', async () => {
    enableDemoMode()
    vi.mocked(fetchDemoContext).mockResolvedValue(READY_CTX)
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    const right = new KeyboardEvent('keydown', { key: 'ArrowRight', cancelable: true })
    act(() => {
      window.dispatchEvent(right)
    })
    expect(right.defaultPrevented).toBe(true)
    expect(nav.assign).toHaveBeenLastCalledWith('/material-prep/9?demoAction=new-project')
    expect(getDemoStepIndex()).toBe(1)

    const left = new KeyboardEvent('keydown', { key: 'ArrowLeft', cancelable: true })
    act(() => {
      window.dispatchEvent(left)
    })
    expect(left.defaultPrevented).toBe(true)
    expect(nav.assign).toHaveBeenLastCalledWith('/material-prep/9?demoFlow=preprocess')
    expect(getDemoStepIndex()).toBe(0)
  })

  it('目标是控制台内的展示帧 / 执行步：带 step 回控制台无缝衔接（不拼真页面路由）', async () => {
    enableDemoMode()
    // 第 15 步（final-pdf 展示帧）的下一步是第 16 步（MCP 工具面，同为展示帧）
    setDemoStepIndex(14)
    const nav = stubNavigation()
    renderAt('/some/unknown/page')
    await act(async () => {})

    fireEvent.click(screen.getByRole('button', { name: '下一站' }))
    expect(nav.assign).toHaveBeenCalledWith('/demo/litigation?step=15')
    expect(getDemoStepIndex()).toBe(15)
  })

  it('「上一站」按钮退回上一步（第 2 步 → 第 1 步的落地页）', async () => {
    enableDemoMode()
    vi.mocked(fetchDemoContext).mockResolvedValue(READY_CTX)
    setDemoStepIndex(1)
    const nav = stubNavigation()
    renderAt('/some/unknown/page')
    await act(async () => {})

    fireEvent.click(screen.getByRole('button', { name: '上一站' }))
    expect(nav.assign).toHaveBeenCalledWith('/material-prep/9?demoFlow=preprocess')
    expect(getDemoStepIndex()).toBe(0)
  })

  it('已经站在目标 URL 上：不重复整页跳（按一下不闪一次白屏）', async () => {
    enableDemoMode()
    vi.mocked(fetchDemoContext).mockResolvedValue(READY_CTX)
    // 地址栏已经就是第 2 步的落地页，但遥控条还停在 1/17（主持人手改过地址）
    const nav = stubNavigation('/material-prep/9?demoAction=new-project')
    renderAt('/projects/1')
    await act(async () => {})

    fireEvent.click(screen.getByRole('button', { name: '下一站' }))
    expect(nav.assign).not.toHaveBeenCalled()
    expect(getDemoStepIndex()).toBe(1)
  })

  it('第 1 步「上一站」禁用（指针不越界成负数）', async () => {
    enableDemoMode()
    stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})
    expect((screen.getByRole('button', { name: '上一站' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '下一站' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('最后一步「下一站」禁用（不许推到 DEMO_STEPS[17] 这种 undefined）', async () => {
    enableDemoMode()
    setDemoStepIndex(DEMO_STEPS.length - 1)
    stubNavigation()
    const { container } = renderAt('/some/unknown/page')
    await act(async () => {})
    expect((screen.getByRole('button', { name: '下一站' }) as HTMLButtonElement).disabled).toBe(true)
    expect(container.textContent).toContain(`${DEMO_STEPS.length}/${DEMO_STEPS.length}`)
  })

  it('收尾步（stationId=outro 不在站表里）站名回落成「收尾」，不留空', async () => {
    enableDemoMode()
    setDemoStepIndex(DEMO_STEPS.length - 1)
    stubNavigation()
    const { container } = renderAt('/some/unknown/page')
    await act(async () => {})
    expect(container.textContent).toContain('收尾 · 收尾 · 开源成果与复现入口')
  })

  it('「回到控制台」带上当前步号（回到的就是这一面）', async () => {
    enableDemoMode()
    setDemoStepIndex(4)
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    fireEvent.click(screen.getByTitle('回到控制台'))
    expect(nav.assign).toHaveBeenLastCalledWith('/demo/litigation?step=4')
  })

  it('「Live 展厅」按钮：写 live 模式并整页跳展厅', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    fireEvent.click(screen.getByTitle('进入 Live 展厅 (L)'))
    expect(getDemoMode()).toBe('live')
    expect(nav.assign).toHaveBeenLastCalledWith('/demo/live')
  })

  it('「退出演示」：关掉演示模式并整页刷新（回到干净的业务页面）', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    renderAt('/projects/1')

    fireEvent.click(screen.getByRole('button', { name: /退出演示/ }))
    expect(getDemoMode()).toBe('off')
    expect(nav.reload).toHaveBeenCalledTimes(1)
  })
})

describe('DemoCuebar：快捷键不抢输入与修饰键', () => {
  it('输入框/文本域/下拉里敲方向键不动步号（律师正在填表）', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    const { container } = renderAt(
      '/projects/1',
      <>
        <input aria-label="备注" />
        <textarea aria-label="意见" />
        <select aria-label="类型">
          <option>甲</option>
        </select>
      </>,
    )
    await act(async () => {})

    for (const label of ['备注', '意见', '类型']) {
      fireEvent.keyDown(screen.getByLabelText(label), { key: 'ArrowRight' })
      fireEvent.keyDown(screen.getByLabelText(label), { key: 'ArrowLeft' })
    }
    expect(nav.assign).not.toHaveBeenCalled()
    expect(container.textContent).toContain(`1/${DEMO_STEPS.length}`)
  })

  it('带 ⌘ / Ctrl / Alt 的方向键不拦（那是浏览器与系统的快捷键）', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    fireEvent.keyDown(window, { key: 'ArrowRight', metaKey: true })
    fireEvent.keyDown(window, { key: 'ArrowRight', ctrlKey: true })
    fireEvent.keyDown(window, { key: 'ArrowRight', altKey: true })
    expect(nav.assign).not.toHaveBeenCalled()
  })

  it('L 键：先写 live 模式再跳展厅（按钮与快捷键是同一条动作）', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    renderAt('/projects/1')
    await act(async () => {})

    const key = new KeyboardEvent('keydown', { key: 'L', cancelable: true })
    act(() => {
      window.dispatchEvent(key)
    })
    expect(key.defaultPrevented).toBe(true)
    expect(getDemoMode()).toBe('live')
    expect(nav.assign).toHaveBeenCalledWith('/demo/live')
  })

  it('空格推进事件名是全局契约：派发的就是那一个（别在别处另起一个名字）', () => {
    // 事件名变了，控制台与遥控条会各推各的——用一处常量钉住字符串本身
    expect(DEMO_SPACE_ADVANCE_EVENT).toBe('fachuan-demo-space-advance')
  })
})
