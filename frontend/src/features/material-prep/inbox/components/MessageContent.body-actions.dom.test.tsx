// @vitest-environment jsdom
/**
 * 收件箱消息内容的**正文三态**与其余动作按钮（jsdom）。
 *
 * 与 `MessageContent.dom.test.tsx` 的分工：那份钉「提交短信流程 / 归档到文件夹」的
 * 出现条件与动作。这份补它没覆盖、但真出过事或一错就静默的几块：
 *
 * 1. **正文三态必须各有归宿**：有纯文本原样展示（法院正文常拿空格对表格，富文本
 *    渲染会搅碎）、**只有 HTML 也要渲染**（银行到账通知 / Outlook 导出件只有
 *    text/html，曾经两不沾渲染成一片空白）、两者都没有才说「没有正文内容」。
 * 2. **详情加载失败要与「没有正文」分开**：都渲染成空白的话，律师会以为这封邮件
 *    本来就没内容，而真相是请求挂了。
 * 3. **详情没带 attachments 字段时不能崩**（老数据 / 投影差异）。
 * 4. **动作的入口语义**：打开已有材料包（两种文案）、转材料包失败给 toast、
 *    「存到文件夹」菜单里「拆分并存入案件卷宗」说明「已开始」（后台跑分钟级）、
 *    「复制到本地归档文件夹」回调只在成功后触发、「选案件并存入卷宗」在侧栏内联展开选择面板。
 * 5. **在途按钮必须 disabled 且转圈**：三个入队动作都是「点一下就在后台跑一遍
 *    OCR + 分段」，连点会让同一封邮件被拆两次。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { toast } from 'sonner'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  getInboxMessage: vi.fn(),
  convertToPack: vi.fn(),
  fileInboxMessageToCase: vi.fn(),
  archiveInboxMessage: vi.fn(),
  submitMessageToSms: vi.fn(),
  fetchAttachmentThumbnail: vi.fn(async () => new Blob([new Uint8Array([1, 2, 3])], { type: 'image/jpeg' })),
  getContractMatch: vi.fn(),
}))

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    getInboxMessage: apiMock.getInboxMessage,
    convertToPack: apiMock.convertToPack,
    fileInboxMessageToCase: apiMock.fileInboxMessageToCase,
    archiveInboxMessage: apiMock.archiveInboxMessage,
    submitMessageToSms: apiMock.submitMessageToSms,
    fetchAttachmentThumbnail: apiMock.fetchAttachmentThumbnail,
    getContractMatch: apiMock.getContractMatch,
  }
})

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

// 预览弹窗与查看器静态依赖 pdf.js（worker/wasm 初始化），jsdom 里必须打桩
vi.mock('@/lib/pdf', () => ({
  loadPdfDocument: vi.fn(async () => ({ numPages: 1 })),
  renderPdfPage: vi.fn(async () => document.createElement('canvas')),
}))

import { MessageContent, type MessageContentRow } from './MessageContent'
import type { InboxAttachment, ReturnedFiling } from '../types'

/** 列表行投影（判定三件套 + id）：按钮只看这几个字段 */
function row(over: Partial<MessageContentRow> & { id: number }): MessageContentRow {
  return {
    source_type: 'court',
    has_attachments: true,
    converted_message_id: null,
    is_read: true,
    ...over,
  }
}

function attachment(over: Partial<InboxAttachment> = {}): InboxAttachment {
  return {
    filename: '起诉状.pdf',
    original_filename: '起诉状.pdf',
    custom_filename: null,
    size: 2048,
    content_type: 'application/pdf',
    part_index: 0,
    page_count: 3,
    expanded_from: null,
    ...over,
  }
}

/** 详情投影；`attachments` 默认显式给 undefined 由用例自己决定要不要带 */
function detail(over: {
  id?: number
  subject?: string
  body_text?: string
  body_html?: string
  attachments?: InboxAttachment[] | undefined
} = {}) {
  return {
    id: over.id ?? 1,
    subject: over.subject ?? '（20XX）粤0606执保XXXX号 - 送达回证',
    body_text: over.body_text ?? '',
    body_html: over.body_html ?? '',
    attachments: over.attachments,
  }
}

function returnedFiling(over: Partial<ReturnedFiling> & { inbox_message_id: number }): ReturnedFiling {
  return {
    id: 1,
    status: 'needs_confirm',
    target_kind: 'case',
    status_label: '待归位',
    case_id: null,
    case_name: '',
    matched_by: 'none',
    review_reason: '',
    version_findings: [],
    folder_path: '',
    files: [],
    segments: [],
    candidates: [],
    error: '',
    created_at: new Date().toISOString(),
    ...over,
  }
}

