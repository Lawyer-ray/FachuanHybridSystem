// @vitest-environment jsdom
/**
 * 当事人速览抽屉（`PartyPreviewSheet`，列表页右键 / 👁 / 左键行打开的那一层）。
 *
 * 钉住五件事：
 * 1. **三态齐全**：加载说在加载、失败说清原因并给「重试」、**半份数据不算数据态**
 *    （详情到了但关联面没到，不许渲染半张卡——「这个人挂着什么」正是抽屉存在的理由）；
 * 2. **404 不吐技术串**：后端 404 经 `errMessage` 落到「当事人不存在，可能已被删除」，
 *    不许把 `Request failed with status code 404` 直接甩给律师；
 * 3. **就地改档**：只提交脏字段（后端 `exclude_unset`），失败时保住编辑态；
 * 4. **去向清楚**：有 `onOpenDetail` 时同窗跳 360，没有时退化成新窗口锚点；
 * 5. **开关模型**：关闭时编辑态复位、`partyId == null` 时整棵不渲染（退出动画靠父级
 *    保留最后一份 id，见 `PartyPreviewSheet` 文件头）。
 */
import { HTTPError } from 'ky'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    getParty: vi.fn(),
    getPartyRelations: vi.fn(),
    getPartyHistory: vi.fn(),
    updateParty: vi.fn(),
  }
})

import { toast } from 'sonner'

import { getParty, getPartyHistory, getPartyRelations, updateParty } from '../api'
import type { PartyDetail, PartyRelations } from '../types'
import { PartyPreviewSheet, type PartyPreviewSheetProps } from './PartyPreviewSheet'

const PARTY: PartyDetail = {
  id: 7,
  name: '张三',
  phone: '13800138000', // privacy-allow：虚构手机号
  address: '佛山市南海区桂城街道',
  client_type: 'natural',
  client_type_label: '自然人',
  id_number: '440600199001011233', // privacy-allow：虚构证件号
  legal_representative: '',
  legal_representative_id_number: '',
  is_our_client: true,
  identity_docs: [
    {
      id: 1,
      doc_type: 'id_card',
      doc_type_label: '身份证',
      file_path: '/media/id-card.jpg',
      expiry_date: '2030-01-01',
      uploaded_at: '2026-01-01T00:00:00Z',
    },
  ],
  identity_doc_status: 'complete',
  case_count: 2,
  contract_count: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const RELATIONS: PartyRelations = {
  cases: [
    { id: 11, contract_id: 21, name: '张三诉某公司劳动争议', case_type: '劳动争议', status: '在办', legal_status: '原告' },
    { id: 12, contract_id: 21, name: '某银行诉张三金融借款纠纷', case_type: '金融借款', status: '已结案', legal_status: '被告' },
  ],
  contracts: [{ id: 21, name: '张三委托代理合同', case_type: '民事', status: '在办', role: '委托人' }],
  supplementary_agreements: [],
  gsxt_tasks: [],
  property_clues: [{ id: 31, name: '某银行账户' }],
  deletable: false,
  blockers: [],
}

const getPartyMock = vi.mocked(getParty)
const relationsMock = vi.mocked(getPartyRelations)
const historyMock = vi.mocked(getPartyHistory)
const updateMock = vi.mocked(updateParty)

function setup(over: Partial<PartyPreviewSheetProps> = {}) {
  const onOpenChange = vi.fn()
  const onOpenDetail = vi.fn()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <PartyPreviewSheet partyId={7} open onOpenChange={onOpenChange} {...over} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...view, onOpenChange, onOpenDetail, queryClient }
}

beforeEach(() => {
  vi.clearAllMocks()
  getPartyMock.mockResolvedValue(PARTY)
  relationsMock.mockResolvedValue(RELATIONS)
  historyMock.mockResolvedValue({ items: [], total: 0 })
  updateMock.mockImplementation(async (_id, patch) => ({ ...PARTY, ...patch }) as PartyDetail)
})

