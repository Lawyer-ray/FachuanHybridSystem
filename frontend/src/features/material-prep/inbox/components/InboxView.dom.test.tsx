// @vitest-environment jsdom
/**
 * 收件箱页 DOM 测试（jsdom）。
 *
 * 锁定三条最容易退化的用户路径：
 * 1. 筛选（来源档位 / 未读 / 搜索）作为**受控 props** 生效 → 按 props 取数，
 *    且深链接放开筛选时回调的是父级而不是本地 state；
 * 2. 点开一行 → 抽屉出现、并标记已读；
 * 3. 有附件的消息在抽屉里「转材料包」→ 跳材料预处理详情
 *    （这就是本次「点击后直接进入材料预处理」的闭环）。
 *
 * 筛选控件本身已上提到 DeskPage 的统一工具栏，不在本视图 DOM 里；
 * 因此这里只喂受控值、断言取数参数与空态，不再点档位（来源菜单已上提到工具栏）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listInbox: vi.fn(),
  getInboxMessage: vi.fn(),
  setReadState: vi.fn(),
  convertToPack: vi.fn(),
  listSources: vi.fn(),
}))

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    listInbox: apiMock.listInbox,
    getInboxMessage: apiMock.getInboxMessage,
    setReadState: apiMock.setReadState,
    convertToPack: apiMock.convertToPack,
    listSources: apiMock.listSources,
  }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

// 应用内预览弹窗会加载 pdf.js 与附件字节：这里只验证「点开哪个入口」，
// 真实渲染链路在 AttachmentPreview.dom.test.tsx 里单独测。
const pdfMock = vi.hoisted(() => ({
  loadPdfDocument: vi.fn(async () => ({ numPages: 3 })),
  renderPdfPage: vi.fn(async (_doc: unknown, _page: number) => document.createElement('canvas')),
}))
vi.mock('@/lib/pdf', () => pdfMock)

const bytesMock = vi.hoisted(() => ({
  fetchAttachmentBytes: vi.fn(async () => new ArrayBuffer(16)),
}))
vi.mock('../../api', () => ({ fetchAttachmentBytes: bytesMock.fetchAttachmentBytes }))

// 下载票据与下载触发都是跨模块副作用（换票要发请求、downloadUrl 要操作 DOM），
// 在这里打桩以断言「确实换票了」——这正是曾经漏掉、导致 401 的那一步。
const dlMock = vi.hoisted(() => ({
  withDownloadTicket: vi.fn(async (u: string) => `${u}?ticket=TICKET123`),
  downloadUrl: vi.fn(),
}))
vi.mock('@/lib/download-ticket', () => ({ withDownloadTicket: dlMock.withDownloadTicket }))
vi.mock('@/lib/download', () => ({ downloadUrl: dlMock.downloadUrl }))

import { InboxView } from './InboxView'
import { DRAWER_EXIT_SETTLE_MS } from '../drawer-motion'
import type { InboxRow } from '../types'

function row(over: Partial<InboxRow> & { id: number }): InboxRow {
  const now = new Date()
  return {
    source_name: '一张网收件箱',
    source_type: 'court',
    subject: '（20XX）粤0606执保XXXX号 - 告知书',
    sender: '某某人民法院',
    recipient: '',
    received_at: now.toISOString(),
    has_attachments: true,
    attachment_count: 2,
    uploaded_by_id: null,
    uploaded_by_name: '',
  urgency_tag: '',
    created_at: now.toISOString(),
    status: 'todo',
    segs: 0,
    named: 0,
    pages: 0,
    attachments: [],
    mats: 0,
    types: [],
    compose: '',
    is_read: false,
    upload_link_title: '',
    upload_contract_name: '',
    ...over,
  }
}

/**
 * 受控外壳：筛选状态由父级（DeskPage 的统一工具栏）持有，本视图只收值与回调。
 * 这里用一个真实的 state 容器模拟父级，让「点筛选 → 回调 → 重新取数」这条链路
 * 能被端到端验证；单独断言回调被调用的用例见下面 `filter calls` describe。
 */
type InboxProps = Parameters<typeof InboxView>[0]

