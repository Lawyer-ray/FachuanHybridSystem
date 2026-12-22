// @vitest-environment jsdom
/**
 * DeskPage：统一工具栏 / 收件箱筛选透传 / 列表卡片切换（jsdom）。
 *
 * 从 DeskPage.dom.test.tsx 按被测单元拆出；共用桩与渲染入口见
 * `desk-page-test-harness.tsx`。
 *
 * 工具栏里的来源档位已改成**下拉菜单**，所以「选档位」的用例要走「开菜单 → 点菜单项」；
 * 只查触发器存不存在，测不出「点下去到底回传了哪个档位」。
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import {
  hookMock,
  inboxRow,
  keyboardMock,
  pack,
  renderDesk,
  resetDeskPageMocks,
  setInboxRows,
  setup,
  syncMock,
  ui,
} from './desk-page-test-harness'

beforeEach(resetDeskPageMocks)

// ============ 统一工具栏（方案 B：一个容器 + 一条工具栏） ============

/** 主区域容器：key={stage} 那层，四阶段共用同一个 DESK_SURFACE_CLASS */
/**
 * 取「统一卡片容器」。
 *
 * 它现在是**工具栏 + 主区域共用的同一张卡**（工具栏是表头、主区域是卡身），
 * 不再是 .app-stage-enter 那一层——那层只负责阶段切换的淡入动画。
 * 用 data-testid 而非类名定位：卡片的视觉类名会调整，测的应该是"哪个元素"
 * 而不是"它长什么样"。
 */
function surfaceOf(container: HTMLElement): HTMLElement | null {
  return container.querySelector('[data-testid="desk-surface"]')
}

/**
 * 打开来源菜单（radix 下拉由 `pointerDown(button=0)` 打开，不是 click）。
 *
 * 这里走真实 DeskPage 渲染而不是打桩，所以选档位必须经过「开菜单 → 点菜单项」
 * 这两步；只看触发器在不在，就测不出「点下去到底回传了哪个档位」。
 */
async function openSourceMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: /收件箱来源/ }), {
    button: 0,
    ctrlKey: false,
    pointerType: 'mouse',
  })
  return await screen.findByRole('menu')
}

describe('DeskPage：主区域容器统一', () => {
  it('收件箱与材料包阶段共用同一个描边卡片容器', () => {
    setup([pack(1, 'todo')])
    const inbox = renderDesk('/material-prep')
    const inboxClass = surfaceOf(inbox.container)!.className
    inbox.unmount()

    const todo = renderDesk('/material-prep?stage=todo')
    const todoClass = surfaceOf(todo.container)!.className
    todo.unmount()

    // 切页签时"框"不能跳走：两个阶段的主区域必须是同一个容器样式
    expect(inboxClass).toBe(todoClass)
    expect(todoClass).toContain('rounded-panel')
    expect(todoClass).toContain('border')
    expect(todoClass).toContain('overflow-hidden')
  })

  it('页面上只有一张卡片：工具栏与主区域共用同一个容器', () => {
    // 曾经踩过的坑：工具栏和主区域各自套了一层 DESK_SURFACE_CLASS，
    // 页面上出现「两张上下叠放的独立卡片」，比统一之前更分裂。
    // 这里锁住"有且仅有一个描边卡片"，避免同样的错误再犯。
    setup([pack(1, 'todo')])
    const { container, unmount } = renderDesk('/material-prep?stage=todo')

    const cards = container.querySelectorAll('[data-testid="desk-surface"]')
    expect(cards).toHaveLength(1)

    const surface = cards[0]!
    // 工具栏与主区域都必须是这张卡的后代（而不是各自独立成卡）
    expect(surface.contains(container.querySelector('[data-testid="desk-toolbar"]'))).toBe(true)
    expect(surface.contains(container.querySelector('.app-stage-enter'))).toBe(true)
    unmount()
  })
})

