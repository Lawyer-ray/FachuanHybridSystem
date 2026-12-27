// @vitest-environment jsdom
/**
 * DealDetailPage（争议解决详情页）渲染单测（jsdom + 真实 timers）。
 *
 * mock 边界：../../api 四个接口（合同 / 律师 / 按合同案件 / 按案件提醒）。
 * 覆盖：加载态、主标题=合同名 + 页头 meta、程序链按收案日期排序 + stepper 虚节点「执行」、
 * 案件节（案号 chip / 诉讼地位行 / 日志升序）、右栏期限三源合流（今日红 + 已完成剔除）、
 * 右栏档案（当事人 / 收款 / 合同要素全在 sticky 卡里，左列只有案件）、非诉委托重定向到非诉路由、合同加载失败给错误 + 返回、非法 id 重定向。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// 真实导出全量保留（contractInvoiceKeys 这类纯常量照用），只覆写会发请求的函数
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getContract: vi.fn(),
  listLawyers: vi.fn(),
  listCasesByContract: vi.fn(),
  listRemindersByCase: vi.fn(),
  getCaseFolderBinding: vi.fn(),
  bindCaseFolder: vi.fn(),
  browseCaseFolders: vi.fn(),
  getCaseContractFolderPath: vi.fn(),
  // 右栏「合同文件夹」先查绑定再决定要不要拉目录（未绑定显示「绑定文件夹」入口）
  getContractFolderBinding: vi.fn(),
  listFolderEntries: vi.fn(),
  createFolderEntry: vi.fn(),
  renameFolderEntry: vi.fn(),
  setPreviousCase: vi.fn(),
  uploadFolderFiles: vi.fn(),
  copyFolderEntry: vi.fn(),
  deleteFolderEntry: vi.fn(),
  listContractInvoices: vi.fn().mockResolvedValue([]),
  attachPaymentInvoice: vi.fn(),
  detachPaymentInvoice: vi.fn(),
  deletePaymentInvoice: vi.fn(),
}))

// OnlyOffice 画布不走真 DS：只断言挂载参数（URL 落在哪个业务通道）
vi.mock('@/components/shared/onlyoffice/OfficeView', () => ({
  OfficeView: (p: { fileUrl: string; fileName: string; mode?: string; onDirtyChange?: (d: boolean) => void }) => (
    <div data-testid="office-view" data-url={p.fileUrl} data-mode={p.mode}>
      {p.fileName}
      {/* 画布「改了没存」的事件在真实实现里由 DS 推送，这里用按钮回放 */}
      <button type="button" onClick={() => p.onDirtyChange?.(true)}>mock-dirty</button>
    </div>
  ),
}))

import {
  attachPaymentInvoice,
  bindCaseFolder,
  browseCaseFolders,
  deletePaymentInvoice,
  getCaseContractFolderPath,
  getCaseFolderBinding,
  getContractFolderBinding,
  getContract,
  listCasesByContract,
  listContractInvoices,
  listFolderEntries,
  listLawyers,
  listRemindersByCase,
  renameFolderEntry,
  setPreviousCase,
} from '../../api'
import type { CaseListItem, ContractListItem, LawyerListItem, ReminderOut } from '../../types'

import { DealDetailPage } from './DealDetailPage'

