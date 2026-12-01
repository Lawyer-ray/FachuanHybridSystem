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
 *    而且左右键会把控制台窗口本身 assign 走。
 */

import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { DEMO_STEPS } from './stations'
import { DemoCuebar } from './DemoCuebar'
import { disableDemoMode, enableDemoMode, getDemoStepIndex, setDemoMode, setDemoStepIndex } from './demo-mode'

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <DemoCuebar />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  disableDemoMode()
})

afterEach(() => {
  disableDemoMode()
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