describe('PartyPreviewSheet：三态', () => {
  it('加载中：说清在加载，且不先渲染关联面', async () => {
    getPartyMock.mockReturnValue(new Promise(() => {}))
    setup()
    expect(await screen.findByText('正在加载当事人…')).toBeTruthy()
    expect(screen.queryByRole('tab', { name: /^项目/ })).toBeNull()
  })

  it('数据态：姓名 + 编号 + 在办数 + 关联四栏计数', async () => {
    setup()
    expect(await screen.findByRole('dialog', { name: '张三' })).toBeTruthy()
    expect(screen.getByText('#7')).toBeTruthy()
    expect(screen.getByText(/在办 案件 2 · 合同 1/)).toBeTruthy()
    // 与 360 页同一套计数口径：项目 1 / 证件 1 / 财产线索 1
    expect(within(screen.getByRole('tab', { name: /^项目/ })).getByText('1')).toBeTruthy()
    expect(within(screen.getByRole('tab', { name: /^证件/ })).getByText('1')).toBeTruthy()
    expect(within(screen.getByRole('tab', { name: /^财产线索/ })).getByText('1')).toBeTruthy()
    // 档案本身也在（读态把电话当文本展示）
    expect(screen.getByText('13800138000')).toBeTruthy()  // privacy-allow：虚构手机号（与夹具同一个假号）
  })

  it('404 且响应体没有可用文案：落到我们自己的 fallback，不吐技术串', async () => {
    getPartyMock.mockRejectedValue(
      // 只用到 status：options 传空对象即可（类型要求 NormalizedOptions，测试里给 never）
      new HTTPError(
        new Response(null, { status: 404 }),
        new Request('http://127.0.0.1/api/v1/client/clients/7'),
        {} as never,
      ),
    )
    setup()
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('当事人不存在，可能已被删除')
    expect(alert.textContent).not.toContain('Request failed with status code')

    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() => expect(getPartyMock).toHaveBeenCalledTimes(2))
  })

  it('404 且后端给了文案：以后端为准（后端 `{message}` 优先于我们的 fallback）', async () => {
    // ky 会把解析后的响应体挂到 `HTTPError.data` 上（`errMessage` 就是读它）；
    // 手工构造的 HTTPError 没有那一步，所以这里把 data 补上，模拟真实错误形状。
    const notFound = new HTTPError(
      new Response(JSON.stringify({ code: 'NOT_FOUND', message: '客户不存在' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      }),
      new Request('http://127.0.0.1/api/v1/client/clients/7'),
      {} as never,
    )
    ;(notFound as unknown as { data: unknown }).data = { code: 'NOT_FOUND', message: '客户不存在' }
    getPartyMock.mockRejectedValue(notFound)
    setup()
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('客户不存在')
  })

  it('空关联：说清「还没有关联项目」，不是空白', async () => {
    relationsMock.mockResolvedValue({ ...RELATIONS, cases: [], contracts: [], property_clues: [] })
    setup()
    await screen.findByRole('dialog', { name: '张三' })
    expect(await screen.findByText('这个当事人还没有关联项目')).toBeTruthy()
  })

  it('半份数据不算数据态：详情到了、关联面失败 → 仍是错误块', async () => {
    relationsMock.mockRejectedValue(new Error('关联面没查成'))
    setup()
    expect(await screen.findByRole('alert')).toBeTruthy()
    // 不许渲染半张卡：关联 tab 一个都不出现
    expect(screen.queryByRole('tab', { name: /^项目/ })).toBeNull()
  })
})

describe('PartyPreviewSheet：就地改档', () => {
  it('只提交脏字段，成功后回到读态并提示', async () => {
    setup()
    await screen.findByRole('dialog', { name: '张三' })

    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.change(await screen.findByDisplayValue('13800138000'), { target: { value: '13900139000' } }) // privacy-allow
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(updateMock).toHaveBeenCalledTimes(1))
    expect(updateMock).toHaveBeenCalledWith(7, { phone: '13900139000' }) // privacy-allow
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('档案已保存'))
    // 保存成功后收起编辑态：读态没有「保存」按钮
    expect(screen.queryByRole('button', { name: '保存' })).toBeNull()
  })

  it('保存失败：保留编辑态并提示原因', async () => {
    updateMock.mockRejectedValue(new Error('证件号格式不对'))
    setup()
    await screen.findByRole('dialog', { name: '张三' })

    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.change(await screen.findByDisplayValue('13800138000'), { target: { value: '13900139000' } }) // privacy-allow
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('证件号格式不对'))
    // 不许把编辑态关掉（否则律师改的内容凭空消失）
    expect(screen.getByRole('button', { name: '保存' })).toBeTruthy()
  })
})