function installMatchMediaStub() {
  const state = new Map<string, boolean>()
  window.matchMedia = ((q: string) => ({
    get matches() {
      return state.get(q) ?? false
    },
    media: q,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    onchange: null,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia
  return {
    set(q: string, matches: boolean) {
      state.set(q, matches)
    },
    reset() {
      state.clear()
    },
  }
}

const getContractMock = vi.mocked(getContract)
const lawyersMock = vi.mocked(listLawyers)
const casesMock = vi.mocked(listCasesByContract)
const remindersMock = vi.mocked(listRemindersByCase)
const bindingMock = vi.mocked(getCaseFolderBinding)
const contractBindingMock = vi.mocked(getContractFolderBinding)
const entriesMock = vi.mocked(listFolderEntries)
const setPreviousMock = vi.mocked(setPreviousCase)
const bindCaseMock = vi.mocked(bindCaseFolder)

const today = new Date()
const pad = (n: number) => ('0' + n).slice(-2)
const iso = (d: Date) => d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
const TODAY = iso(today)
const IN_10_DAYS = iso(new Date(today.getFullYear(), today.getMonth(), today.getDate() + 10))
const YESTERDAY = iso(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1))

function clientBrief(id: number, name: string, ours: boolean) {
  return {
    id,
    name,
    is_our_client: ours,
    phone: ours ? '0757-8288' : null,
    address: null,
    id_number: null,
    legal_representative: ours ? '刘某' : null,
  }
}

function makeContract(over: Partial<ContractListItem> = {}): ContractListItem {
  return {
    id: 7,
    name: '某银行与某公司金融借款合同纠纷诉讼委托合同',
    case_type: 'civil',
    case_type_label: '民商事',
    status: 'active',
    status_label: '在办',
    specified_date: '2025-03-01',
    start_date: '2025-03-12',
    end_date: null,
    is_filed: true,
    filing_number: '2025_MS_HT_0031',
    fee_mode: '半风险',
    fixed_amount: '50000',
    risk_rate: '8',
    custom_terms: '风险部分按回款 8% 结算',
    representation_stages: ['一审', '二审', '执行'],
    law_firm_oa_url: null,
    law_firm_oa_case_number: '2099GZT0001', // privacy-allow 虚构案号
    has_matched_templates: false,
    can_archive: false,
    case_count: 2,
    total_received: 50000,
    total_invoiced: 0,
    unpaid_amount: null,
    contract_parties: [
      { id: 1, contract_id: 7, client_id: 1, role: 'principal', role_label: '委托人', client_detail: clientBrief(1, '某银行', true) },
      { id: 2, contract_id: 7, client_id: 2, role: 'opponent', role_label: '对方当事人', client_detail: clientBrief(2, '某公司', false) },
    ],
    assignments: [{ id: 1, lawyer_id: 1, lawyer_name: '黄某', is_primary: true, order: 0 }],
    primary_lawyer: { id: 1, username: 'hs', real_name: '黄某', phone: '138', law_firm_name: '某律所' },
    reminders: [
      {
        id: 1,
        contract_id: 7,
        reminder_type: 'other',
        reminder_type_label: '其他',
        content: '合同直挂期限',
        due_at: IN_10_DAYS + 'T09:00:00+08:00',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ],
    payments: [
      { id: 1, contract: 7, amount: '50000', received_at: '2025-03-15', note: '前期律师费', invoice_status: 'INVOICED_FULL', invoice_status_label: '已开票' } as ContractListItem['payments'][number],
    ],
    client_payment_records: [],
    supplementary_agreements: [],
    ...over,
  }
}

function makeCase(over: Partial<CaseListItem> = {}): CaseListItem {
  return {
    id: 1,
    name: '某银行诉某公司金融借款合同纠纷',
    status: '在办',
    is_filed: true,
    filing_number: null,
    case_type: 'civil',
    start_date: '2025-03-17',
    effective_date: null,
    specified_date: null,
    target_amount: '3200000',
    preservation_amount: '1600000',
    cause_of_action: '金融借款合同纠纷',
    current_stage: '一审',
    contract_id: 7,
    previous_case_id: null,
    group_key: '',
    group_name: '',
    parties: [
      { id: 1, case: 1, client: 1, legal_status: '原告', client_detail: clientBrief(1, '某银行', true) },
      { id: 2, case: 1, client: 2, legal_status: '被告', client_detail: clientBrief(2, '某公司', false) },
    ],
    assignments: [],
    logs: [],
    case_numbers: [{ id: 1, number: '（2025）粤0605民初1234号', remarks: '', created_at: '2025-04-02T00:00:00Z' }], // privacy-allow 虚构案号
    supervising_authorities: [
      { id: 1, name: '佛山市南海区人民法院', authority_type: 'trial', authority_type_display: '法院', created_at: '2025-03-17T00:00:00Z' },
    ],
    chats: [],
    contacts: [],
    ...over,
  }
}

const lawyers: LawyerListItem[] = [
  { id: 1, real_name: '黄某', phone: '138', license_no: '144****', law_firm_name: '某律所' },
]

function setupUi(path = '/projects/7') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/projects" element={<div>projects-list</div>} />
          <Route path="/projects/:id" element={<DealDetailPage />} />
          {/* 非诉路由用 stub：只验证诉讼页对非诉委托的重定向，不引入 NonLitDetailPage 真身 */}
          <Route path="/projects/:id/nonlit" element={<div>nonlit-stub</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  Element.prototype.scrollIntoView = vi.fn()
  setPreviousMock.mockResolvedValue(undefined)
  getContractMock.mockResolvedValue(makeContract())
  lawyersMock.mockResolvedValue(lawyers)
  bindingMock.mockResolvedValue(null)
  // 右栏合同文件夹：默认「已绑定」，否则树不渲染（那是「绑定文件夹」入口的形态）
  contractBindingMock.mockResolvedValue({
    id: 1,
    contract_id: 7,
    folder_path: '/tmp/合同',
    folder_path_display: '/tmp/合同',
    storage_type: 'local',
    is_accessible: true,
  } as never)
  casesMock.mockResolvedValue([
    // 故意乱序给：二审（2026）在前、一审（2025）在后，页面应按收案日期排。
    // 二审写了 previous_case_id：**顶部进度条只在「多案但同一条程序线」时才画**
    // （见 chainShape），没这条关系就是两条线，走的是 CaseOverview 总览。
    makeCase({
      id: 2,
      name: '某公司与某银行金融借款合同纠纷二审',
      current_stage: '二审',
      previous_case_id: 1,
      start_date: '2026-03-05',
      target_amount: null,
      preservation_amount: null,
      case_numbers: [{ id: 2, number: '（2026）粤06民终887号', remarks: '', created_at: '2026-03-05T00:00:00Z' }], // privacy-allow 虚构案号
      supervising_authorities: [
        { id: 2, name: '佛山市中级人民法院', authority_type: 'trial', authority_type_display: '法院', created_at: '2026-03-05T00:00:00Z' },
      ],
      parties: [
        { id: 3, case: 2, client: 1, legal_status: '被上诉人', client_detail: clientBrief(1, '某银行', true) },
        { id: 4, case: 2, client: 2, legal_status: '上诉人', client_detail: clientBrief(2, '某公司', false) },
      ],
      logs: [
        {
          id: 11, case: 2, content: '二审立案', actor: 1, created_at: '2026-03-05T10:00:00+08:00', updated_at: '2026-03-05T10:00:00+08:00',
          actor_detail: { id: 1, username: 'zhou', real_name: '周明' }, attachments: [], reminders: [],
        },
        {
          id: 10, case: 2, content: '收到上诉状', actor: 1, created_at: '2026-02-02T09:00:00+08:00', updated_at: '2026-02-02T09:00:00+08:00',
          actor_detail: { id: 1, username: 'hs', real_name: '黄某' },
          attachments: [{ id: 1, log: 10, file_path: 'a.pdf', media_url: null, uploaded_at: '2026-02-02T09:00:00+08:00', original_filename: 'a.pdf' }],
          reminders: [
            {
              id: 30, case_log_id: 10, reminder_type: 'submission_deadline', reminder_type_label: '材料',
              content: '补充代理意见递交', due_at: TODAY + 'T18:00:00+08:00',
              created_at: '2026-02-02T09:00:00+08:00', updated_at: '2026-02-02T09:00:00+08:00',
            },
          ],
        },
      ],
      contacts: [
        {
          id: 1, name: '梁某', role: 'clerk', role_display: '书记员', phone: '0757-8332', address: null, stage: '', stage_display: null,
          note: '', authority_name: '佛山市中级人民法院', authority_id: 2, case_id: 2, created_at: '2026-03-05T00:00:00Z', updated_at: '2026-03-05T00:00:00Z',
        },
      ],
    }),
    makeCase({ id: 1, status: '已结案' }),
  ])
  remindersMock.mockImplementation(async (caseId: number): Promise<ReminderOut[]> =>
    caseId === 2
      ? [
          {
            id: 40, case: 2, reminder_type: 'hearing', reminder_type_label: '开庭', content: '二审开庭',
            due_at: IN_10_DAYS + 'T09:30:00+08:00', is_completed: false,
            created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
          },
          {
            id: 41, case: 2, reminder_type: 'other', reminder_type_label: '其他', content: '已完成的不该出现',
            due_at: IN_10_DAYS + 'T09:30:00+08:00', is_completed: true,
            created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
          },
          {
            id: 42, case: 2, reminder_type: 'other', reminder_type_label: '其他', content: '昨天的已过期',
            due_at: YESTERDAY + 'T09:30:00+08:00', is_completed: false,
            created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
          },
        ]
      : [],
  )
})

// jsdom 未实现 window.matchMedia：页面布局已不依赖断点，替身仅保证调用不抛错
const media = installMatchMediaStub()

// jsdom 也没有 ResizeObserver：预览栏（useResizablePanel）挂载即建观察，桩掉即可
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
)

afterEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  media.reset()
})

describe('DealDetailPage 助手上下文绑定', () => {
  it('进页即把全局助手绑到本委托（导航栏助手才知道自己是本项目的助手）', async () => {
    const store = await import('@/features/copilot/store')
    store.useCopilot.setState({ context: null })
    setupUi()
    await waitFor(() => expect(store.useCopilot.getState().context).not.toBeNull())
    const ctx = store.useCopilot.getState().context!
    expect(ctx.origin).toBe('contract')
    expect(ctx.refId).toBe(7)
    expect(ctx.title).toBe('某银行与某公司金融借款合同纠纷诉讼委托合同')
  })

  it('离开本页后解除绑定，助手不再以为停在该委托', async () => {
    const store = await import('@/features/copilot/store')
    store.useCopilot.setState({ context: null })
    const { unmount } = setupUi()
    await waitFor(() => expect(store.useCopilot.getState().context).not.toBeNull())
    unmount()
    await waitFor(() => expect(store.useCopilot.getState().context).toBeNull())
  })
})

