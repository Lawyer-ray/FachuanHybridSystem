// @vitest-environment jsdom
/**
 * 统一工具栏（DeskToolbar）DOM 测试。
 *
 * 它承接了原来只属于收件箱的筛选条，因此要锁住的是「槽位由阶段决定」这条契约：
 * - 收件箱槽位：来源菜单 / 未读开关 / 搜索框 / 同步 / 列表·卡片切换
 * - 材料包槽位：只有「列表 / 卡片」切换，不残留收件箱的控件
 * - 同步状态机的提示挂在工具栏自己身上（按钮与提示必须同一个状态机）
 *
 * 来源档位的形态是**下拉菜单**，所以这里锁的是菜单内容而不是「一排按钮在不在」：
 * 只验触发器存在 = 假通过（菜单里多一个档位也查不出来）。
 *
 * 同步 hook 打桩：真实实现要发包并轮询，这里只关心「按钮按下 → run 被调用」
 * 与「state 从 syncing 回落 → 提示」，两者都用假的状态机喂。
 */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const syncMock = vi.hoisted(() => ({
  useSyncSources: vi.fn(),
}))
vi.mock('../inbox/hooks/use-sync-sources', () => ({ useSyncSources: syncMock.useSyncSources }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import { toast } from 'sonner'

import { DeskToolbar } from './DeskToolbar'
import { toolbarSlotsFor, type DeskToolbarHandlers } from './desk-toolbar-types'
import { COURT_SMS_UNAVAILABLE_NOTE } from '../inbox/constants'
import type { SyncResult } from '../inbox/hooks/use-sync-sources'

function syncResult(over: Partial<SyncResult> = {}): SyncResult {
  return {
    state: 'idle',
    enabled: true,
    newCount: null,
    run: vi.fn(),
    lastWindowDays: 3,
    ...over,
  }
}

function renderToolbar(stage: 'inbox' | 'todo' | 'done' | 'filed', handlers: DeskToolbarHandlers = {}) {
  return render(<DeskToolbar stage={stage} slots={toolbarSlotsFor(stage)} handlers={{ source: 'all', ...handlers }} />)
}

/**
 * 打开来源菜单。
 *
 * radix 的下拉由 `pointerDown(button=0)` 打开，**不是** `click`——用 click 的话
 * 菜单永远不出现，而 `queryByRole('menu')` 为 null 会让后面的断言静默跳过。
 * 菜单渲染在 portal 里，所以必须用 `within(menu)` 而不是 `within(container)`。
 */
async function openSourceMenu(name: string | RegExp = /收件箱来源/) {
  fireEvent.pointerDown(screen.getByRole('button', { name }), {
    button: 0,
    ctrlKey: false,
    pointerType: 'mouse',
  })
  return await screen.findByRole('menu')
}

/** 菜单里的档位名（按渲染顺序） */
function menuSourceLabels(menu: HTMLElement): string[] {
  return within(menu)
    .getAllByRole('menuitemradio')
    .map((node) => (node.textContent ?? '').trim())
}

beforeEach(() => {
  vi.clearAllMocks()
  syncMock.useSyncSources.mockReturnValue(syncResult())
})

describe('DeskToolbar：收件箱槽位', () => {
  it('渲染来源菜单 / 未读开关 / 搜索框 / 同步按钮', () => {
    renderToolbar('inbox')
    // 来源收成一个下拉：收起态只有一个触发器，标题就是当前档位
    expect(screen.getByRole('button', { name: '收件箱来源：全部' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /未读/ })).toBeTruthy()
    expect(screen.getByLabelText('搜索收件箱')).toBeTruthy()
    // 同步按钮只显示图标，档位在可访问名里（不靠按钮文字）。
    // 光按可访问名查是不够的：aria-label 加了以后，把可见文字加回来同样能查到，
    // 工具栏就又会变挤。所以显式断言它的可见文字是空的。
    const syncBtn = screen.getByRole('button', { name: /同步全部/ })
    expect(syncBtn.textContent?.trim()).toBe('')
    // 归档设置入口与同步同款：纯图标，名字只在可访问名上
    const archiveBtn = screen.getByRole('button', { name: '邮件自动归档设置' })
    expect(archiveBtn.textContent?.trim()).toBe('')
    // 收件箱**有**「列表 / 卡片」切换：消息同样是可枚举对象，卡片墙在宽屏下
    // 密度与可读性都更好。四个阶段一律提供，不再按数据类型设限。
    expect(screen.getByTitle('列表')).toBeTruthy()
    expect(screen.getByTitle('卡片')).toBeTruthy()
  })

  it('点归档设置入口 → 回传打开意图（弹窗状态不在这里）', () => {
    const onArchiveSettings = vi.fn()
    renderToolbar('inbox', { onArchiveSettings })
    fireEvent.click(screen.getByRole('button', { name: '邮件自动归档设置' }))
    expect(onArchiveSettings).toHaveBeenCalledTimes(1)
  })

  it('菜单里只有三个可选档位；「法院短信」不进候选，但「未接入」要说明', async () => {
    renderToolbar('inbox')
    const menu = await openSourceMenu()

    // 顺序即 INBOX_SELECTABLE_SOURCES
    expect(menuSourceLabels(menu)).toEqual(['全部', '一张网', '邮箱'])
    // 反向断言：这是本次改动的硬要求。少了它，「法院短信」被谁顺手加回来
    // 都不会有人知道（它是一条通往永远空档位的路，见 INBOX_EMPTY_GUIDE）。
    expect(within(menu).queryByRole('menuitemradio', { name: /法院短信/ })).toBeNull()
    // 但「不装的通路」必须在菜单里说出来，否则用户以为是自己没找到入口。
    // 它是一行静态说明（DropdownMenuLabel），不可点、不占档位。
    expect(within(menu).getByText(COURT_SMS_UNAVAILABLE_NOTE)).toBeTruthy()

    // 上面两条 `queryByRole('menuitemradio')` 只锁了「单选型菜单项」这一种写法。
    // 如果谁把法院短信加成普通 `DropdownMenuItem`（role=menuitem），前两条照样绿、
    // 但菜单里已经多出一个通往永远空档位的可点项。所以这里把菜单内**所有**
    // 可点项的类型也锁死：一个普通 menuitem 都不该有。
    expect(within(menu).queryAllByRole('menuitem')).toHaveLength(0)

    // 「材料包」不是收件箱的来源档位——它已是左侧一级导航的另一支
    expect(within(menu).queryByRole('menuitemradio', { name: /材料包/ })).toBeNull()
  })

  it('工具栏上不再出现独立的「材料包」按钮（它是页签行的另一支）', () => {
    renderToolbar('inbox')
    // 菜单内断言看不见工具栏级别的按钮，所以在页面维度再锁一次：
    // 以前「材料包」就是在这一排药丸里的，回潮时只有这条能抓到。
    expect(screen.queryByRole('button', { name: '材料包' })).toBeNull()
  })

  it('菜单项用 aria-checked 表示选中；点档位回传 onSourceChange', async () => {
    const onSourceChange = vi.fn()
    renderToolbar('inbox', { source: 'imap', onSourceChange })
    // 触发器标题跟着当前档位走
    expect(screen.getByRole('button', { name: '收件箱来源：邮箱' })).toBeTruthy()

    const menu = await openSourceMenu()
    expect(within(menu).getByRole('menuitemradio', { name: '邮箱' }).getAttribute('aria-checked')).toBe('true')
    expect(within(menu).getByRole('menuitemradio', { name: '全部' }).getAttribute('aria-checked')).toBe('false')

    fireEvent.click(within(menu).getByRole('menuitemradio', { name: '一张网' }))
    expect(onSourceChange).toHaveBeenCalledWith('court')
  })

  it('当前档位是不可选的历史值（court_sms）时，标题仍写得出来', () => {
    // 法院短信不在菜单里，但它仍是 `InboxSourceFilter` 的合法值（类型上穷尽映射），
    // 而「名字总叫得出」是 `inboxSourceLabel` 存在的唯一理由——这里把它锁住。
    // 只断言菜单选项列表是查不到的：它不是候选，却可以是「当前值」。
    renderToolbar('inbox', { source: 'court_sms' })
    expect(screen.getByRole('button', { name: '收件箱来源：法院短信' })).toBeTruthy()
    // 档位原样传给同步状态机（「能不能同步」由它按 spec 自己判，见 sync-button.dom.test）
    expect(syncMock.useSyncSources).toHaveBeenCalledWith('court_sms')
  })

  it('未读开关：点击翻转，并显示父级算好的未读数', () => {
    const onUnreadOnlyChange = vi.fn()
    renderToolbar('inbox', { unreadOnly: false, onUnreadOnlyChange, unreadCount: 7 })
    const btn = screen.getByRole('button', { name: /未读/ })
    expect(btn.textContent).toContain('7')
    fireEvent.click(btn)
    expect(onUnreadOnlyChange).toHaveBeenCalledWith(true)
  })

  it('未读数为 0 时不显示数字药丸', () => {
    renderToolbar('inbox', { unreadCount: 0 })
    expect(screen.getByRole('button', { name: /未读/ }).textContent?.trim()).toBe('未读')
  })

  it('搜索框受控：输入回传 onSearchChange', () => {
    const onSearchChange = vi.fn()
    renderToolbar('inbox', { search: '执行', onSearchChange })
    const input = screen.getByLabelText('搜索收件箱') as HTMLInputElement
    expect(input.value).toBe('执行')
    fireEvent.change(input, { target: { value: '执行裁定' } })
    expect(onSearchChange).toHaveBeenCalledWith('执行裁定')
  })

  it('同步按钮：按下触发当前档位的同步', () => {
    const run = vi.fn()
    syncMock.useSyncSources.mockReturnValue(syncResult({ run }))
    renderToolbar('inbox', { source: 'court' })
    fireEvent.click(screen.getByRole('button', { name: /同步一张网/ }))
    expect(run).toHaveBeenCalled()
  })

  it('同步状态机按当前档位创建（按钮作用域就是左侧选中的档位）', () => {
    renderToolbar('inbox', { source: 'imap' })
    expect(syncMock.useSyncSources).toHaveBeenCalledWith('imap')
  })
})

describe('DeskToolbar：同步完成的提示', () => {
  it('syncing → idle 且有新增条数：提示新增数量', () => {
    syncMock.useSyncSources.mockReturnValue(syncResult({ state: 'syncing' }))
    const { rerender } = renderToolbar('inbox')
    syncMock.useSyncSources.mockReturnValue(syncResult({ state: 'idle', newCount: 4 }))
    act(() => {
      rerender(<DeskToolbar stage="inbox" slots={toolbarSlotsFor('inbox')} handlers={{ source: 'all' }} />)
    })
    expect(toast.success).toHaveBeenCalledWith('同步完成，新增 4 条消息')
  })

  it('syncing → background：提示仍在后台进行', () => {
    syncMock.useSyncSources.mockReturnValue(syncResult({ state: 'syncing' }))
    const { rerender } = renderToolbar('inbox')
    syncMock.useSyncSources.mockReturnValue(syncResult({ state: 'background' }))
    act(() => {
      rerender(<DeskToolbar stage="inbox" slots={toolbarSlotsFor('inbox')} handlers={{ source: 'all' }} />)
    })
    expect(toast.info).toHaveBeenCalledWith('同步仍在后台进行，稍后刷新查看')
  })

  it('syncing → idle 且有 syncError：直接弹出错误 toast（不静默吞掉）', () => {
    syncMock.useSyncSources.mockReturnValue(syncResult({ state: 'syncing' }))
    const { rerender } = renderToolbar('inbox')
    syncMock.useSyncSources.mockReturnValue(syncResult({ state: 'idle', syncError: '案件邮箱：IMAP 登录失败' }))
    act(() => {
      rerender(<DeskToolbar stage="inbox" slots={toolbarSlotsFor('inbox')} handlers={{ source: 'all' }} />)
    })
    expect(toast.error).toHaveBeenCalledWith('案件邮箱：IMAP 登录失败')
  })

  it('未发起过同步（idle → idle）不提示', () => {
    renderToolbar('inbox')
    expect(toast.success).not.toHaveBeenCalled()
    expect(toast.info).not.toHaveBeenCalled()
  })
})

describe('DeskToolbar：材料包槽位', () => {
  it('只有「列表 / 卡片」切换，不残留收件箱控件', () => {
    renderToolbar('todo')
    expect(screen.getByTitle('列表')).toBeTruthy()
    expect(screen.getByTitle('卡片')).toBeTruthy()
    expect(screen.queryByLabelText('搜索收件箱')).toBeNull()
    expect(screen.queryByRole('button', { name: /未读/ })).toBeNull()
    // 来源菜单整体不渲染（槽位关），而不是「渲染了但没档位」
    expect(screen.queryByRole('button', { name: /收件箱来源/ })).toBeNull()
    // 归档设置配的是邮箱来源，材料包阶段没有它可配的东西
    expect(screen.queryByRole('button', { name: '邮件自动归档设置' })).toBeNull()
  })

  it('点击切换回传目标形态，当前形态带 aria-pressed', () => {
    const onViewModeChange = vi.fn()
    renderToolbar('todo', { viewMode: 'grid', onViewModeChange })
    expect(screen.getByTitle('卡片').getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByTitle('列表'))
    expect(onViewModeChange).toHaveBeenCalledWith('list')
  })
})