describe('DeskPage：工具栏槽位随阶段变化', () => {
  it('收件箱阶段：工具栏在，显示来源菜单 / 未读 / 搜索 / 同步', () => {
    setup([pack(1, 'todo')])
    const { unmount, getByTestId, getByLabelText, getByRole, queryByRole } = renderDesk('/material-prep')

    const bar = getByTestId('desk-toolbar')
    expect(bar.getAttribute('data-stage')).toBe('inbox')
    // 工具栏在页签之下、主区域之外——两个阶段都不消失，才不会「像换了页面」
    expect(bar.closest('.app-stage-enter')).toBeNull()

    expect(getByLabelText('搜索收件箱')).toBeTruthy()
    expect(getByRole('button', { name: /未读/ })).toBeTruthy()
    // 默认档位是「邮箱」（见 inbox/default-source.ts），同步按钮跟着当前档位走
    expect(getByRole('button', { name: /同步邮箱/ })).toBeTruthy()
    // 首屏落在「邮箱」而不是「全部」：触发器标题就是当前档位，这是本页的默认值，
    // 也是最容易被改回去的一处。直接断言可见文案，比间接查选中态更难被写错。
    expect(getByRole('button', { name: '收件箱来源：邮箱' })).toBeTruthy()
    // 「法院短信」不再是一个可点档位（它永远为空，且不入来源菜单）
    expect(queryByRole('button', { name: /法院短信/ })).toBeNull()
    // 「回传件待核对」接在页签行右侧的插槽里（以前是页签下方独立的一行）。
    // DeskPage 测试看不到真实 DeskTabs（已打桩），所以只能从桩收到的 props 验接线；
    // 「插槽落在哪一行」由 DeskTabs.dom.test 负责。
    expect(getByTestId('pending-entry-stub')).toBeTruthy()
    // 收件箱也提供「列表 / 卡片」切换（消息同样是可枚举对象）。
    // 这里锁的是「切换器在这条工具栏里」，形态渲染由 InboxList 的用例盯。
    expect(bar.textContent).toContain('列表')
    expect(bar.textContent).toContain('卡片')
    unmount()
  })

  it('材料包阶段：工具栏在，显示列表/卡片切换，不显示收件箱控件', () => {
    setup([pack(1, 'todo')])
    const { unmount, getByTestId, queryByLabelText, queryByRole } = renderDesk('/material-prep?stage=todo')

    const bar = getByTestId('desk-toolbar')
    expect(bar.getAttribute('data-stage')).toBe('todo')
    expect(bar.textContent).toContain('列表')
    expect(bar.textContent).toContain('卡片')
    expect(queryByLabelText('搜索收件箱')).toBeNull()
    expect(queryByRole('button', { name: /未读/ })).toBeNull()
    expect(queryByRole('button', { name: /同步/ })).toBeNull()
    unmount()
  })

  it('工具栏本身不随阶段重挂（阶段切换时仍是同一条）', async () => {
    setup([pack(1, 'todo')])
    const { unmount, getByText, getByTestId, container } = renderDesk('/material-prep')
    const before = getByTestId('desk-toolbar')

    act(() => {
      getByText('切到待处理').click()
    })
    await waitFor(() => expect(getByTestId('desk-toolbar').getAttribute('data-stage')).toBe('todo'))
    // 同一个 DOM 节点（没有 key={stage} 在它身上）→ 切页签时工具栏不闪
    expect(container.querySelector('[data-testid="desk-toolbar"]')).toBe(before)
    unmount()
  })
})