describe('DealDetailPage 加载与页头', () => {
  it('加载中给 spinner 文案；到达后主标题即合同名，meta 只含类型/状态/建档（当事人与主办在右栏卡）', async () => {
    setupUi()
    expect(screen.getByText('正在加载委托…')).toBeTruthy()
    const h1 = await screen.findByRole('heading', { level: 1 })
    expect(h1.textContent).toBe('某银行与某公司金融借款合同纠纷诉讼委托合同')
    expect(screen.getByText('民商事')).toBeTruthy()
    // 页头不再重复我方 → 对方摘要（右栏「当事人」卡已有）
    expect(screen.queryByText('某银行 → 某公司')).toBeNull()
    // 建档编号同时出现在页头 meta 与档案「合同要素」里，两处都是真实字段
    expect(screen.getAllByText('2025_MS_HT_0031').length).toBeGreaterThanOrEqual(1)
    expect(getContractMock).toHaveBeenCalledWith(7)
    expect(casesMock).toHaveBeenCalledWith(7)
  })

  it('非法 id 直接重定向回办案主页，不发请求', async () => {
    setupUi('/projects/abc')
    expect(await screen.findByText('projects-list')).toBeTruthy()
    expect(getContractMock).not.toHaveBeenCalled()
  })

  it('合同加载失败：错误文案（errMessage 透传可读 message）+ 重试 + 返回列表', async () => {
    getContractMock.mockRejectedValueOnce(new Error('boom'))
    setupUi()
    expect(await screen.findByText(/boom/)).toBeTruthy()
    expect(screen.getByText('返回列表')).toBeTruthy()
    expect(screen.getByText('重试')).toBeTruthy()
  })

  it('非诉委托不再由本页重定向（分流已上移到 ProjectDetailPage）', async () => {
    // 旧实现里 DealDetailPage 会把非诉委托悄悄转到 /nonlit，用户在地址栏看到
    // URL 自己变了。现在分流统一由 `/projects/:id` 的 ProjectDetailPage 按
    // deal.lit 决定渲染哪一栏；本页只剩「无效 id 回列表」一种跳转。
    // 所以此处断言：非诉委托不会再被转到 /nonlit（stub 不出现）。
    getContractMock.mockResolvedValueOnce(makeContract({ case_type: 'advisor', case_type_label: '常年法律顾问' }))
    setupUi()
    // 给路由一次跳转的机会后确认没有发生
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.queryByText('nonlit-stub')).toBeNull()
  })
})