/**
 * 父级侧的最小工具栏替身：统一工具栏本尊在 DeskPage 里、不归本视图，
 * 这里只放几个按钮，把「改父级状态 → 传新 props 给 InboxView」的链路跑通。
 */
function ParentToolbar({
  onSource,
  onUnread,
  onSearch,
}: {
  onSource: () => void
  onUnread: () => void
  onSearch: () => void
}) {
  return (
    <>
      <button type="button" onClick={onSource}>
        切到邮箱
      </button>
      <button type="button" onClick={onUnread}>
        打开未读
      </button>
      <button type="button" onClick={onSearch}>
        搜索执行
      </button>
    </>
  )
}

function ControlledHarness({
  initial,
  onSourceChange,
  onSearchChange,
  onUnreadOnlyChange,
}: {
  initial?: Partial<InboxProps>
  onSourceChange?: (s: InboxProps['source']) => void
  onSearchChange?: (v: string) => void
  onUnreadOnlyChange?: (v: boolean) => void
}) {
  const [source, setSource] = useState<InboxProps['source']>(initial?.source ?? 'all')
  const [search, setSearch] = useState(initial?.search ?? '')
  const [unreadOnly, setUnreadOnly] = useState(initial?.unreadOnly ?? false)
  return (
    <>
      <ParentToolbar
        onSource={() => setSource('imap')}
        onUnread={() => setUnreadOnly(true)}
        onSearch={() => setSearch('执行')}
      />
      <InboxView
        // 形态由用例指定，缺省列表：本文件里绝大多数断言（附件胶囊位置、
        // 拖动顺序、分组标题）都是照行形态写的，卡片形态由
        // InboxCardItem.dom.test.tsx 单独盯。
        viewMode={initial?.viewMode ?? 'list'}
        source={source}
        onSourceChange={(s) => {
          onSourceChange?.(s)
          setSource(s)
        }}
        search={search}
        onSearchChange={(v) => {
          onSearchChange?.(v)
          setSearch(v)
        }}
        unreadOnly={unreadOnly}
        onUnreadOnlyChange={(v) => {
          onUnreadOnlyChange?.(v)
          setUnreadOnly(v)
        }}
      />
    </>
  )
}

/** 包一层路由 + query 外壳。`initialEntries` 给深链接用例指定起始 URL。 */
function wrap(
  harness: Partial<Parameters<typeof ControlledHarness>[0]> = {},
  initialEntries: string[] = ['/inbox'],
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={initialEntries}>
        <Routes>
          <Route path="/inbox" element={<ControlledHarness {...harness} />} />
          <Route path="/material-prep/:id" element={<div>材料预处理页</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  dlMock.withDownloadTicket.mockClear()
  dlMock.withDownloadTicket.mockImplementation(async (u: string) => `${u}?ticket=TICKET123`)
  dlMock.downloadUrl.mockClear()
  apiMock.listInbox.mockReset()
  apiMock.getInboxMessage.mockReset()
  apiMock.setReadState.mockReset().mockResolvedValue({ ok: true, message_id: 1, is_read: true, read_at: '' })
  apiMock.convertToPack.mockReset().mockResolvedValue({ ok: true, message_id: 1, pack_id: 99 })
  apiMock.listSources.mockReset().mockResolvedValue([])
  apiMock.getInboxMessage.mockResolvedValue({
    id: 1,
    subject: '（20XX）粤0606执保XXXX号 - 告知书',
    body_text: '请于本通知送达后三日内提交材料。',
    body_html: '',
    attachments: [
      { filename: '裁定书.pdf', original_filename: '裁定书.pdf', size: 100, content_type: 'application/pdf', part_index: 0 },
    ],
  })
})

/**
 * 点开一行。
 *
 * 行本体现在是 `<li>`，可点的主操作是铺满整行的「打开：<主题>」按钮
 * （行内还要放预览/展开按钮，不能嵌套在 `<button>` 里，见 InboxRowItem 的注释）。
 * jsdom 不做命中测试，点文字不会冒泡到覆盖层，所以必须点那个按钮本身。
 */
async function clickRow(subject: string | RegExp) {
  const name = typeof subject === 'string' ? new RegExp(`打开：${subject}`) : new RegExp(`打开：.*${subject.source}`)
  fireEvent.click(await screen.findByRole('button', { name }))
}

