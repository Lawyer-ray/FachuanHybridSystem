// @vitest-environment jsdom
/**
 * 遥控条的**两条边界分支**（`DemoCuebar.dom.test.tsx` 已铺过的部分不再重复）。
 *
 * 为什么这两条要单独钉：
 * 1. **富文本编辑器里敲方向键不算「在填表」以外的东西 —— 也要放行**。
 *    `isTypingTarget` 的四个判据里前三个是 `INPUT / TEXTAREA / SELECT`，
 *    第四个是 `isContentEditable`。演示第 2 幕会把光标停在项目页的备注框上，
 *    那里的富文本区（`contenteditable`）没有 `INPUT` 标签名，只看前三个判据就会
 *    把律师正在打的字当成「主持人想推进演示」——一条方向键把页面 assign 走。
 * 2. **与本条无关的按键一律不拦**。遥控条挂在整个 AppShell 上，`keydown` 是
 *    全局监听：把「不是方向键也不是 L」的按键也 `preventDefault` 掉，等于把
 *    全站的键盘操作都吃掉。
 *
 * 注：jsdom 不实现 `HTMLElement.isContentEditable`（实测返回 `undefined`），
 * 所以这里按浏览器语义给元素补一个同名属性——被断言的是组件里的第四条判据本身，
 * 不是 jsdom 的实现。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoCuebar } from './DemoCuebar'
import { DEMO_STEPS } from './stations'
import { disableDemoMode, enableDemoMode, getDemoStepIndex } from './demo-mode'

/**
 * 上下文一律走替身：真实现会打后端（单测不联网）。本文件的分支与上下文无关，
 * 取不到时遥控条只是多一条报警文案（那条由 `DemoCuebar.dom.test.tsx` 负责）。
 */
vi.mock('./demo-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./demo-api')>()
  return { ...actual, fetchDemoContext: vi.fn(() => Promise.resolve(null)) }
})

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <DemoCuebar />
    </MemoryRouter>,
  )
}

/** jsdom 不实现导航：把 assign/reload 换成替身，`afterEach` 统一还原 */
const restores: Array<() => void> = []
function stubNavigation(): { assign: ReturnType<typeof vi.fn>; reload: ReturnType<typeof vi.fn> } {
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
  disableDemoMode()
})

describe('DemoCuebar 快捷键：第四类「正在输入」的容器', () => {
  it('富文本区（contentEditable）里敲方向键不推进：那是律师在写字，不是主持人在翻页', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    const editor = document.createElement('div')
    Object.defineProperty(editor, 'isContentEditable', { value: true, configurable: true })
    document.body.appendChild(editor)

    const { container } = renderAt('/projects/1')
    await act(async () => {})

    try {
      fireEvent.keyDown(editor, { key: 'ArrowRight' })
      fireEvent.keyDown(editor, { key: 'ArrowLeft' })
    } finally {
      editor.remove()
    }

    expect(nav.assign).not.toHaveBeenCalled()
    expect(getDemoStepIndex()).toBe(0)
    expect(container.textContent).toContain(`1/${DEMO_STEPS.length}`)
  })

  it('既不是方向键也不是 L 的按键：不推进、也不 preventDefault（全局监听不许吃掉全站键盘）', async () => {
    enableDemoMode()
    const nav = stubNavigation()
    const { container } = renderAt('/projects/1')
    await act(async () => {})

    const key = new KeyboardEvent('keydown', { key: 'k', cancelable: true })
    act(() => {
      window.dispatchEvent(key)
    })

    expect(key.defaultPrevented).toBe(false)
    expect(nav.assign).not.toHaveBeenCalled()
    expect(getDemoStepIndex()).toBe(0)
    expect(container.textContent).toContain(`1/${DEMO_STEPS.length}`)
    expect(screen.getByRole('region', { name: '演示遥控条' })).toBeTruthy()
  })
})