describe('DealDetailPage 程序链与案件节', () => {
  it('合同勾选 一审/二审/执行、案件 一审已结+二审在办：stepper 一审 → 二审 → 执行(未启动)，下一步行=新建执行案件；摘要只数已有案件', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const jump1 = await screen.findByTitle('跳到 一审')
    const jump2 = screen.getByTitle('跳到 二审')
    expect(jump1.compareDocumentPosition(jump2) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByTitle('未启动')).toBeTruthy()
    expect(screen.getByText('2 个案件 · 一审 → 二审')).toBeTruthy()
    expect(screen.getByText('＋ 新建执行案件')).toBeTruthy()
  })

  it('上一阶段有多个案件时，建案弹窗不猜血缘：明说「先不写前序」（261 型）', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    setupUi()
    await screen.findByText('2 个案件')
    fireEvent.click(screen.getByText('＋ 新建二审案件'))

    await screen.findByRole('dialog')
    // 两个一审各是一条线，这条新二审接谁都得猜 —— 弹窗里必须把这事说明白
    expect(screen.getByText(/有 2\s*个案件/)).toBeTruthy()
    expect(screen.getByText(/先不写前序/)).toBeTruthy()
  })

  it('「＋ 新建执行案件」打开建案弹窗，阶段固定为「执行」、默认名带上一程的案由', async () => {
    setupUi()
    fireEvent.click(await screen.findByText('＋ 新建执行案件'))

    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新建执行案件')).toBeTruthy()
    // 名称默认值 = 甲方诉乙方 + 上一程的案由（可改）
    const nameInput = screen.getByLabelText('案件名称') as HTMLInputElement
    expect(nameInput.value).toContain('诉')
  })

  it('322 号形态：合同按枚举序勾「一审、二审、劳动仲裁」，页面按程序序排 劳动仲裁 → 一审 → 二审；下一步=二审；没有执行', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ representation_stages: ['一审', '二审', '劳动仲裁'] }))
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, status: '已结案', current_stage: '劳动仲裁', start_date: '2026-07-07' }),
      makeCase({ id: 2, current_stage: '一审', start_date: '2026-10-12', previous_case_id: 1 }),
    ])
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const arb = await screen.findByTitle('跳到 劳动仲裁')
    const first = screen.getByTitle('跳到 一审')
    expect(arb.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByTitle('未启动').textContent).toContain('二审')
    expect(screen.getByText('＋ 新建二审案件')).toBeTruthy()
    expect(screen.queryByText(/执行/)).toBeNull()
    expect(screen.getByText('2 个案件 · 劳动仲裁 → 一审')).toBeTruthy()
  })

  it('合同一个阶段都没勾：只按案件出节点，没有下一步行', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ representation_stages: [] }))
    setupUi()
    await screen.findByTitle('跳到 二审')
    expect(screen.queryByTitle('未启动')).toBeNull()
    expect(screen.queryByText(/新建.*案件/)).toBeNull()
  })

  it('同阶段两案但没串过（261 型）：不再标 ×2，改成一案一行的总览，两节标题各带案名消歧', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    setupUi()
    await screen.findByText('2 个案件')
    // ×2 会说假话（读起来像「都走到这一步了，还差一个」），总览里换成两行
    expect(screen.queryByText('×2')).toBeNull()
    expect(screen.queryByTitle('跳到 一审')).toBeNull()
    expect(screen.getByTitle('跳到 对甲的一审')).toBeTruthy()
    expect(screen.getByTitle('跳到 对乙的一审')).toBeTruthy()
  })

  it('单案：顶部不画进度条（阶段/状态/机构在案件卡上已经有了），下一步行照旧', async () => {
    casesMock.mockResolvedValueOnce([makeCase({ id: 1 })])
    setupUi()
    // 等案件卡真的到位再断言，否则「还没渲染」会被误读成「确实不画」
    await screen.findByText('（2025）粤0605民初1234号') // privacy-allow 虚构案号
    expect(screen.queryByTitle(/^跳到 /)).toBeNull()
    expect(screen.queryByText('1 个案件')).toBeNull()
    // 单案也不是没话说：「下一步是什么」由最下方的行回答，而且带按钮
    expect(screen.getByText('＋ 新建二审案件')).toBeTruthy()
  })

  it('单案：页头把合同勾选的全部代理阶段摆出来（进度条藏了，信息不能跟着消失）', async () => {
    casesMock.mockResolvedValueOnce([makeCase({ id: 1 })])
    setupUi()
    await screen.findByText('（2025）粤0605民初1234号') // privacy-allow 虚构案号

    // 合同勾了一审/二审/执行 → 页头三个 chip，已启动/未启动靠 title 区分（也靠圆点形状）
    const stageLabel = screen.getByText('代理阶段')
    expect(stageLabel).toBeTruthy()
    // 与「民商事 · 在办」在**同一行**：行容器不能是标题列（那就会掉到第二行去），
    // 且同一容器里必须同时有案型
    const metaRow = stageLabel.parentElement!.parentElement!
    expect(metaRow.querySelector('h1')).toBeNull()
    expect(metaRow.contains(screen.getByText('民商事'))).toBe(true)
    const inProgress = screen.getAllByTitle('在办')
    const todos = screen.getAllByTitle('未启动')
    expect(inProgress.length).toBeGreaterThanOrEqual(1)
    expect(todos.map((el) => el.textContent)).toEqual(['二审', '执行'])
  })

  it('多案程序图（multi）：页头不再重复代理阶段 chip（泳道列头与卡头已经说过）', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    setupUi()
    await screen.findByText('2 个案件')
    // 单案时页头必须摆出的那一排，在 multi 里收起：否则「代理阶段」同一屏三处
    expect(screen.queryByText('代理阶段')).toBeNull()
    expect(screen.queryByTitle('未启动')).toBeNull()
  })

  it('系列案形态（4 案互不相干）：树里一案一行（单案的线不套两层），点行滚到该案', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '刘某某诉某电器公司民间借贷纠纷', cause_of_action: '民间借贷纠纷', start_date: '2025-08-31' }),
      makeCase({ id: 2, name: '黄某诉某电器公司劳动争议', cause_of_action: '劳动争议', start_date: '2025-08-31' }),
      makeCase({ id: 3, name: '某印刷公司诉某电器公司买卖合同纠纷', cause_of_action: '买卖合同纠纷', start_date: '2025-08-31' }),
      makeCase({ id: 4, name: '某运业公司诉某电器公司买卖合同纠纷', cause_of_action: '买卖合同纠纷', start_date: '2025-10-28' }),
    ])
    setupUi()
    const head = await screen.findByText('4 个案件')
    const card = head.closest('section')!
    expect(within(card).getByText('4 在办 · 0 已结')).toBeTruthy()

    // 四个案子互不相干 → 四条单案线 → **四行**（没有「线 → 案件」两层，也没有折叠三角）
    const tree = within(card).getByRole('group', { name: '项目总览' })
    expect(within(tree).getAllByTitle(/^跳到 /)).toHaveLength(4)
    expect(within(tree).getByTitle('跳到 某运业公司诉某电器公司买卖合同纠纷')).toBeTruthy()
    expect(within(tree).queryAllByRole('button', { expanded: false })).toHaveLength(0)

    within(tree).getByTitle('跳到 黄某诉某电器公司劳动争议').click()
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
  })

  it('multi 形态主列按程序线分组：同一条线上的案件带标题，单案的线不加标题', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 305, name: '某钢业公司上诉某百货公司', current_stage: '二审', start_date: '2026-05-01' }),
      makeCase({
        id: 361,
        name: '某中医馆执行某钢业公司',
        current_stage: '执行',
        previous_case_id: 305,
        start_date: '2026-09-01',
      }),
      makeCase({ id: 375, name: '梁某上诉某百货公司', current_stage: '二审', start_date: '2026-06-01' }),
    ])
    setupUi()
    await screen.findByText('3 个案件')

    // 305 + 361 是同一条线 → 一个组标题；375 自成一线 → 没有标题
    expect(screen.getByText('二审 → 执行 · 2 个案件')).toBeTruthy()
    expect(screen.queryByText('二审 · 1 个案件')).toBeNull()
    // 两张卡都在（分组不能吞案）
    expect(document.getElementById('case-305')).toBeTruthy()
    expect(document.getElementById('case-361')).toBeTruthy()
    expect(document.getElementById('case-375')).toBeTruthy()
  })

  it('多线且每条线都是链条：树里每条线一个可折叠分支，线名只出现一次', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, start_date: '2026-01-02', group_name: '甲案' }),
      makeCase({ id: 2, current_stage: '二审', previous_case_id: 1, start_date: '2026-05-02', group_name: '甲案' }),
      makeCase({ id: 3, start_date: '2026-02-02', group_name: '乙案' }),
      makeCase({ id: 4, current_stage: '二审', previous_case_id: 3, start_date: '2026-06-02', group_name: '乙案' }),
    ])
    setupUi()
    const tree = await screen.findByRole('group', { name: '项目总览' })
    // 两条线 → 两个可折叠分支，分支上写明程序链与案件数（各一次）
    expect(within(tree).getAllByText('一审 → 二审 · 2 个案件')).toHaveLength(2)
    // 线名（案组名）只挂在分支那一行，不写进每个案件
    expect(within(tree).getAllByText('甲案')).toHaveLength(1)
    expect(within(tree).getByText('乙案')).toBeTruthy()
    // 分支下是这条线的两个案件
    expect(within(tree).getAllByTitle(/^跳到 /)).toHaveLength(4)

    // 折叠分支 → 该线的案件行收起，展开又回来
    const branch = within(tree).getByRole('button', { expanded: true, name: /甲案/ })
    fireEvent.click(branch)
    expect(within(tree).getAllByTitle(/^跳到 /)).toHaveLength(2)
    fireEvent.click(within(tree).getByRole('button', { expanded: false, name: /甲案/ }))
    expect(within(tree).getAllByTitle(/^跳到 /)).toHaveLength(4)
  })

  it('平行两案（multi）补上前序后，页面当场变成「一条线」的进度条', async () => {
    const linked = [
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09', previous_case_id: 1 }),
    ]
    // 第一次：两条互不相干的线 → 总览；保存血缘后重取：二审接上了一审 → 一条线 → 进度条
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    // 之后的重取一律给「已接上」的数据（避免遗留 Once 值漏到后面的用例）
    casesMock.mockResolvedValue(linked)
    setupUi()

    // multi：总览里两行，没有横向进度条
    await screen.findByText('2 个案件')
    expect(screen.queryByTitle('跳到 一审')).toBeNull()

    // 在第二张案件卡上补血缘（每张卡各一条「关联前序案件」）
    fireEvent.click(screen.getAllByText('关联前序案件')[1]!)
    const dialog = await screen.findByRole('dialog')
    // 案名在「总览行 + 案件卡消歧行 + 弹窗候选」三处都有，必须限定在弹窗里点
    fireEvent.click(within(dialog).getByText('对甲的一审'))
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(setPreviousMock).toHaveBeenCalledWith(2, 1))
    // 重取后形态变成 chain：横向进度条回来了
    expect(await screen.findByTitle('跳到 一审')).toBeTruthy()
    expect(screen.queryByText('2 个案件')).toBeNull()
  })

  it('勾了一审/二审/执行、一审结案直接进执行：被跳过的那一步不再挂在进度条上', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, status: '已结案', current_stage: '一审' }),
      makeCase({ id: 2, current_stage: '执行', previous_case_id: 1, start_date: '2026-05-01' }),
    ])
    setupUi()
    await screen.findByTitle('跳到 一审')
    expect(screen.getByTitle('跳到 执行')).toBeTruthy()
    // 二审勾了但不会发生：留着那个空心点，每开一次页面就骗一次「还差一步」
    expect(screen.queryByTitle('跳到 二审')).toBeNull()
    expect(screen.queryByTitle('未启动')).toBeNull()
    expect(screen.queryByText('＋ 新建二审案件')).toBeNull()
  })

  it('案件节：案号 chip、meta 机构/收案/案由/标的/保全、诉讼地位随案变化、日志升序叙事', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const sec2 = await waitFor(() => {
      const el = document.getElementById('case-2')
      if (!el) throw new Error('case-2 not yet')
      return el
    })
    expect(within(sec2).getByText('（2026）粤06民终887号')).toBeTruthy() // privacy-allow 虚构案号
    expect(within(sec2).getByText('佛山市中级人民法院')).toBeTruthy()
    expect(within(sec2).getByText('被上诉人')).toBeTruthy()
    expect(within(sec2).getByText('上诉人')).toBeTruthy()
    const logs = within(sec2).getAllByText(/收到上诉状|二审立案/).map((n) => n.textContent)
    expect(logs).toEqual(['收到上诉状', '二审立案'])
    // 附件 chip 透出文件名；这条日志的 media_url 为空（原件没上传）——此时它**不是**
    // 按钮，点开只会得到空白页，所以只标「原件未上传」
    expect(within(sec2).getByTitle('a.pdf（原件未上传）')).toBeTruthy()

    const sec1 = document.getElementById('case-1')!
    expect(within(sec1).getByText('已结')).toBeTruthy()
    expect(within(sec1).getByText('¥3,200,000')).toBeTruthy()
    expect(within(sec1).getByText('¥1,600,000')).toBeTruthy()
    expect(within(sec1).getByText('还没有项目日志')).toBeTruthy()
  })

  it('案件绑定文件夹时默认切文件夹视图（子文件夹+文件清单），点「日志」切回时间轴', async () => {
    bindingMock.mockResolvedValue({
      id: 1, case_id: 2, folder_path: '/Users/x/新工作/案件', folder_path_display: '/Users/x/新工作/案件',
      storage_type: 'local', is_accessible: true,
    })
    entriesMock.mockResolvedValue({
      browsable: true, message: null, path_display: '/Users/x/新工作/案件', subpath: '', parent_subpath: '',
      folders: [{ name: '2-邮件往来', subpath: '2-邮件往来' }],
      files: [{ name: '起诉状.pdf', subpath: '起诉状.pdf', size: 2048, modified_at: '2026-09-29T10:00:00' }],
    })
    setupUi()
    await screen.findAllByText('2-邮件往来') // 两个案件卡各一份 + 右栏合同文件夹树一份
    await waitFor(() => expect(screen.getAllByText('起诉状.pdf').length).toBe(3))
    expect(screen.getByText('合同文件夹')).toBeTruthy() // 右栏节标题
    expect(screen.queryByText('收到上诉状')).toBeNull() // 默认不在日志视图

    const sec2 = document.getElementById('case-2')!
    fireEvent.click(within(sec2).getByRole('tab', { name: '日志' }))
    await screen.findByText('收到上诉状')
  })

  it('案件没绑定文件夹：段头「文件夹」进去就是绑定入口，提交后走案件端点绑定', async () => {
    // 段头的 日志/文件夹 切换以前只在已绑定时渲染 —— 没绑过的案子根本没有地方可以绑
    // 选择器默认落在**项目文件夹**那一层（后端给案件所属合同的路径）
    vi.mocked(getCaseContractFolderPath).mockResolvedValue({ folder_path: '/Users/x/新工作/项目文件夹' })
    vi.mocked(browseCaseFolders).mockResolvedValue({
      browsable: true, message: null, path: '/Users/x/新工作/项目文件夹', parent_path: '/Users/x/新工作',
      entries: [{ name: '2026.04.22-[民商事]某某案', path: '/Users/x/新工作/项目文件夹/2026.04.22-[民商事]某某案' }],
    } as never)
    bindCaseMock.mockResolvedValue({
      id: 1, case_id: 1, folder_path: '/Users/x/新工作/2026.04.22-[民商事]某某案',
      folder_path_display: '/Users/x/新工作/2026.04.22-[民商事]某某案', storage_type: 'local', is_accessible: true,
    } as never)
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const sec1 = await waitFor(() => {
      const el = document.getElementById('case-1')
      if (!el) throw new Error('case-1 not yet')
      return el
    })

    fireEvent.click(within(sec1).getByRole('tab', { name: '文件夹' }))
    // 未绑定 → 一句说明 + 唯一的绑定入口
    expect(within(sec1).getByText(/这个案件还没绑定文件夹/)).toBeTruthy()
    fireEvent.click(within(sec1).getByRole('button', { name: /绑定文件夹/ }))

    // 树直接开在项目文件夹上，不用从 ~/Downloads 一路钻
    await waitFor(() => expect(browseCaseFolders).toHaveBeenCalledWith('/Users/x/新工作/项目文件夹'))
    const input = await screen.findByLabelText('文件夹路径')
    fireEvent.change(input, { target: { value: '/Users/x/新工作/2026.04.22-[民商事]某某案' } })
    fireEvent.click(screen.getByRole('button', { name: '绑定' }))

    await waitFor(() =>
      expect(bindCaseMock).toHaveBeenCalledWith(1, '/Users/x/新工作/2026.04.22-[民商事]某某案'),
    )
  })

  it('点案件文件夹里的文件 → 文档栏 OnlyOffice 预览（不再 window.open 下载）；AI 审查不出现（流水线只吃合同文件）', async () => {
    mockCaseFolder()
    setupUi()
    await openCaseDoc()

    // 取文件走案件通道（后端 OnlyOffice 域注册表按 /cases/ 前缀分发）
    const view = screen.getByTestId('office-view')
    expect(view.getAttribute('data-mode')).toBe('edit')
    expect(view.getAttribute('data-url')).toBe(
      '/api/v1/cases/1/folder-file?subpath=%E8%B5%B7%E8%AF%89%E7%8A%B6.docx',
    )
    // 案件文件不给 AI 审查入口（审查流水线从合同文件夹取文件）。精确匹配
    // 预览卡头部按钮：右栏合同树的 hover 按钮名是「AI 审查此文件」，不在本断言范围
    expect(screen.queryByRole('button', { name: /^AI 审查$/ })).toBeNull()
  })

  it('文档是新开的一栏，不再长在档案卡里（档案卡不会被撑宽）', async () => {
    mockCaseFolder()
    setupUi()
    await openCaseDoc()
    const view = screen.getByTestId('office-view')
    // 档案卡（右栏合同文件夹那张 section）的子树里没有画布——以前它就在卡里面，为了放下
    // A4 只能把整张卡拉到 720–780px，期限/当事人被摊成一排空行
    const railCard = screen.getByText('合同文件夹').closest('section')!
    expect(railCard.contains(view)).toBe(false)
    // jsdom 净宽 1024 → 走③：文档占满整宽、排到内容之上
    expect(view.closest('.order-first')).not.toBeNull()
  })

  it('沉浸编辑：文档占满整宽且画布不重开；关掉文档后沉浸态复位', async () => {
    mockCaseFolder()
    setupUi()
    await openCaseDoc()
    const view = screen.getByTestId('office-view')

    fireEvent.click(screen.getByRole('button', { name: '沉浸编辑' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '退出沉浸' })).toBeTruthy())
    // 画布仍是同一个 DOM 节点：换父节点会让 DS 实例销毁重建，未保存的编辑直接丢
    expect(screen.getByTestId('office-view')).toBe(view)
    expect(view.closest('.order-first')).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '退出沉浸' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '沉浸编辑' })).toBeTruthy())

    // 关掉文档 → 沉浸态跟着清掉（下一份打开时不该直接全屏）
    fireEvent.click(screen.getByRole('button', { name: '沉浸编辑' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '退出沉浸' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    await waitFor(() => expect(screen.queryByTestId('office-view')).toBeNull())

    await openCaseDoc()
    expect(screen.getByRole('button', { name: '沉浸编辑' })).toBeTruthy()
  })

  /** case-1 绑定一个只有起诉状.docx 的文件夹（案件卡文件夹视图 → 文档栏的入口） */
  function mockCaseFolder() {
    bindingMock.mockResolvedValue({
      id: 1, case_id: 1, folder_path: '/Users/x/新工作/案件', folder_path_display: '/Users/x/新工作/案件',
      storage_type: 'local', is_accessible: true,
    })
    entriesMock.mockResolvedValue({
      browsable: true, message: null, path_display: '/Users/x/新工作/案件', subpath: '', parent_subpath: '',
      folders: [],
      files: [{ name: '起诉状.docx', subpath: '起诉状.docx', size: 2048, modified_at: '2026-09-29T10:00:00' }],
    })
  }

  /**
   * 点 case-1 文件夹里的起诉状.docx。
   *
   * binding + 目录条目都是异步的，会出现多轮重渲：先等文件行真的渲染出来再点。
   */
  async function openCaseDoc() {
    await waitFor(() => {
      const el = document.getElementById('case-1')
      if (!el || !within(el).queryByText('起诉状.docx')) throw new Error('case-1 folder view not ready')
    })
    fireEvent.click(within(document.getElementById('case-1')!).getByText('起诉状.docx'))
    await screen.findByTestId('office-view')
  }

  it('画布有未保存改动时，关文档先问一句；选「放弃修改」才真的关', async () => {
    mockCaseFolder()
    setupUi()
    await openCaseDoc()

    fireEvent.click(screen.getByText('mock-dirty'))
    fireEvent.click(screen.getByRole('button', { name: '收起' }))

    // 先拦下来：画布还在，弹窗说清楚代价
    expect(await screen.findByText('文档里还有未保存的修改')).toBeTruthy()
    expect(screen.getByTestId('office-view')).toBeTruthy()

    // 继续编辑 → 留在文档里
    fireEvent.click(screen.getByRole('button', { name: '继续编辑' }))
    await waitFor(() => expect(screen.queryByText('文档里还有未保存的修改')).toBeNull())
    expect(screen.getByTestId('office-view')).toBeTruthy()

    // 再关一次，这次放弃修改 → 文档关掉
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    fireEvent.click(await screen.findByRole('button', { name: '放弃修改' }))
    await waitFor(() => expect(screen.queryByTestId('office-view')).toBeNull())
  })

  it('正在预览的文件被改名 → 预览关闭（否则 ⌘S 会打到一个不存在的路径）', async () => {
    mockCaseFolder()
    vi.mocked(renameFolderEntry).mockResolvedValue({ subpath: '起诉状V2.docx', name: '起诉状V2.docx' })
    setupUi()
    await openCaseDoc()

    const sec1 = document.getElementById('case-1')!
    fireEvent.click(within(sec1).getByRole('button', { name: '重命名' }))
    const input = await waitFor(() => sec1.querySelector('input[placeholder="新名称"]') as HTMLInputElement)
    fireEvent.change(input, { target: { value: '起诉状V2.docx' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    // 画布指着的那条路径已经不存在：关掉它，别让律师在假文件上继续改
    await waitFor(() => expect(screen.queryByTestId('office-view')).toBeNull())
  })

  it('页头有「编辑」入口，指向 /projects/:id/edit（真锚点：可中键开新标签）', async () => {
    setupUi()
    const link = await screen.findByRole('link', { name: '编辑' })
    expect(link.getAttribute('href')).toBe('/projects/7/edit')
  })

  it('stepper 点击滚到对应案件节', async () => {
    setupUi()
    const jump = await screen.findByTitle('跳到 二审')
    jump.click()
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
    expect(vi.mocked(Element.prototype.scrollIntoView).mock.calls[0]?.[0]).toMatchObject({ behavior: 'smooth' })
  })

  it('prefers-reduced-motion: reduce 时跳转用即时滚动（auto）而不是 smooth', async () => {
    media.set('(prefers-reduced-motion: reduce)', true)
    setupUi()
    const jump = await screen.findByTitle('跳到 二审')
    jump.click()
    expect(vi.mocked(Element.prototype.scrollIntoView).mock.calls[0]?.[0]).toMatchObject({ behavior: 'auto' })
  })
})

describe('DealDetailPage 右栏与档案', () => {
  it('期限三源合流按到期升序：今日日志级标红在前、合同直挂、案件直挂开庭；已完成与过期剔除', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const list = screen.getByText('期限').parentElement!.parentElement!
    const items = within(list).getAllByText(/补充代理意见递交|合同直挂期限|二审开庭/).map((n) => n.textContent ?? '')
    // 今日的日志级提醒排第一，且带类型标签「材料」在同一行内
    expect(items[0]).toMatch(/补充代理意见递交/)
    expect(items[0]).toMatch(/^材料/)
    expect(items).toHaveLength(3)
    // 期限行换成带 aria-label 的统一状态图形：今天到期可被读屏念出来，「· 今天」口径改说「今天到期」
    expect(within(list).getByRole('img', { name: '今天到期' })).toBeTruthy()
    expect(within(list).getByText(/今天到期/)).toBeTruthy()
    expect(within(list).getAllByRole('img', { name: '10 天后' })).toHaveLength(2)
    expect(screen.queryByText('已完成的不该出现')).toBeNull()
    expect(screen.queryByText('昨天的已过期')).toBeNull()
    expect(remindersMock).toHaveBeenCalledWith(1)
    expect(remindersMock).toHaveBeenCalledWith(2)
  })

  it('页头「最近期限」chip：取未完成里最近一条（今天优先）、读屏拼全名+日期+剩余天数、点击滚到右栏期限节', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const chip = screen.getByRole('button', { name: `补充代理意见递交，${TODAY}，今天到期` })
    expect(chip.textContent).toBe('今天到期：补充代理意见递交')
    expect(document.getElementById('rail-deadlines')).toBeTruthy()
    fireEvent.click(chip)
    const calls = vi.mocked(Element.prototype.scrollIntoView).mock.calls
    expect(calls.at(-1)?.[0]).toMatchObject({ behavior: 'smooth', block: 'start' })
  })

  it('期限空态不是纯小字：有「＋ 新增期限」按钮，一点就开新增期限弹窗', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ reminders: [] }))
    casesMock.mockResolvedValueOnce([makeCase({ id: 1, logs: [] })])
    remindersMock.mockImplementation(async () => [])
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    expect(await screen.findByText('暂无未来期限')).toBeTruthy()
    // 无期限时页头不渲染 chip（不占位）
    expect(screen.queryByRole('button', { name: /到期/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '＋ 新增期限' }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新增期限')).toBeTruthy()
  })

  it('合同未勾代理阶段且无案件：空态带「去编辑代理阶段」链接指向项目编辑页', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ representation_stages: [] }))
    casesMock.mockResolvedValueOnce([])
    setupUi()
    expect(await screen.findByText('合同没有勾选代理阶段，也还没有立案的程序')).toBeTruthy()
    const link = screen.getByRole('link', { name: '去编辑代理阶段' })
    expect(link.getAttribute('href')).toBe('/projects/7/edit')
  })

  it('法院联系人按机构分组、律师带证号、涉案与收费取链上标的与合同费用', async () => {
    setupUi()
    await screen.findByText('梁某')
    expect(screen.getByText('法院联系人')).toBeTruthy()
    expect(screen.getAllByText('佛山市中级人民法院').length).toBeGreaterThanOrEqual(2)
    // 合同返回后再按指派 ID 拉执业信息，不依赖整所律师提前加载。
    expect(await screen.findByText(/执业证号 144\*\*\*\*/)).toBeTruthy()
    expect(lawyersMock).toHaveBeenCalledWith({ ids: [1], signal: expect.anything() })
    expect(screen.getByText('标的额')).toBeTruthy()
    expect(screen.getByText('¥50,000 · 半风险')).toBeTruthy()
    // 风险比例只在「涉案与收费」出现一次：右栏「合同要素」去掉了同卡重复的收费方式/风险比例/代理阶段
    expect(screen.getAllByText('8%')).toHaveLength(1)
  })

  it('合同层面的档案全在右栏卡：当事人（我方在前 + 角色）、收费一节（统计条 + 收款行的记收款 ＋）、合同要素；左列不再有档案卡', async () => {
    setupUi()
    await screen.findByText('当事人 · 2')
    expect(screen.getByText('委托人')).toBeTruthy()
    expect(screen.getByText('对方当事人')).toBeTruthy()
    // 「收费」一节：统计条 + 逐笔收款 + 收款行尾的 ＋（节头不再有「＋ 记收款 / ＋ 传发票」）
    const fee = screen.getByText('收费', { selector: 'h4' }).closest('div')!.parentElement!
    expect(within(fee).getAllByText(/前期律师费/).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: '记收款' })).toBeTruthy()
    expect(screen.queryByText('＋ 记收款')).toBeNull()
    expect(screen.queryByText('＋ 传发票')).toBeNull()
    expect(screen.getAllByText('已收')).toBeTruthy()
    expect(screen.getAllByText('已开票')).toBeTruthy()
    const facts = screen.getByText('合同要素').closest('div')!.parentElement!
    expect(within(facts).queryByText('收费方式')).toBeNull()
    expect(within(facts).queryByText('代理阶段')).toBeNull()
    expect(within(facts).getByText('签订日期')).toBeTruthy()
    // 没有律所 ID 对应的 OA 地址：OA 编号是纯文本不是链接（与列表抽屉同一判定）
    expect(within(facts).getByText('2099GZT0001').tagName).toBe('SPAN') // privacy-allow 虚构案号
    // 全部档案事实都在同一个右栏列（`<aside aria-label="项目档案">`）里。
    // 2026-12-27 宽屏版式修复把原来的一张大卡按主题拆成三张 Card（时间人物 / 钱与合同事实 /
    // 合同文件夹），所以不再断言「同一张 section 卡」——契约语义「都在右栏、左列没有档案卡」
    // 改由 aside 容器钉住（左列不含这些事实，右栏 aside 全含）。
    const rail = screen.getByRole('complementary', { name: '项目档案' })
    expect(rail.contains(screen.getByText('当事人 · 2'))).toBe(true)
    expect(rail.contains(screen.getByText('合同要素'))).toBe(true)
    expect(rail.contains(screen.getByRole('button', { name: '记收款' }))).toBe(true)
  })

  it('收费节钱票分开：收款行带开票状态徽标，发票行列重命名文件 + 未关联收款标记 + 复制文件按钮', async () => {
    vi.mocked(listContractInvoices).mockResolvedValueOnce([
      {
        id: 11,
        payment_id: 1,
        original_filename: 'a.pdf',
        display_filename: '发票（某银行与某公司金融借款合同纠纷诉讼委托合同）_20260315开具.pdf',
        file_url: '/media/contracts/invoices/1/a.pdf',
        invoice_code: '',
        invoice_number: '24442000000123456789',
        invoice_date: '2026-03-15',
        amount: null,
        tax_amount: null,
        total_amount: '50000.00',
        seller_name: '',
        buyer_name: '',
        uploaded_at: '2026-03-16T00:00:00Z',
      },
      {
        id: 12,
        payment_id: null,
        original_filename: 'b.pdf',
        display_filename: '发票（某银行与某公司金融借款合同纠纷诉讼委托合同）_20260401开具.pdf',
        file_url: '/media/contracts/invoices/c7/b.pdf',
        invoice_code: '',
        invoice_number: '24442000000987654321',
        invoice_date: '2026-04-01',
        amount: null,
        tax_amount: null,
        total_amount: '20000.00',
        seller_name: '',
        buyer_name: '',
        uploaded_at: '2026-04-02T00:00:00Z',
      },
    ])
    setupUi()
    // 收款线：金额 + 开票状态徽标（绿=已开票）+ 备注（「已开票」在统计格与徽标出现多处）
    const invoicedTexts = await screen.findAllByText('已开票')
    expect(invoicedTexts.length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('前期律师费')).toBeTruthy()
    // 发票线：重命名文件名原样可见；尚未归属收款的票带「未关联收款」；每行有复制文件按钮
    const invoiceName = await screen.findByText(/发票（某银行.*20260401开具\.pdf/)
    expect(screen.getAllByTitle(/复制文件/).length).toBe(2) // 每张发票一个复制按钮
    const fee = screen.getByText('收费', { selector: 'h4' }).closest('div')!.parentElement!
    expect(within(fee).getByText('未关联收款')).toBeTruthy() // 分组眉头（只提示一次，不逐行重复）
    expect(within(fee).getByText('· 1 张待处理')).toBeTruthy()
    // 未关联的票必须给得出「关联」按钮——合同只有一笔收款时也要有入口
    // （曾经只在多笔收款时渲染，结果页面上根本没有可点的按钮）
    expect(within(fee).getByRole('button', { name: /关联到 ¥50,000 那笔收款/ })).toBeTruthy()
    // 已归属的单据：单笔收款没有别的去处，不给「改挂」；「解除关联」保留，作为挂错的出口
    expect(within(fee).getByRole('button', { name: '解除关联' })).toBeTruthy()
    expect(within(fee).getAllByText('¥50000.00').length).toBeGreaterThan(0)
    expect(invoiceName).toBeTruthy()
  })

  it('删发票要过行内确认：一点就没会连磁盘文件一起删掉，且没有撤销', async () => {
    vi.mocked(listContractInvoices).mockResolvedValueOnce([
      {
        id: 31,
        payment_id: null,
        original_filename: 'x.pdf',
        display_filename: '发票_20260401开具.pdf',
        file_url: '/media/contracts/invoices/c7/x.pdf',
        invoice_code: '',
        invoice_number: '24442000000555666777',
        invoice_date: '2026-04-01',
        amount: null,
        tax_amount: null,
        total_amount: '8000.00',
        seller_name: '',
        buyer_name: '',
        uploaded_at: '2026-04-02T00:00:00Z',
      },
    ])
    vi.mocked(deletePaymentInvoice).mockResolvedValue({ success: true })
    setupUi()
    await screen.findByText('发票_20260401开具.pdf')

    // 第一下只是「问」：此时不能发删除请求
    fireEvent.click(screen.getByRole('button', { name: '删除这张发票' }))
    expect(screen.getByText('删除？')).toBeTruthy()
    expect(deletePaymentInvoice).not.toHaveBeenCalled()

    // 第二下才真的删
    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    await waitFor(() => expect(deletePaymentInvoice).toHaveBeenCalledWith(31))
  })

  it('点「关联」后局部刷新：重新拉合同（已开票金额跟着变），不需要手动刷页面', async () => {
    // 关联前：一张未归属的票、已开票 ¥0
    vi.mocked(listContractInvoices).mockResolvedValue([
      {
        id: 21,
        payment_id: null,
        original_filename: 'c.pdf',
        display_filename: '发票（某银行与某公司金融借款合同纠纷诉讼委托合同）_20260501开具.pdf',
        file_url: '/media/contracts/invoices/c7/c.pdf',
        invoice_code: '',
        invoice_number: '24442000000111222333',
        invoice_date: '2026-05-01',
        amount: null,
        tax_amount: null,
        total_amount: '50000.00',
        seller_name: '',
        buyer_name: '',
        uploaded_at: '2026-05-02T00:00:00Z',
      },
    ])
    vi.mocked(attachPaymentInvoice).mockResolvedValue({
      invoice: {} as never,
      invoice_status: 'INVOICED_FULL',
      invoice_status_label: '已开票',
      invoiced_amount: '50000.00',
    })
    // 关联成功后合同返回已开票金额与收款状态（后端重算的结果）
    getContractMock.mockResolvedValueOnce(makeContract())
    getContractMock.mockResolvedValue(
      makeContract({
        total_invoiced: 50000,
        payments: [
          {
            id: 1,
            contract: 7,
            amount: '50000',
            received_at: '2025-03-15',
            note: '前期律师费',
            invoice_status: 'INVOICED_FULL',
            invoice_status_label: '已开票',
          } as ContractListItem['payments'][number],
        ],
      }),
    )
    setupUi()
    const linkButton = await screen.findByRole('button', { name: /关联到 ¥50,000 那笔收款/ })
    const callsBefore = getContractMock.mock.calls.length
    fireEvent.click(linkButton)

    // 关联调用打到正确的收款
    await waitFor(() => expect(attachPaymentInvoice).toHaveBeenCalledWith(21, 1))
    // 关键：合同被重新拉了一次 —— 只刷发票列表的话这里会是 0，页面就停在「已开票 ¥0」
    await waitFor(() => expect(getContractMock.mock.calls.length).toBeGreaterThan(callsBefore))
  })

  it('有律所 ID 的 OA 地址：OA 编号渲染为新标签页链接（含 javascript: 伪协议兜到 #）', async () => {
    getContractMock.mockResolvedValueOnce(
      makeContract({ law_firm_oa_url: 'https://ims.example.com/project/projectView.aspx?keyid=abc' }),
    )
    const first = setupUi()
    const link = await screen.findByRole('link', { name: '2099GZT0001' }) // privacy-allow 虚构案号
    expect(link.getAttribute('href')).toBe('https://ims.example.com/project/projectView.aspx?keyid=abc')
    expect(link.getAttribute('target')).toBe('_blank')
    first.unmount()

    getContractMock.mockResolvedValueOnce(makeContract({ law_firm_oa_url: 'javascript:alert(1)' }))
    setupUi()
    const evil = await screen.findByRole('link', { name: '2099GZT0001' }) // privacy-allow 虚构案号
    expect(evil.getAttribute('href')).toBe('#')
  })
})

