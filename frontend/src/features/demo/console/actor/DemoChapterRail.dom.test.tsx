// @vitest-environment jsdom
/**
 * 幕次导航（jsdom）。
 *
 * 钉四件事，都是「现场只有主持人会踩、但一踩就出戏」的类型：
 * ① **演员优先于路径**：第一幕的 drag 会把材料包点开，URL 变成第二幕的落地页——
 *    只按路径高亮，第一幕刚演完就跳到「02 立案」；
 * ② **点过就以点击为准**（`pinned`）：几幕共用同一个落地页（`/` 上有两幕），
 *    不钉住永远高亮先出现的那一幕；
 * ③ 点产品页 → 发 `DEMO_ACT_PLAY_EVENT`（先过幕布再演），**不**直接 navigate；
 * ④ 点首尾两张静态页（`*.html`）→ 整页跳（它们没有幕布）。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  pathname: vi.fn(() => '/material-prep'),
  fetchDemoContext: vi.fn(async () => ({ contract_id: 8, pack_message_id: 9, case_id: 10 })),
}))

vi.mock('react-router', () => ({ useLocation: () => ({ pathname: h.pathname() }) }))
vi.mock('../demo-api', () => ({ fetchDemoContext: h.fetchDemoContext }))

import { DEMO_ACT_PLAY_EVENT } from '../demo-mode'
import { ACTS } from './acts'
import { DemoChapterRail } from './DemoChapterRail'

beforeEach(() => {
  vi.clearAllMocks()
  h.pathname.mockReturnValue('/material-prep')
})

afterEach(() => {
  vi.restoreAllMocks()
})

/** 当前高亮那一颗（aria-current="page"） */
function activeLabels(): string[] {
  return screen
    .getAllByRole('button')
    .filter((b) => b.getAttribute('aria-current') === 'page')
    .map((b) => b.textContent ?? '')
}

describe('DemoChapterRail', () => {
  it('渲染 首页 + 全部幕次 + 开源收尾，编号两位补零（首页用 —）', async () => {
    render(<DemoChapterRail />)
    const buttons = screen.getAllByRole('button')
    expect(buttons).toHaveLength(ACTS.length + 2)
    await waitFor(() => expect(h.fetchDemoContext).toHaveBeenCalled())
    // 首尾的编号列：一个是「—」，其余是 01/02…
    expect(buttons[0]?.textContent).toContain('—')
    expect(buttons[1]?.textContent?.trim().slice(0, 2)).toBe('01')
  })

  it('按路径高亮：站在收件箱就是第一幕', async () => {
    h.pathname.mockReturnValue('/material-prep')
    render(<DemoChapterRail />)
    expect(activeLabels()).toHaveLength(1)
  })

  it('演员正在演第 3 幕时，即使路径指向别的幕也以演员为准', async () => {
    // 真机 bug：第一幕 drag 后 URL 变成第二幕的落地页
    h.pathname.mockReturnValue(ACTS[1]?.route({ contractId: 8, packId: 9, caseId: 10 }) ?? '/')
    render(<DemoChapterRail playingNo={3} />)
    const buttons = screen.getAllByRole('button')
    // 第三幕 = ACTS[2]，节点序 = 首页(0) + 第1幕(1) + 第2幕(2) + 第3幕(3)
    expect(buttons[3]?.getAttribute('aria-current')).toBe('page')
  })

  it('点某一幕：发 DEMO_ACT_PLAY_EVENT（先过幕布再演），不在组件里直接 navigate', () => {
    render(<DemoChapterRail />)
    const onPlay = vi.fn()
    window.addEventListener(DEMO_ACT_PLAY_EVENT, onPlay)

    fireEvent.click(screen.getAllByRole('button')[2] as HTMLButtonElement)

    expect(onPlay).toHaveBeenCalledTimes(1)
    // 事件里带的是幕次号，幕布层据此决定演哪一幕
    expect((onPlay.mock.calls[0]?.[0] as CustomEvent).detail).toEqual({ no: 2 })
    window.removeEventListener(DEMO_ACT_PLAY_EVENT, onPlay)
  })

  it('点「当前这一页」对应的幕：钉住后保持高亮（不被路径兜底抢走）', () => {
    h.pathname.mockReturnValue('/material-prep')
    render(<DemoChapterRail />)
    const first = screen.getAllByRole('button')[1] as HTMLButtonElement
    fireEvent.click(first)
    expect(first.getAttribute('aria-current')).toBe('page')
  })

  it('钉住之后一旦离开那一幕的落地页就自动解除（换页不会永远高亮旧幕）', async () => {
    h.pathname.mockReturnValue('/material-prep')
    const { rerender } = render(<DemoChapterRail />)
    fireEvent.click(screen.getAllByRole('button')[1] as HTMLButtonElement)

    // 跳到别的页（且不是演员在演）：高亮回到按路径判定的那一幕
    h.pathname.mockReturnValue('/workbench')
    rerender(<DemoChapterRail />)

    // `/workbench` 不是任何一幕的落地页 → 谁都不该高亮；关键是「刚才钉住那一幕」已解除
    await waitFor(() => {
      const first = screen.getAllByRole('button')[1] as HTMLButtonElement
      expect(first.getAttribute('aria-current')).toBeNull()
    })
  })

  it('点首尾静态页（*.html）走整页跳，不发幕布事件', () => {
    const assign = vi.fn()
    const original = window.location
    Object.defineProperty(window, 'location', { value: { ...original, assign }, writable: true })
    const onPlay = vi.fn()
    window.addEventListener(DEMO_ACT_PLAY_EVENT, onPlay)

    try {
      render(<DemoChapterRail />)
      fireEvent.click(screen.getAllByRole('button')[0] as HTMLButtonElement)
      expect(assign).toHaveBeenCalledTimes(1)
      expect(String(assign.mock.calls[0]?.[0])).toContain('.html')
      expect(onPlay).not.toHaveBeenCalled()
    } finally {
      Object.defineProperty(window, 'location', { value: original, writable: true })
      window.removeEventListener(DEMO_ACT_PLAY_EVENT, onPlay)
    }
  })

  it('拿不到演示上下文时用兜底 id 也能画出来（不空白）', async () => {
    h.fetchDemoContext.mockResolvedValueOnce(null as never)
    render(<DemoChapterRail />)
    await waitFor(() => expect(h.fetchDemoContext).toHaveBeenCalled())
    expect(screen.getAllByRole('button').length).toBe(ACTS.length + 2)
  })
})