describe('DeskPage：收件箱筛选上提并透传', () => {
  it('InboxView 收到受控的筛选 props（未读数不归它）', () => {
    setup([pack(1, 'todo')])
    setInboxRows([inboxRow(1, false), inboxRow(2, true), inboxRow(3, false)])
    const { unmount } = renderDesk('/material-prep')

    expect(ui.inbox).toMatchObject({
      source: 'imap',
      search: '',
      unreadOnly: false,
      // 形态也要一起断言：`DeskPage → DeskMainArea → InboxView` 这条链少一环，
      // 工具栏会显示「卡片已选中」而主区域渲染列表 —— 正是切换器说谎的那种坏法。
      viewMode: 'grid',
    })
    // 未读数不能交给 InboxView：它的 rows 是按 unreadOnly 取的，
    // 打开「只看未读」后行里没有未读记录，在这里算必然恒为 0。
    expect(ui.inbox).not.toHaveProperty('unreadCount')
    expect(typeof (ui.inbox as { onSourceChange: unknown }).onSourceChange).toBe('function')
    unmount()
  })

  it('未读数由 DeskPage 算并显示在工具栏药丸上（与未读开关无关）', () => {
    setup([pack(1, 'todo')])
    setInboxRows([inboxRow(1, false), inboxRow(2, true), inboxRow(3, false)])
    const { unmount, getByRole } = renderDesk('/material-prep')

    // 3 行里 2 条未读 → 工具栏「未读」药丸上要显示 2。
    // 断言渲染结果而非 mock props：数字是给用户看的，直接验它有没有出现。
    const pill = getByRole('button', { name: /未读/ })
    expect(pill.textContent).toContain('2')
    unmount()
  })

  it('点来源菜单 / 未读 / 输入搜索：状态提升到 DeskPage 再回传 InboxView', async () => {
    setup([pack(1, 'todo')])
    const { unmount, getByRole, getByLabelText } = renderDesk('/material-prep')

    // 先切到「全部」（默认已是邮箱，再点邮箱等于没事发生，这条用例就白跑了）
    expect(ui.inbox).toMatchObject({ source: 'imap' })
    const menu = await openSourceMenu()
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: '全部' }))
    expect(ui.inbox).toMatchObject({ source: 'all' })

    fireEvent.click(getByRole('button', { name: /未读/ }))
    fireEvent.change(getByLabelText('搜索收件箱'), { target: { value: '执行裁定' } })

    // 筛选值必须落回 DeskPage 再喂给列表主体，否则就是"点了档位但列表不动"
    expect(ui.inbox).toMatchObject({ source: 'all', unreadOnly: true, search: '执行裁定' })
    unmount()
  })

  it('未读数取的是当前筛选结果，而不是全库总数', () => {
    setup([pack(1, 'todo')])
    setInboxRows([inboxRow(1, false)]) // 当前筛选下只有 1 条，且未读
    // 计数接口：total 是当前筛选下的总数（可以很大），未读药丸只能看 unread
    hookMock.useInboxCounts.mockReturnValue({ total: 99, unread: 1 })
    const { unmount, getByRole } = renderDesk('/material-prep')

    expect(getByRole('button', { name: /未读/ }).textContent).toContain('1')
    expect(getByRole('button', { name: /未读/ }).textContent).not.toContain('99')
    unmount()
  })

  it('未读数走计数接口且参数不带 unreadOnly（开关不坍缩数字）', () => {
    setup([pack(1, 'todo')])
    setInboxRows([inboxRow(1, false), inboxRow(2, true)])
    const { unmount, getByRole } = renderDesk('/material-prep')

    // 开关打开前后：都是同一个数字（这里 1 条未读）
    expect(getByRole('button', { name: /未读/ }).textContent).toContain('1')
    fireEvent.click(getByRole('button', { name: /未读/ }))
    expect(getByRole('button', { name: /未读/ }).textContent).toContain('1')

    // 根因断言：计数接口的参数不得带 unreadOnly——带了就会只拿回未读行，数字自我坍缩
    // （DeskPage 另有一处无参调用取全库角标，无参也是合法口径，跳过它即可）
    for (const call of hookMock.useInboxCounts.mock.calls) {
      expect(call[0] ?? {}).not.toHaveProperty('unreadOnly')
    }
    // 未读药丸取数确实带了当前档位 + 搜索词（不是全库那一份）
    expect(hookMock.useInboxCounts).toHaveBeenCalledWith({ source: 'imap', search: '' })
    unmount()
  })

  it('工具栏同步按钮作用在当前档位（同步状态机按档位重建）', async () => {
    setup([pack(1, 'todo')])
    const { unmount } = renderDesk('/material-prep')
    const menu = await openSourceMenu()
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: '一张网' }))
    expect(syncMock.useSyncSources).toHaveBeenLastCalledWith('court')
    unmount()
  })
})