describe('DealDetailPage 宽屏版式', () => {
  it('容器居中封顶 1600；单案左列不再被二次限宽 880；右栏三张主题卡同处 aside', async () => {
    casesMock.mockResolvedValueOnce([makeCase({ id: 1 })])
    const { container } = setupUi()
    await screen.findByText('（2025）粤0605民初1234号') // privacy-allow 虚构案号

    const main = container.querySelector('main')!
    expect(main.className).toContain('mx-auto')
    expect(main.className).toContain('@container')
    expect(main.className).toContain('min-[1600px]:max-w-[1600px]')
    expect(main.className).not.toContain('2200px')
    expect(main.className).not.toContain('2480px')

    // 2389px 视口下中间 800px 空洞的直接根因：单案子 div 的 max-w-[880px]。
    // 列宽统一由外层容器 + 栅格决定，页面里不再有任何 880 限宽。
    expect(container.querySelector('.max-w-\\[880px\\]')).toBeNull()

    // 右栏按主题分三张 Card（时间人物 / 钱与合同事实 / 合同文件夹），不再是
    // 一张 1000px+ 的通高窄卡；三张仍在同一个 aside 列里。
    const aside = screen.getByRole('complementary', { name: '项目档案' })
    expect(aside.querySelectorAll(':scope > section').length).toBe(3)
  })
})