describe('InboxView：形态（列表 / 卡片）', () => {
  it('viewMode="grid" 渲染卡片墙，主操作的可访问名不变', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    const { container } = wrap({ initial: { viewMode: 'grid' } })

    // 同一条消息，形态换了但「打开：<主题>」这个名字不变——
    // 上面十来个用例全押在这条可访问名上，换形态不该改它们。
    await clickRow(/执保XXXX号/)

    const card = container.querySelector('article')!
    expect(card).toBeTruthy()
    // 卡片墙的栅格必须带列数上限（auto-fill 会在 2560px 出 7 列）
    const grid = container.querySelector('.\\@container .grid') as HTMLElement
    expect(grid.className).toContain('@min-[1580px]:grid-cols-5')
    expect(grid.className).not.toContain('auto-fill')
    // 卡片必须**在**这个栅格里：只断言"页面上存在一个带该类名的元素"，
    // 重构时把卡片挪出栅格包裹层也照样绿。
    expect(grid.contains(card)).toBe(true)
    // 抽屉已经打开 → 列表层把 active 传给了卡片（`activeId === row.id` 的接线）。
    // 写成常量 false 也不会有别的用例红，所以这里必须真验。
    expect(card.className).toContain('ring-1')
    // 行形态的分隔线模型不该出现在卡片墙里
    expect(container.querySelector('ul.divide-y')).toBeNull()
  })

  it('viewMode="list" 仍是行形态（默认值，行内有分隔线）', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    const { container } = wrap({ initial: { viewMode: 'list' } })
    await screen.findByText(/执保XXXX号/)
    expect(container.querySelector('ul.divide-y')).toBeTruthy()
    expect(container.querySelector('article')).toBeNull()
  })

  it('卡片形态的附件预览由列表层统一持有：点胶囊弹一个预览，不打开抽屉', async () => {
    apiMock.listInbox.mockResolvedValue([
      row({
        id: 1,
        attachments: [
          { filename: '裁定书.pdf', original_filename: '裁定书.pdf', size: 100, content_type: 'application/pdf', part_index: 0 },
        ],
      }),
    ])
    wrap({ initial: { viewMode: 'grid' } })

    fireEvent.click(await screen.findByRole('button', { name: /预览附件/ }))
    const root = await screen.findByRole('region', { name: '附件预览' })
    expect(within(root).getByRole('heading', { name: '裁定书.pdf' })).toBeTruthy()
    // 看附件 ≠ 看过这条消息：不该开详情抽屉，也不该标已读
    expect(screen.queryByRole('dialog', { name: '消息详情' })).toBeNull()
    expect(apiMock.setReadState).not.toHaveBeenCalled()
  })

  it('卡片形态的加载骨架是「卡片形」而不是行形（数据到位不跳）', async () => {
    // 永不 resolve 的 promise：把视图钉在加载态
    apiMock.listInbox.mockReturnValue(new Promise(() => {}))
    const { container } = wrap({ initial: { viewMode: 'grid' } })
    expect(await screen.findByText('加载收件箱…')).toBeTruthy()
    expect(container.querySelectorAll('[data-skeleton-card="inbox"]').length).toBeGreaterThan(0)
    // 行形骨架不该同时出现，否则两种盒子都在、高度必然跳
    expect(container.querySelectorAll('[data-skeleton-row="inbox"]').length).toBe(0)
  })
})