describe('PartyPreviewSheet：开关与关闭手势', () => {
  it('open=false 时一个请求都不发；打开后只发一次', async () => {
    const { rerender, queryClient } = setup({ open: false })
    // 刚开始挂载（关着）就要停查：否则列表首屏一挂上抽屉就打了两次详情接口
    expect(getPartyMock).not.toHaveBeenCalled()
    expect(relationsMock).not.toHaveBeenCalled()

    rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <PartyPreviewSheet partyId={7} open onOpenChange={vi.fn()} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByRole('dialog', { name: '张三' })
    expect(getPartyMock).toHaveBeenCalledTimes(1)
  })

  it('右键点遮罩 = 收起抽屉（不弹原生菜单，与 DealSheet 同口径）', async () => {
    const { onOpenChange } = setup()
    await screen.findByRole('dialog', { name: '张三' })
    const overlay = document.querySelector('[data-slot="sheet-overlay"]') as HTMLElement
    expect(overlay).toBeTruthy()

    expect(fireEvent.contextMenu(overlay)).toBe(false)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('Esc 关闭抽屉并复位编辑态', async () => {
    const { onOpenChange } = setup()
    await screen.findByRole('dialog', { name: '张三' })
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    expect(screen.getByRole('button', { name: '保存' })).toBeTruthy()

    fireEvent.keyDown(document, { key: 'Escape' })

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))
    expect(screen.queryByRole('button', { name: '保存' })).toBeNull()
  })

  it('换一位当事人（open 不变、id 变）：标题换成新人，上一位的字段不残留', async () => {
    getPartyMock.mockImplementation(async (id) =>
      id === 8 ? { ...PARTY, id: 8, name: '李四', phone: '13700137000' } : PARTY, // privacy-allow
    )
    const { rerender, queryClient } = setup()
    await screen.findByRole('dialog', { name: '张三' })
    expect(screen.getByText('13800138000')).toBeTruthy()  // privacy-allow：虚构手机号（与夹具同一个假号）

    rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <PartyPreviewSheet partyId={8} open onOpenChange={vi.fn()} />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('dialog', { name: '李四' })).toBeTruthy()
    expect(getPartyMock).toHaveBeenLastCalledWith(8, expect.anything())
    // 上一位的手机号必须从 DOM 里消失（缓存串位的直接症状）
    await waitFor(() => expect(screen.queryByText('13800138000')).toBeNull())  // privacy-allow：虚构手机号（与夹具同一个假号）
  })
})

describe('PartyPreviewSheet：开关与去向', () => {
  it('「打开 360 →」：有回调走站内跳转', async () => {
    const onOpenDetail = vi.fn()
    setup({ onOpenDetail })
    await screen.findByRole('dialog', { name: '张三' })
    fireEvent.click(screen.getByRole('button', { name: /打开 360/ }))
    expect(onOpenDetail).toHaveBeenCalledWith(7)
  })

  it('「打开 360 →」：没有回调时退化成新窗口锚点', async () => {
    setup()
    await screen.findByRole('dialog', { name: '张三' })
    const link = screen.getByRole('link', { name: /打开 360/ })
    expect(link.getAttribute('href')).toBe('/clients/7')
    expect(link.getAttribute('target')).toBe('_blank')
  })

  it('关闭时复位编辑态；partyId 为 null 时整棵不渲染', async () => {
    const { rerender, queryClient } = setup()
    await screen.findByRole('dialog', { name: '张三' })
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    expect(screen.getByRole('button', { name: '保存' })).toBeTruthy()

    // 关（父级此时还没把 open 置 false，但抽屉自己的关闭回调必须先把编辑态收掉）
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    expect(screen.queryByRole('button', { name: '保存' })).toBeNull()

    rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <PartyPreviewSheet partyId={null} open={false} onOpenChange={vi.fn()} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })
})
