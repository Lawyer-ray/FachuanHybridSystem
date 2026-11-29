// @vitest-environment jsdom
/**
 * 收件人弹层（jsdom）：它是「换个 Bot 接这活」的唯一入口，零测试不能上线。
 *
 * 只钉会静默出错的四处——这个控件的失败方式是「看起来正常，其实选错了人」：
 *
 * 1. **内置的排前面**：服务端的 ordering 是 `is_builtin` 升序（非内置在前），照单直出
 *    会把全所默认那几条沉到律师自建项下面；
 * 2. **打勾落在当前收件人上**（`selectedBotId`，缺省 =「不指定」）：勾错一行就是
 *    「以为换成了 A，实际还是 B」；
 * 3. **三个出口各自只调自己的回调**：换人 / 新建 Bot / 回到通用对话——旧版把「换人」
 *    与「退出范围」压在同一枚 chip 上的教训；
 * 4. **关闭时机**：选完就走（没有第二步），点外部 / Escape 关，Escape 之后焦点回到
 *    触发器（弹层卸载后焦点不能留在已消失的节点里）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { createRef, type ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ fetchBots: vi.fn() }))
vi.mock('../bot-api', () => apiMock)

import { RecipientMenu, type RecipientMenuProps } from './RecipientMenu'

function bot(overrides: Record<string, unknown> = {}) {
  return {
    bot_id: 'bot-a',
    name: '房地产诉讼',
    agent_kind: 'pi',
    model: 'qwen-max',
    scope_origin: 'case',
    scope_ref_id: 7,
    scope_title: '张三诉李四',
    approval_tier: 'ask_risky',
    skills: [],
    instructions: '',
    is_builtin: false,
    created_at: '2026-11-29T10:00:00',
    ...overrides,
  }
}

/** 触发器（真实装配里是 header 的 chip）：Escape 之后焦点必须回到它身上 */
function renderMenu(overrides: Partial<RecipientMenuProps> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const triggerRef = createRef<HTMLButtonElement>()
  const wrap = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  const view = render(
    <>
      <button ref={triggerRef} type="button">
        收件人 chip
      </button>
      <RecipientMenu context={null} onSelectBot={vi.fn()} onClose={vi.fn()} triggerRef={triggerRef} {...overrides} />
    </>,
    { wrapper: wrap },
  )
  return { ...view, triggerRef }
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.fetchBots.mockResolvedValue([
    bot({ bot_id: 'own-1', name: '我的跑批', is_builtin: false }),
    bot({ bot_id: 'builtin-1', name: '全所通用', is_builtin: true, scope_origin: 'global', scope_title: '' }),
  ])
})

describe('RecipientMenu：清单', () => {
  it('内置的排前面，每行带范围名与后端 · 模型', async () => {
    renderMenu()

    // 先等清单到齐（「不指定」不依赖查询，findAll 会在第一帧就返回）
    await screen.findByRole('option', { name: '我的跑批' })
    const options = screen.getAllByRole('option')
    // 第一行永远是「不指定」：新对话的初值，也是「不想让某条 Bot 替我跑」的出口
    expect(options.map((o) => o.getAttribute('aria-label'))).toEqual([
      '不指定（部署默认），当前收件人',
      '全所通用',
      '我的跑批',
    ])
    // 范围名取服务端注水的 scope_title；取不到（global）退回范围中文标签
    expect(options[1]?.textContent).toContain('全局')
    expect(options[1]?.textContent).toContain('pi · qwen-max')
    expect(options[2]?.textContent).toContain('张三诉李四')
  })

  it('打勾落在当前收件人上；没有收件人时落在「不指定」', async () => {
    const { unmount } = renderMenu({ selectedBotId: 'own-1' })
    expect((await screen.findByRole('option', { name: /我的跑批，当前收件人/ })).getAttribute('aria-selected')).toBe(
      'true',
    )
    expect(screen.getByRole('option', { name: '全所通用' }).getAttribute('aria-selected')).toBe('false')
    unmount()

    renderMenu({ selectedBotId: null })
    const unspecified = await screen.findByRole('option', { name: /不指定（部署默认），当前收件人/ })
    expect(unspecified.getAttribute('aria-selected')).toBe('true')
  })
})

describe('RecipientMenu：出口', () => {
  it('点一行写回收件人并关掉弹层（换人不是「确认」动作）', async () => {
    const onSelectBot = vi.fn()
    const onClose = vi.fn()
    renderMenu({ onSelectBot, onClose })
    fireEvent.click(await screen.findByRole('option', { name: '我的跑批' }))

    expect(onSelectBot).toHaveBeenCalledWith('own-1')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('「＋ 新建 Bot」把落点交出去，不顺手改收件人', async () => {
    const onSelectBot = vi.fn()
    const onCreateBot = vi.fn()
    renderMenu({ onSelectBot, onCreateBot })
    fireEvent.click(await screen.findByText('＋ 新建 Bot'))

    expect(onCreateBot).toHaveBeenCalledTimes(1)
    expect(onSelectBot).not.toHaveBeenCalled()
  })

  it('不传 onCreateBot 就不渲染那条虚线按钮（不造点了没反应的入口）', async () => {
    renderMenu()
    await screen.findByRole('option', { name: '我的跑批' })
    expect(screen.queryByText('＋ 新建 Bot')).toBeNull()
  })

  it('「回到通用对话」只在有业务范围时出现，点击走 onExitContext', async () => {
    const onExitContext = vi.fn()
    const { unmount } = renderMenu({ onExitContext })
    await screen.findByRole('option', { name: '我的跑批' })
    expect(screen.queryByText('回到通用对话')).toBeNull()
    unmount()

    const onSelectBot = vi.fn()
    renderMenu({ context: { origin: 'case', refId: 7, title: '张三诉李四' }, onExitContext, onSelectBot })
    fireEvent.click(await screen.findByText('回到通用对话'))

    expect(onExitContext).toHaveBeenCalledTimes(1)
    // 退出范围 ≠ 换收件人：这一行不许顺手改 store 里的收件人
    expect(onSelectBot).not.toHaveBeenCalled()
  })
})

describe('RecipientMenu：关闭时机', () => {
  it('点外部关闭；点弹层内部不关', async () => {
    const onClose = vi.fn()
    renderMenu({ onClose })
    const listbox = await screen.findByRole('listbox')

    fireEvent.pointerDown(listbox)
    expect(onClose).not.toHaveBeenCalled()
    fireEvent.pointerDown(document.body)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('点触发器本身不算「外部」（否则那枚 chip 再也关不掉弹层）', async () => {
    const onClose = vi.fn()
    const { triggerRef } = renderMenu({ onClose })
    await screen.findByRole('listbox')

    fireEvent.pointerDown(triggerRef.current!)
    expect(onClose).not.toHaveBeenCalled()
  })

  it('Escape 关闭并把焦点还给触发器', async () => {
    const onClose = vi.fn()
    const { triggerRef } = renderMenu({ onClose })
    await screen.findByRole('listbox')

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(document.activeElement).toBe(triggerRef.current)
  })
})
