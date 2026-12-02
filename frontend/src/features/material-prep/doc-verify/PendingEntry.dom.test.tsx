// @vitest-environment jsdom
/**
 * 回传件待核对入口（jsdom）。
 *
 * 它原来的位置是页签行下面**独立的一行**（只有 28px 高、右对齐），于是在页签与
 * 主卡片之间凭空多出一条空白带，把本来一体的首屏切成两段。现在它是页签行右侧
 * 动作区里的一个 chip —— 位置由 `DeskTabs` 的 `rightSlot` 决定（那一条在
 * `DeskTabs.dom.test.tsx` 里锁），本文件只锁**这个 chip 自己的行为**：
 *
 * 1. 有货：可点、可访问名带份数、点开真的是「回传件待核对」那个弹窗；
 * 2. 无货（0）：**不可点**，而且点它不会弹出空弹窗 —— 「常驻」的前提是不打扰，
 *    0 时点出一个空白清单等于让律师每次都白点一下；
 * 3. 两种态都挂着稳定的 `data-testid`：它的位置会被挪，可访问名文案也会变，
 *    测试不该把锚点押在某句中文上。
 *
 * 演示直达 `?demoOpenVerify=1` 的两条边界也在这里锁（与入口的「有货才弹」是同一条口径）：
 * 演示栈上真能弹出来，非演示栈上参数在也不弹。参数消费本身的细节（replace / 保留其它
 * 参数 / 0 份不摘参数）见 `use-demo-open-verify.dom.test.tsx`。
 *
 * 为什么 mock `./PendingRuns` 而不是让它真跑：本文件的被测单元是「入口」,
 * 清单内部的口径由 `PendingRuns.dom.test.tsx` 锁。混在一起会让本文件在
 * 清单改动时跟着红，而那与入口无关。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ listPending: vi.fn() }))
const demoModeMock = vi.hoisted(() => ({ isDemoStack: vi.fn(() => false) }))
vi.mock('./api', () => ({ listPending: apiMock.listPending }))
vi.mock('./PendingRuns', () => ({ PendingRuns: () => <div data-testid="pending-runs-stub" /> }))
vi.mock('@/features/demo', () => ({ isDemoStack: demoModeMock.isDemoStack }))

import { PendingEntry } from './PendingEntry'
import type { VerifyRunOut } from './api'

/** 一份待裁决回传件的占位：入口只关心条数，字段内不参与断言（`id` 与 schema 对齐） */
function pendingRun(id: number): VerifyRunOut {
  return { id } as unknown as VerifyRunOut
}

/**
 * 等接口真的回了一次再断言。
 *
 * 不等的话，“加载中”（`data === undefined` → `count = 0`）与“确认 0 条”在测试里是
 * 同一个状态：用例绿着，但验的是一个还没发生的渲染。
 */
async function renderAndSettle(initialEntry?: string) {
  const utils = renderEntry(initialEntry)
  await waitFor(() => expect(apiMock.listPending).toHaveBeenCalled())
  return utils
}

/** 当前 URL search：入口消费 `?demoOpenVerify=1` 后会把它摘掉，要看得到这一下 */
const searchRef: { current: string } = { current: '' }
function SearchProbe() {
  searchRef.current = useLocation().search
  return null
}

/** 必带 Router：入口经 `useDemoOpenVerify` 读 / 写 search（stage、demo 参数都在 query 上） */
function renderEntry(initialEntry = '/material-prep') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <SearchProbe />
        <PendingEntry />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  demoModeMock.isDemoStack.mockReturnValue(false)
  apiMock.listPending.mockResolvedValue([])
})