function renderContent(
  data: MessageContentRow,
  props: {
    onConverted?: (packId: number) => void
    onOpenPack?: (packId: number) => void
    onArchive?: () => void
    returnedFiling?: ReturnedFiling
  } = {},
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      {/* imap 消息会渲染「可能关联的在办项目」面板，那里用 useNavigate */}
      <MemoryRouter>
        <MessageContent row={data} {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** 永不 resolve：把「请求在途」这个瞬间停住 */
const never = () => new Promise<never>(() => undefined)

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.getContractMatch.mockResolvedValue({
    status: 'none',
    candidates: [],
    extracted_amounts: [],
    extracted_case_numbers: [],
  })
  apiMock.convertToPack.mockResolvedValue({ pack_id: 77 })
  apiMock.fileInboxMessageToCase.mockResolvedValue({ success: true, queued: true })
  apiMock.archiveInboxMessage.mockResolvedValue({
    success: true,
    folder_name: '2026-11-30-到账通知',
    folder_path: '/tmp/归档/2026-11-30-到账通知',
    files: ['invoice.pdf'],
    summary: '',
    created: true,
  })
})

/** Radix 下拉菜单由 pointerDown 打开（不是 click）；打开后取 portal 里的 menu */
async function openFolderMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: /存到文件夹/ }), {
    button: 0,
    ctrlKey: false,
    pointerType: 'mouse',
  })
  return await screen.findByRole('menu')
}

describe('MessageContent：正文三态', () => {
  it('有纯文本：原样放在 <pre> 里（空格对齐的表格不能被富文本搅碎）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ body_text: '  项目一    100000\n  项目二    200000' }))
    const { container } = renderContent(row({ id: 1 }))

    await waitFor(() => expect(container.querySelector('pre')).toBeTruthy())
    // 缩进原样保留（whitespace-pre-wrap），不是被浏览器折叠成一行
    expect(container.querySelector('pre')?.textContent).toBe('  项目一    100000\n  项目二    200000')
    expect(container.querySelector('iframe')).toBeNull()
  })

  it('只有 HTML（银行到账 / Outlook 导出件）：渲染 iframe 正文，不再是一片空白', async () => {
    apiMock.getInboxMessage.mockResolvedValue(
      detail({ body_text: '', body_html: '<html><body><p>您的账户到账 100.00 元</p></body></html>' }),
    )

    renderContent(row({ id: 1 }))

    // iframe 带标题，读屏与演示脚本都能定位到「这一块是邮件正文」
    expect(await screen.findByTitle('邮件正文')).toBeTruthy()
  })

  it('两者都没有：直说「这条消息没有正文内容」（不是静默留白）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ body_text: '   ', body_html: '\n' }))

    renderContent(row({ id: 1 }))

    expect(await screen.findByText('这条消息没有正文内容')).toBeTruthy()
  })

  it('详情加载失败：说「正文加载失败」并带上后端原因，不与「没有正文」混为一谈', async () => {
    apiMock.getInboxMessage.mockRejectedValue(
      Object.assign(new Error('boom'), { data: { message: '正文接口 502' } }),
    )

    renderContent(row({ id: 1 }))

    expect(await screen.findByText(/正文接口 502/)).toBeTruthy()
    expect(screen.queryByText('这条消息没有正文内容')).toBeNull()
  })

  it('详情没带 attachments 字段时不崩，也不画「附件」小节（老数据就这样）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ body_text: '正文在此', attachments: undefined }))

    renderContent(row({ id: 1 }))

    await screen.findByText('正文在此')
    expect(screen.queryByText('附件')).toBeNull()
  })
})

describe('MessageContent：打开已有材料包', () => {
  it('材料包来源：按钮写「打开材料预处理」，点击把包 id 交给父级', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 21, body_text: '正文' }))
    const onOpenPack = vi.fn()

    renderContent(row({ id: 21, source_type: 'manual_upload' }), { onOpenPack })

    fireEvent.click(await screen.findByRole('button', { name: /打开材料预处理/ }))
    expect(onOpenPack).toHaveBeenCalledWith(21)
  })

  it('外部来源已转过：按钮写「打开已转的材料包」，打开的是那次转换的包 id', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 31, body_text: '正文' }))
    const onOpenPack = vi.fn()

    renderContent(row({ id: 31, source_type: 'imap', converted_message_id: 42 }), { onOpenPack })

    fireEvent.click(await screen.findByRole('button', { name: /打开已转的材料包/ }))
    expect(onOpenPack).toHaveBeenCalledWith(42)
  })
})

