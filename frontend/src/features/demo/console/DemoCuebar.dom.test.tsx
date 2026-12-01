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
import { disableDemoMode, enableDemoMode, setDemoMode } from './demo-mode'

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