describe('DealDetailPage：案件加载失败重试', () => {
  it('casesError 时显示错误条与重试按钮', async () => {
    casesMock.mockRejectedValue(new Error('案件列表挂了'))
    setupUi()
    await waitFor(() => expect(document.body.textContent).toContain('某银行与某公司'))
    // 错误条出现即说明分支已渲染（具体文案由 errMessage 决定）
    expect(document.body.textContent).toContain('重试')
  })
})

// ============ 创建类动作（记日志 / 新增期限）============

describe('DealDetailPage：创建类动作', () => {
  it('页头不再放「新增期限 / 记项目日志」——右栏与案件卡已有入口，不重复', async () => {
    setupUi()
    await waitFor(() => expect(document.body.textContent).toContain('某银行与某公司'))
    // 页头那两个入口已删：整页只剩右栏的「＋ 新增」与案件卡的「＋ 记日志」
    const labels = Array.from(document.querySelectorAll('button')).map((b) => (b.textContent ?? '').trim())
    expect(labels.some((t) => t.includes('新增期限'))).toBe(false)
    expect(labels.some((t) => t.includes('记项目日志'))).toBe(false)
  })

  it('案件卡「＋ 记日志」展开卡内的一行输入（不再是弹窗，与首页「记一笔」同一个组件）', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const btn = Array.from(document.querySelectorAll('button')).find((b) => (b.textContent ?? '').includes('＋ 记日志'))
    expect(btn).toBeTruthy()
    fireEvent.click(btn!)

    // 展开的是输入行本身：没有 dialog、没有标题/说明文案，只有那一个输入框
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await screen.findByPlaceholderText(/记一句/)).toBeTruthy()
    expect(screen.queryByText('日志内容')).toBeNull()
  })

  it('右栏「＋ 新增」打开新增期限弹窗', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const btn = Array.from(document.querySelectorAll('button')).find((b) => (b.textContent ?? '').trim() === '＋ 新增')
    expect(btn).toBeTruthy()
    fireEvent.click(btn!)
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新增期限')).toBeTruthy()
  })

  it('页头不放 Bot 入口（只在导航栏），也不挂嵌入对话区与拖拽把手', async () => {
    media.set('(min-width: 1280px)', true)
    setupUi()
    await waitFor(() => expect(document.body.textContent).toContain('某银行与某公司'))

    const aiBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
      (b.textContent ?? '').includes('Bot'),
    )
    expect(aiBtns).toHaveLength(0)
    expect(document.querySelector('[role="separator"][aria-label="调整 AI 工作区宽度"]')).toBeNull()
  })

  it('右栏「记收款」可点（占位提示，不抛错）', async () => {
    setupUi()
    await waitFor(() => expect(document.body.textContent).toContain('某银行与某公司'))

    const btn = Array.from(document.querySelectorAll('button')).find(
      (b) => b.getAttribute('aria-label') === '记收款',
    )
    if (btn) {
      expect(() => fireEvent.click(btn)).not.toThrow()
    }
  })
})