describe('MessageContent：三个入队动作的在途态', () => {
  it('转材料包：点下后 disabled（防同一封邮件被拆两次）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 41, body_text: '正文', attachments: [attachment()] }))
    apiMock.convertToPack.mockImplementation(never)

    renderContent(row({ id: 41, source_type: 'imap' }), { onConverted: vi.fn() })

    const convertBtn = await screen.findByRole('button', { name: /转材料包并打开/ })
    fireEvent.click(convertBtn)
    await waitFor(() => expect((convertBtn as HTMLButtonElement).disabled).toBe(true))
  })

  it('存到文件夹菜单：发起「拆分并存入案件卷宗」后触发器与菜单项各自 disabled', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 42, body_text: '正文', attachments: [attachment()] }))
    apiMock.fileInboxMessageToCase.mockImplementation(never)

    renderContent(row({ id: 42, source_type: 'imap' }))

    const menu = await openFolderMenu()
    fireEvent.click(within(menu).getByRole('menuitem', { name: /拆分并存入案件卷宗/ }))

    await waitFor(() =>
      expect((screen.getByRole('button', { name: /存到文件夹/ }) as HTMLButtonElement).disabled).toBe(true),
    )
  })

  it('存到文件夹菜单：发起「复制到本地归档文件夹」后触发器 disabled', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 43, body_text: '正文', attachments: [attachment()] }))
    apiMock.archiveInboxMessage.mockImplementation(never)

    renderContent(row({ id: 43, source_type: 'imap' }))

    const menu = await openFolderMenu()
    fireEvent.click(within(menu).getByRole('menuitem', { name: /复制到本地归档文件夹/ }))

    await waitFor(() =>
      expect((screen.getByRole('button', { name: /存到文件夹/ }) as HTMLButtonElement).disabled).toBe(true),
    )
  })
})

describe('MessageContent：动作结果反馈', () => {
  it('转材料包失败：toast 带后端原因（律师点了没反应最难受）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 51, body_text: '正文' }))
    apiMock.convertToPack.mockRejectedValue(Object.assign(new Error('x'), { data: { message: '转换队列已满' } }))
    const onConverted = vi.fn()

    renderContent(row({ id: 51 }), { onConverted })

    fireEvent.click(await screen.findByRole('button', { name: /转材料包并打开/ }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('转换队列已满'))
    expect(onConverted).not.toHaveBeenCalled()
  })

  it('拆分并存入案件卷宗：成功 toast 说明「已开始」（后台跑整本 OCR，不是当场完成）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 61, body_text: '正文', attachments: [attachment()] }))

    renderContent(row({ id: 61, source_type: 'imap' }))

    const menu = await openFolderMenu()
    fireEvent.click(within(menu).getByRole('menuitem', { name: /拆分并存入案件卷宗/ }))

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith('已开始拆分并存入卷宗，完成后到首页「机器人」里看结果'),
    )
    expect(apiMock.fileInboxMessageToCase).toHaveBeenCalledWith(61)
  })

  it('复制到本地归档文件夹：成功后通知外层（抽屉要关、首页展开要收起）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 71, body_text: '正文', attachments: [attachment()] }))
    const onArchive = vi.fn()

    renderContent(row({ id: 71, source_type: 'imap' }), { onArchive })

    const menu = await openFolderMenu()
    fireEvent.click(within(menu).getByRole('menuitem', { name: /复制到本地归档文件夹/ }))

    await waitFor(() => expect(onArchive).toHaveBeenCalledTimes(1))
    expect(apiMock.archiveInboxMessage).toHaveBeenCalledWith(71)
  })

  it('「选案件并存入卷宗」在侧栏内联展开选择面板（不弹居中 Dialog）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 81, body_text: '正文' }))

    renderContent(row({ id: 81, source_type: 'imap' }), {
      returnedFiling: returnedFiling({ id: 900, inbox_message_id: 81 }),
    })

    fireEvent.click(await screen.findByRole('button', { name: /选案件并存入卷宗/ }))

    expect(await screen.findByRole('region', { name: '选择案件或项目并存入卷宗' })).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('MessageContent：附件清单', () => {
  it('点附件名打开应用内预览（不换票、不跳页）', async () => {
    apiMock.getInboxMessage.mockResolvedValue(
      detail({
        id: 91,
        subject: '送达回证',
        body_text: '正文',
        // 展示名优先取 original_filename（用户改名前），两个都改才能在界面上看到「回证.pdf」
        attachments: [attachment({ filename: '回证.pdf', original_filename: '回证.pdf' })],
      }),
    )
    renderContent(row({ id: 91 }))

    const list = await screen.findByRole('list')
    fireEvent.click(within(list).getByRole('button', { name: /回证\.pdf/ }))

    // 预览改在侧栏内容区原位渲染（section 而不是居中 Dialog）
    const root = await screen.findByRole('region', { name: '附件预览' })
    expect(within(root).getByRole('heading', { name: '回证.pdf' })).toBeTruthy()
    // 同层不再同时显示正文/附件清单
    expect(screen.queryByText('正文')).toBeNull()
  })

  it('没有附件也没有材料包：直说「无可拆分材料」，不留一排空按钮', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 92, body_text: '通知正文', attachments: [] }))

    renderContent(row({ id: 92, source_type: 'imap', has_attachments: false }))

    expect(await screen.findByText('这条消息没有附件，无可拆分材料。')).toBeTruthy()
  })

  it('一张网无附件通知：说明是法院通知无附件，不套「无可拆分材料」', async () => {
    apiMock.getInboxMessage.mockResolvedValue(detail({ id: 93, body_text: '立案审核通过', attachments: [] }))

    renderContent(row({ id: 93, source_type: 'court', has_attachments: false }))

    expect(await screen.findByText('这是一条法院通知，无附件。')).toBeTruthy()
    expect(screen.queryByText('这条消息没有附件，无可拆分材料。')).toBeNull()
  })
})