describe('InboxView', () => {
  it('渲染消息行（页面标题与阶段页签由 DeskPage 提供，不归本视图）', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    wrap()
    expect(await screen.findByText(/执保XXXX号/)).toBeTruthy()
    // 筛选控件已上提到统一工具栏，本视图不再自带二级筛选条
    expect(screen.queryByRole('button', { name: '邮箱' })).toBeNull()
    expect(screen.queryByPlaceholderText('搜主题 / 发件人')).toBeNull()
  })

  it('source 受控 prop 变化会用对应 source_type 重新取数', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    wrap({ initial: { source: 'all' } })
    await screen.findByText(/执保XXXX号/)
    expect(apiMock.listInbox).toHaveBeenLastCalledWith(expect.objectContaining({ source: 'all' }), expect.anything())

    // 换一次受控值 = 工具栏里换了档位
    fireEvent.click(screen.getByRole('button', { name: '切到邮箱' }))
    await waitFor(() => {
      expect(apiMock.listInbox).toHaveBeenLastCalledWith(expect.objectContaining({ source: 'imap' }), expect.anything())
    })
  })

  it('点开一行 → 抽屉出现并标记已读', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    wrap()
    await clickRow(/执保XXXX号/)
    expect(await screen.findByRole('dialog', { name: '消息详情' })).toBeTruthy()
    // 未读消息点开即标已读
    await waitFor(() => {
      expect(apiMock.setReadState).toHaveBeenCalledWith(1, true)
    })
  })

  it('已读的消息点开不重复发标记请求', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1, is_read: true })])
    wrap()
    await clickRow(/执保XXXX号/)
    await screen.findByRole('dialog', { name: '消息详情' })
    expect(apiMock.setReadState).not.toHaveBeenCalled()
  })

  it('抽屉内转材料包 → 跳材料预处理详情（闭环）', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1, has_attachments: true, converted_message_id: null })])
    wrap()
    await clickRow(/执保XXXX号/)
    const btn = await screen.findByRole('button', { name: /转材料包并打开/ })
    fireEvent.click(btn)
    await waitFor(() => {
      expect(apiMock.convertToPack).toHaveBeenCalledWith(1)
    })
    // 跳转后落到材料预处理路由
    expect(await screen.findByText('材料预处理页')).toBeTruthy()
  })

  // 回归：附件预览/下载曾用裸 <a href> 打开后端端点，浏览器带不上 JWT、
  // 后端又刻意不收 ?token=，导致任何账号都是 401（「用自己的账号下载自己的
  // 一张网材料也失败」，与权限无关）。必须经一次性下载票据换 ?ticket=。
  it('新窗口预览：先换下载票据，再带 ticket 开新标签', async () => {
    const openSpy = vi.fn()
    vi.stubGlobal('open', openSpy)
    apiMock.listInbox.mockResolvedValue([row({ id: 1, has_attachments: true })])
    wrap()
    await clickRow(/执保XXXX号/)
    fireEvent.click(await screen.findByRole('button', { name: '在新窗口打开附件' }))

    await waitFor(() => expect(dlMock.withDownloadTicket).toHaveBeenCalled())
    // 换票的入参必须是 preview 端点，且不含任何 JWT
    const arg = dlMock.withDownloadTicket.mock.calls[0]?.[0] as string
    expect(arg).toBe('/api/v1/inbox/messages/1/attachments/0/preview')
    await waitFor(() => expect(openSpy).toHaveBeenCalled())
    expect(String(openSpy.mock.calls[0]?.[0])).toContain('ticket=TICKET123')
    vi.unstubAllGlobals()
  })

  it('应用内预览：打开消息详情就自动在侧栏内联渲染，不换票、不开新标签、不跳二级页', async () => {
    const openSpy = vi.fn()
    vi.stubGlobal('open', openSpy)
    apiMock.listInbox.mockResolvedValue([row({ id: 1, has_attachments: true })])
    wrap()
    await clickRow(/执保XXXX号/)
    const drawer = await screen.findByRole('dialog', { name: '消息详情' })

    // 不点眼睛：消息详情加载完自动在侧栏（消息详情 aside）内原位渲染，不额外弹居中 Dialog
    const region = await within(drawer).findByRole('region', { name: '附件预览' })
    expect(within(region).getByRole('heading', { name: '裁定书.pdf' })).toBeTruthy()
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    // 正文仍同屏（不再整块替换消息内容）
    expect(within(drawer).getByText('请于本通知送达后三日内提交材料。')).toBeTruthy()
    // 自动预览不换票（票据是给「新窗口/下载」用的）、不开新标签、也不跳到材料预处理页
    expect(dlMock.withDownloadTicket).not.toHaveBeenCalled()
    expect(openSpy).not.toHaveBeenCalled()
    expect(screen.queryByText('材料预处理页')).toBeNull()
    // 打开抽屉只标一次已读（来自点开行），自动预览不额外触发
    await waitFor(() => expect(apiMock.setReadState).toHaveBeenCalledTimes(1))
    vi.unstubAllGlobals()
  })

  it('侧栏内联预览可翻页：自动出现后页码 1 / 24 → 点下一页变 2 / 24', async () => {
    pdfMock.loadPdfDocument.mockResolvedValueOnce({ numPages: 24 })
    apiMock.getInboxMessage.mockResolvedValue({
      id: 1,
      subject: '（20XX）粤0606执保XXXX号 - 告知书',
      body_text: '请于本通知送达后三日内提交材料。',
      body_html: '',
      attachments: [
        { filename: '裁定书.pdf', original_filename: '裁定书.pdf', size: 100, content_type: 'application/pdf', part_index: 0 },
      ],
    })
    apiMock.listInbox.mockResolvedValue([row({ id: 1, has_attachments: true })])
    wrap()
    await clickRow(/执保XXXX号/)
    const drawer = await screen.findByRole('dialog', { name: '消息详情' })

    // 不再需要先点「预览附件」：自动预览直接出现在抽屉里
    expect(await within(drawer).findByText('1 / 24')).toBeTruthy()
    fireEvent.click(within(drawer).getByRole('button', { name: '下一页' }))
    expect(await within(drawer).findByText('2 / 24')).toBeTruthy()
    // 真正把页码交给渲染器（不只是改 UI 数字）
    await waitFor(() => expect(pdfMock.renderPdfPage.mock.calls.at(-1)?.[1]).toBe(2))
  })

  it('抽屉多附件：自动预览第一份 PDF；点清单第二份切到第二份，不新增 dialog', async () => {
    apiMock.getInboxMessage.mockResolvedValue({
      id: 1,
      subject: '（20XX）粤0606执保XXXX号 - 告知书',
      body_text: '请于本通知送达后三日内提交材料。',
      body_html: '',
      attachments: [
        { filename: '裁定书.pdf', original_filename: '裁定书.pdf', size: 100, content_type: 'application/pdf', part_index: 0 },
        { filename: '证据清单.pdf', original_filename: '证据清单.pdf', size: 100, content_type: 'application/pdf', part_index: 1 },
      ],
    })
    apiMock.listInbox.mockResolvedValue([
      row({ id: 1, has_attachments: true, attachment_count: 2 }),
    ])
    wrap()
    await clickRow(/执保XXXX号/)
    const drawer = await screen.findByRole('dialog', { name: '消息详情' })
    const region = await within(drawer).findByRole('region', { name: '附件预览' })
    expect(within(region).getByRole('heading', { name: '裁定书.pdf' })).toBeTruthy()

    const list = await within(drawer).findByRole('list', { name: '附件清单' })
    fireEvent.click(within(list).getByRole('button', { name: /证据清单\.pdf/ }))

    await waitFor(() =>
      expect(within(region).getByRole('heading', { name: '证据清单.pdf' })).toBeTruthy(),
    )
    await waitFor(() => expect(bytesMock.fetchAttachmentBytes).toHaveBeenCalledWith(1, 1))
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
  })

  it('下载附件：先换下载票据，再以带 ticket 的 URL 触发下载', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1, has_attachments: true })])
    wrap()
    await clickRow(/执保XXXX号/)
    fireEvent.click(await screen.findByRole('button', { name: '下载附件' }))

    await waitFor(() => expect(dlMock.withDownloadTicket).toHaveBeenCalled())
    expect(dlMock.withDownloadTicket.mock.calls[0]?.[0]).toBe(
      '/api/v1/inbox/messages/1/attachments/0/download',
    )
    await waitFor(() => expect(dlMock.downloadUrl).toHaveBeenCalled())
    expect(String(dlMock.downloadUrl.mock.calls[0]?.[0])).toContain('ticket=TICKET123')
  })

  it('附件按钮不再渲染裸 <a href> 指向受保护端点（否则必然 401）', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1, has_attachments: true })])
    wrap()
    await clickRow(/执保XXXX号/)
    await screen.findByRole('button', { name: '预览附件' })
    const links = Array.from(document.querySelectorAll('a[href*="/attachments/"]'))
    expect(links).toHaveLength(0)
  })

  it('无附件的通知类消息不给转材料包按钮，并说明原因', async () => {
    apiMock.listInbox.mockResolvedValue([
      row({ id: 1, source_type: 'imap', has_attachments: false, attachment_count: 0 }),
    ])
    wrap()
    await clickRow(/执保XXXX号/)
    await screen.findByRole('dialog', { name: '消息详情' })
    expect(screen.queryByRole('button', { name: /转材料包/ })).toBeNull()
    expect(screen.getByText(/没有附件，无可拆分材料/)).toBeTruthy()
  })

  it('已转过材料包的消息直接给「打开已转的材料包」', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1, converted_message_id: 42 })])
    wrap()
    await clickRow(/执保XXXX号/)
    expect(await screen.findByRole('button', { name: /打开已转的材料包/ })).toBeTruthy()
  })

  it('材料包来源给「打开材料预处理」', async () => {
    apiMock.listInbox.mockResolvedValue([
      row({ id: 5, source_type: 'manual_upload', source_name: '前端材料预处理上传', subject: '手动上传材料' }),
    ])
    wrap()
    await clickRow('手动上传材料')
    expect(await screen.findByRole('button', { name: /打开材料预处理/ })).toBeTruthy()
  })

  it('unreadOnly / search 受控 prop 变化会带进取数参数', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    wrap()
    await screen.findByText(/执保XXXX号/)

    fireEvent.click(screen.getByRole('button', { name: '打开未读' }))
    await waitFor(() => {
      expect(apiMock.listInbox).toHaveBeenLastCalledWith(expect.objectContaining({ unreadOnly: true }), expect.anything())
    })

    fireEvent.click(screen.getByRole('button', { name: '搜索执行' }))
    await waitFor(() => {
      expect(apiMock.listInbox).toHaveBeenLastCalledWith(expect.objectContaining({ search: '执行' }), expect.anything())
    })
  })

  it('空列表按筛选条件给不同空态文案', async () => {
    apiMock.listInbox.mockResolvedValue([])
    wrap()
    expect(await screen.findByText('收件箱是空的')).toBeTruthy()
  })
})