describe('DeskPage：收件箱形态与键盘闸门', () => {
  it('收件箱默认卡片；点工具栏「列表」→ 主区域收到 list', () => {
    setup([pack(1, 'todo')])
    const { unmount, getByTitle } = renderDesk('/material-prep')

    expect(ui.inbox).toMatchObject({ viewMode: 'grid' })
    fireEvent.click(getByTitle('列表'))
    expect(ui.inbox).toMatchObject({ viewMode: 'list' })
    unmount()
  })

  it('材料包键盘 / 焦点环只在材料包阶段启用（收件箱页按 Enter 不该跳去某个包的详情）', () => {
    setup([pack(1, 'todo')])

    const inbox = renderDesk('/material-prep')
    expect(keyboardMock.useDeskKeyboard).toHaveBeenLastCalledWith(
      expect.objectContaining({ enabled: false }),
    )
    inbox.unmount()

    const packs = renderDesk('/material-prep?stage=todo')
    expect(keyboardMock.useDeskKeyboard).toHaveBeenLastCalledWith(
      expect.objectContaining({ enabled: true }),
    )
    packs.unmount()
  })
})

describe('DeskPage：列表 / 卡片切换', () => {
  it('材料包阶段默认按 STAGE_DEFAULT_VIEW 传 viewMode（网格 = grid）', () => {
    setup([pack(1, 'todo')])
    const { unmount } = renderDesk('/material-prep?stage=todo')
    expect(ui.grid!.viewMode).toBe('grid')
    unmount()
  })

  it('切换成列表后 PackGrid 收到 list', () => {
    setup([pack(1, 'todo')])
    const { unmount, getByTitle } = renderDesk('/material-prep?stage=todo')

    fireEvent.click(getByTitle('列表'))
    expect(ui.grid!.viewMode).toBe('list')
    unmount()
  })

  /**
   * 刷新 / 直达详情时「先闪一下列表页」的回归测试。
   *
   * 曾经的行为：URL 带 :id 进来，首帧 openId 仍是 null（要等 route-sync 的
   * effect 异步打开），DeskPage 据此把列表完整渲染一遍；紧接着阅读器才盖上来。
   * 用户看到的就是「先出现列表页，然后出现详情页」。
   *
   * 修法：用 URL 里的 :id 判「详情意图」，首帧就不挂载列表。
   */
  it('URL 带 :id 时首帧不渲染列表（避免刷新闪烁）', () => {
    setup([pack(1, 'todo'), pack(2, 'todo')])
    const { queryByText, unmount } = renderDesk('/material-prep/576?stage=todo')

    // 列表网格一个节点都不该出现
    expect(queryByText(/^GRID:/)).toBeNull()
    unmount()
  })

  it('无 :id 时列表照常渲染', () => {
    setup([pack(1, 'todo')])
    const { getByText, unmount } = renderDesk('/material-prep?stage=todo')

    expect(getByText('GRID:1')).toBeTruthy()
    unmount()
  })

  it('切换结果按阶段记住：去别的阶段再切回来仍是上次选的形态', async () => {
    setup([pack(1, 'todo'), pack(2, 'done')])
    const { unmount, getByTitle, getByText } = renderDesk('/material-prep?stage=todo')

    fireEvent.click(getByTitle('列表'))
    expect(ui.grid!.viewMode).toBe('list')

    // 换阶段：已归案仍用缺省（grid）——各阶段互不影响
    act(() => {
      getByText('切到已归案').click()
    })
    await waitFor(() => expect(ui.grid!.packs.map((p) => p.id)).toEqual([2]))
    expect(ui.grid!.viewMode).toBe('grid')

    // 切回待处理：用户的选择还在
    act(() => {
      getByText('切到待处理').click()
    })
    await waitFor(() => expect(ui.grid!.packs.map((p) => p.id)).toEqual([1]))
    expect(ui.grid!.viewMode).toBe('list')
    unmount()
  })
})