describe('PendingEntry：有货', () => {
  it('可点，可访问名带份数', async () => {
    apiMock.listPending.mockResolvedValue([pendingRun(1), pendingRun(2), pendingRun(3)])
    renderEntry()

    // 数字来自接口返回，等它落进 DOM 再断言——否则断言的是初始的 0
    await renderAndSettle()
    const chip = await screen.findByRole('button', { name: '回传件待核对 3 份' })
    expect((chip as HTMLButtonElement).disabled).toBe(false)
    expect(chip.getAttribute('data-testid')).toBe('pending-entry')
    expect(chip.textContent).toContain('3')
    // 有货时才有「>」提示可以进去。用 within(chip) 限定作用域：
    // 页面上（以及可能残留的旧渲染里）不该靠全局 testid 裸查。
    expect(within(chip).getByTestId('pending-entry-chevron')).toBeTruthy()
  })

  it('点开就是「回传件待核对」那个弹窗', async () => {
    apiMock.listPending.mockResolvedValue([pendingRun(1)])
    renderEntry()

    fireEvent.click(await screen.findByRole('button', { name: '回传件待核对 1 份' }))
    // 用 role=dialog + 标题名定位：按钮文案与弹窗标题同名，
    // `getByText('回传件待核对')` 会同时命中两处。
    const dialog = await screen.findByRole('dialog', { name: '回传件待核对' })
    expect(dialog).toBeTruthy()
    expect(screen.getByTestId('pending-runs-stub')).toBeTruthy()
  })
})

describe('PendingEntry：0 份', () => {
  it('置灰且没有「>」提示（常驻是为了「知道该不该找它」，不是为了多个按钮）', async () => {
    await renderAndSettle()

    const chip = await screen.findByRole('button', { name: '没有待核对的回传件' })
    expect((chip as HTMLButtonElement).disabled).toBe(true)
    // 0 时不该出现「>」箭头：它暗示可以进去，而里面什么都没有
    expect(within(chip).queryByTestId('pending-entry-chevron')).toBeNull()
  })

  it('点它不会弹出空弹窗（onClick 里那层 count > 0 兜底单独生效）', async () => {
    await renderAndSettle()
    const chip = await screen.findByRole('button', { name: '没有待核对的回传件' })
    expect(screen.queryByRole('dialog')).toBeNull()

    // 注意：@testing-library 的 fireEvent **不会**因为 disabled 就短路，事件照派。
    // 所以这条用例真正验到的是 onClick 里那层 `count > 0 &&`——把 disabled 摘掉
    // 再点一次，弹窗仍不能出现（两处护栏各管一半，这是被删时唯一的报警器）。
    chip.removeAttribute('disabled')
    fireEvent.click(chip)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('PendingEntry：演示栈直达 ?demoOpenVerify=1', () => {
  it('演示栈 + 参数在 + 有货：进来就把「回传件待核对」弹窗打开，并把参数摘掉', async () => {
    demoModeMock.isDemoStack.mockReturnValue(true)
    apiMock.listPending.mockResolvedValue([pendingRun(4)])
    renderEntry('/material-prep?demoOpenVerify=1')

    const dialog = await screen.findByRole('dialog', { name: '回传件待核对' })
    expect(dialog).toBeTruthy()
    expect(screen.getByTestId('pending-runs-stub')).toBeTruthy()
    // 摘参数（replace）：弹窗已经开着，刷新不该再弹一次
    await waitFor(() => expect(searchRef.current).toBe(''))
  })

  it('非演示栈：参数在也不弹（顺手确认它不会替律师点开）', async () => {
    apiMock.listPending.mockResolvedValue([pendingRun(4)])
    renderEntry('/material-prep?demoOpenVerify=1')

    // 先等数据真落到 DOM（chip 显示 1 份）再断言不弹——否则验的是「还没加载完」
    await screen.findByRole('button', { name: '回传件待核对 1 份' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(searchRef.current).toBe('?demoOpenVerify=1')
  })
})

describe('PendingEntry：不再自占一行', () => {
  it('根节点就是那个 chip 本身，没有 justify-end 的外层行', async () => {
    const { container } = await renderAndSettle()
    const chip = await screen.findByTestId('pending-entry')

    // 改造前这里是 <div class="flex items-center justify-end"><button …/></div>：
    // 那一层把整个组件变成一条独立横条。现在组件根部直接就是按钮，
    // 行内位置交给 DeskTabs 的动作组决定。
    expect(container.firstElementChild).toBe(chip)
    expect(container.querySelector('.justify-end')).toBeNull()
  })
})