describe('筛选状态受控：深链接与回调', () => {
  it('深链接 ?message=<id> 命中时自动展开抽屉', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 7, subject: '到账通知 - 深链接目标' })])
    wrap({}, ['/inbox?message=7'])

    expect(await screen.findByText('到账通知 - 深链接目标')).toBeTruthy()
    expect(await screen.findByRole('dialog', { name: '消息详情' })).toBeTruthy()
  })

  it('目标消息被筛掉时通过回调放开父级筛选，而不是静默失败', async () => {
    // 第一次（带筛选的）请求返回空，放开筛选后返回目标行
    apiMock.listInbox.mockImplementation(async (params: { source?: string; unreadOnly?: boolean; search?: string }) =>
      params.source === 'court_sms' ? [] : [row({ id: 9, subject: '被筛选挡住的到账通知' })],
    )
    const onSourceChange = vi.fn()
    const onUnreadOnlyChange = vi.fn()
    const onSearchChange = vi.fn()

    wrap(
      {
        initial: { source: 'court_sms', unreadOnly: true, search: '旧关键词' },
        onSourceChange,
        onUnreadOnlyChange,
        onSearchChange,
      },
      ['/inbox?message=9'],
    )

    await waitFor(() => expect(onSourceChange).toHaveBeenCalledWith('all'))
    expect(onUnreadOnlyChange).toHaveBeenCalledWith(false)
    expect(onSearchChange).toHaveBeenCalledWith('')
    // 放开筛选后重新取数并命中目标
    expect(await screen.findByText('被筛选挡住的到账通知')).toBeTruthy()
    expect(await screen.findByRole('dialog', { name: '消息详情' })).toBeTruthy()
  })

  it('未带筛选时深链接不会误调筛选回调', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 11, subject: '已在当前列表内' })])
    const onSourceChange = vi.fn()
    const onUnreadOnlyChange = vi.fn()
    const onSearchChange = vi.fn()

    wrap({ onSourceChange, onUnreadOnlyChange, onSearchChange }, ['/inbox?message=11'])

    expect(await screen.findByRole('dialog', { name: '消息详情' })).toBeTruthy()
    expect(onSourceChange).not.toHaveBeenCalled()
    expect(onUnreadOnlyChange).not.toHaveBeenCalled()
    expect(onSearchChange).not.toHaveBeenCalled()
  })
})

describe('空态区分「暂无消息」与「通路未接入」', () => {
  it('法院短信档位为空时给出专门的接入说明，而不是「暂无消息」', async () => {
    apiMock.listInbox.mockResolvedValue([])
    wrap({ initial: { source: 'court_sms' } })

    // 关键：不能退化成通用空态文案——那会让用户以为等一等就有数据
    expect(await screen.findByText('法院短信暂未接入收件箱')).toBeTruthy()
    expect(screen.queryByText('这一分类下暂无消息')).toBeNull()
  })

  it('法院短信空态提供前往管理的入口', async () => {
    apiMock.listInbox.mockResolvedValue([])
    wrap({ initial: { source: 'court_sms' } })

    const link = await screen.findByRole('link', { name: /前往法院短信管理/ })
    expect(link.getAttribute('href')).toContain('/admin/automation/courtsms/')
  })

  it('邮箱档位为空时仍是通用空态文案（该通路是通的）', async () => {
    apiMock.listInbox.mockResolvedValue([])
    wrap({ initial: { source: 'imap' } })

    expect(await screen.findByText('这一分类下暂无消息')).toBeTruthy()
    expect(screen.queryByText('法院短信暂未接入收件箱')).toBeNull()
  })
})

describe('InboxView：抽屉进出场动画', () => {
  /**
   * 退场用 `setTimeout` 收尾（不是 `animationend`——jsdom 不派发，见 drawer-motion.ts）。
   * 所以这里只能断言三件事：① 点关闭后**立即**仍在（在播退场）；② 类名已切到
   * `animate-out`；③ 定时器到点后真的卸载。视觉是否丝滑只能真机看。
   */
  async function openDrawer() {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 })])
    wrap()
    await clickRow(/执保XXXX号/)
    return await screen.findByRole('dialog', { name: '消息详情' })
  }

  afterEach(() => {
    vi.useRealTimers()
  })

  it('点「关闭」：先切到退场态（仍挂载），定时器到点才卸载', async () => {
    const dialog = await openDrawer()
    expect(dialog.getAttribute('data-state')).toBe('open')
    expect(dialog.className).toContain('slide-in-from-right')

    // 开完之后再开假时钟：前面 openDrawer 里的 findByRole 需要真时钟
    vi.useFakeTimers()
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))

    // ① 立即仍在 —— 这一帧正是「有动画」与「硬切」的分水岭
    const closing = screen.getByRole('dialog', { name: '消息详情' })
    expect(closing.getAttribute('data-state')).toBe('closed')
    expect(closing.className).toContain('slide-out-to-right')
    // 退场期间不再接收点击，否则 220ms 里会挡住用户对页面的下一次操作
    expect(closing.className).toContain('pointer-events-none')

    // ② 到点才卸载
    act(() => {
      vi.advanceTimersByTime(DRAWER_EXIT_SETTLE_MS + 1)
    })
    expect(screen.queryByRole('dialog', { name: '消息详情' })).toBeNull()
  })

  it('减少动效：点了就立刻消失，不等那 220ms', async () => {
    await openDrawer()
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    try {
      fireEvent.click(screen.getByRole('button', { name: '关闭' }))
      // 等待归零后 setTimeout(…, 0) 仍是异步的，但只需一个宏任务
      await waitFor(() => expect(screen.queryByRole('dialog', { name: '消息详情' })).toBeNull())
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('加载更多：满页时给按钮，点击按游标取下一页并追加，不足页给末页计数', async () => {
    // 第一页满 50 条（INBOX_PAGE_SIZE）→ hasNextPage；第二页不足 50 → 末页
    const fullPage = Array.from({ length: 50 }, (_, i) =>
      row({ id: i + 1, subject: `邮件 ${i + 1}`, received_at: new Date(2026, 0, 1, 12, 0, i).toISOString() }),
    )
    apiMock.listInbox.mockResolvedValueOnce(fullPage).mockResolvedValueOnce([
      row({ id: 51, subject: '第二页的邮件', received_at: new Date(2026, 0, 1, 11, 0, 0).toISOString() }),
    ])
    wrap()

    const more = await screen.findByRole('button', { name: '加载更多' })
    fireEvent.click(more)

    await waitFor(() => expect(apiMock.listInbox).toHaveBeenCalledTimes(2))
    const secondCall = apiMock.listInbox.mock.calls[1]?.[0] as { cursor?: string; limit?: number }
    expect(secondCall.limit).toBe(50)
    // 游标 = 第一页最后一条的 received_at 原文 + id
    const last = fullPage[fullPage.length - 1]!
    expect(secondCall.cursor).toBe(`${last.received_at}|${last.id}`)

    // 第二页追加在后面（不是替换），末页不再给按钮
    expect(await screen.findByText('第二页的邮件')).toBeTruthy()
    await waitFor(() => expect(screen.queryByRole('button', { name: '加载更多' })).toBeNull())
    expect(screen.getByText('已全部加载 51 条')).toBeTruthy()
  })

  it('加载更多失败：保留已加载内容，原地重试能接着加载', async () => {
    const fullPage = Array.from({ length: 50 }, (_, i) =>
      row({ id: i + 1, subject: `邮件 ${i + 1}`, received_at: new Date(2026, 0, 1, 12, 0, i).toISOString() }),
    )
    apiMock.listInbox
      .mockResolvedValueOnce(fullPage)
      .mockRejectedValueOnce(new Error('网络断开'))
      .mockResolvedValueOnce([row({ id: 51, subject: '重试后的邮件' })])
    wrap()

    fireEvent.click(await screen.findByRole('button', { name: '加载更多' }))
    expect(await screen.findByText(/加载更多失败/)).toBeTruthy()
    // 第一页内容仍在
    expect(screen.getByText('邮件 1')).toBeTruthy()
    expect(screen.getByText('邮件 50')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(await screen.findByText('重试后的邮件')).toBeTruthy()
  })

  it('退场途中又点了另一条：取消退场、直接换内容重新入场', async () => {
    apiMock.listInbox.mockResolvedValue([row({ id: 1 }), row({ id: 2, subject: '举证通知书' })])
    wrap()
    await clickRow(/执保XXXX号/)
    await screen.findByRole('dialog', { name: '消息详情' })

    vi.useFakeTimers()
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    expect(screen.getByRole('dialog', { name: '消息详情' }).getAttribute('data-state')).toBe('closed')

    // 关掉假时钟再用真时钟点第二条：RTL 的查询本身不依赖定时器，但
    // clickRow 内部是 findByRole（waitFor），假时钟下会卡住
    vi.useRealTimers()
    await clickRow(/举证通知书/)

    const dialog = screen.getByRole('dialog', { name: '消息详情' })
    // 回到 open 态，而不是"淡出到一半又跳回来"
    expect(dialog.getAttribute('data-state')).toBe('open')
    // 内容确实换成了第二条（`within(dialog)` 收窄：列表行里也有同名文本）
    expect(within(dialog).getByRole('heading', { name: '举证通知书' })).toBeTruthy()
    // 旧定时器已被取消：推进到原本的收尾时刻也不该把它关掉
    vi.useFakeTimers()
    act(() => {
      vi.advanceTimersByTime(DRAWER_EXIT_SETTLE_MS + 1)
    })
    expect(screen.getByRole('dialog', { name: '消息详情' })).toBeTruthy()
  })

  it('转材料包是跳走型关闭：不播退场，立刻卸载并导航', async () => {
    apiMock.listInbox.mockResolvedValue([
      row({
        id: 1,
        attachments: [
          {
            filename: '裁定书.pdf',
            original_filename: '裁定书.pdf',
            size: 100,
            content_type: 'application/pdf',
            part_index: 0,
          },
        ],
      }),
    ])
    wrap()
    await clickRow(/执保XXXX号/)

    fireEvent.click(await screen.findByRole('button', { name: /转材料包并打开/ }))

    // 路由已经换页：抽屉随之消失，不需要（也不应该）等 220ms 退场
    expect(await screen.findByText('材料预处理页')).toBeTruthy()
    expect(screen.queryByRole('dialog', { name: '消息详情' })).toBeNull()
  })
})
