// @vitest-environment jsdom
/**
 * DealDetailPage（诉讼项目工作台）渲染单测（jsdom + 真实 timers）。
 *
 * 布局契约（PR B 密度升级，2026-12-30）：
 * - 顶部 hero（`aria-label="项目概览"`）：项目名 / 类型状态徽标 / 当事人 / 标的额 / 收案日 / 快捷动作；
 * - 主区：诉讼程序图（multi）或进度条（chain）保留，其下是项下案件紧凑卡清单（点进
 *   `/projects/:projectId/cases/:caseId`）、就绪度/材料摘要、下一步建案行；
 * - 右栏：DetailRail（期限 / 当事人 / 联系人 / 律师 / 收费 / 合同文件夹）；
 * - 空态：无案件 / 无期限都有引导与动作。
 *
 * 一案完整的日志 / 文件夹 / 证据 / 生成文书 / 办理面板已迁到 `/cases/:id` 案件详情页
 * （CaseDetailPage 自己的测试钉住）；这里不再挂 CaseSection，也不再断言内嵌面板。
 * mock 边界：../../api（合同 / 律师 / 按合同案件 / 按案件提醒 / 文件夹 / 发票等）。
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
  deletePaymentInvoice,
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
const contractBindingMock = vi.mocked(getContractFolderBinding)
const entriesMock = vi.mocked(listFolderEntries)
const setPreviousMock = vi.mocked(setPreviousCase)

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
      { id: 1, contract_id: 7, client_id: 1, role: 'principal', relation: '', role_label: '委托人', client_detail: clientBrief(1, '某银行', true) },
      { id: 2, contract_id: 7, client_id: 2, role: 'opponent', relation: '', role_label: '对方当事人', client_detail: clientBrief(2, '某公司', false) },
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
          {/* 案件详情页用 stub：只验证案件卡链接指向规范地址，不渲染真案件页 */}
          <Route path="/projects/:id/cases/:caseId" element={<div>case-detail-stub</div>} />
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
  // 右栏合同文件夹：默认「已绑定」，否则树不渲染（那是「绑定文件夹」入口的形态）
  contractBindingMock.mockResolvedValue({
    id: 1,
    contract_id: 7,
    folder_path: '/tmp/合同',
    folder_path_display: '/tmp/合同',
    storage_type: 'local',
    is_accessible: true,
  } as never)
  entriesMock.mockResolvedValue({
    browsable: true,
    message: null,
    path_display: '/tmp/合同',
    subpath: '',
    parent_subpath: '',
    folders: [{ name: '1-合同资料', subpath: '1-合同资料' }],
    files: [],
  } as never)
  casesMock.mockResolvedValue([
    // 故意乱序给：二审（2026）在前、一审（2025）在后，页面应按收案日期排。
    // 二审写了 previous_case_id：**顶部进度条只在「多案但同一条程序线」时才画**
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

/* ============ 工作台 hero / 案件清单 / 空态（PR B 新布局） ============ */

describe('DealDetailPage 项目工作台 hero 与案件清单', () => {
  it('hero：项目名主标题、类型/状态徽标（StatusBadge 文字）、当事人与标的额、收案日', async () => {
    setupUi()
    const h1 = await screen.findByRole('heading', { level: 1 })
    expect(h1.textContent).toBe('某银行与某公司金融借款合同纠纷诉讼委托合同')
    const hero = screen.getByRole('region', { name: '项目概览' })
    expect(within(hero).getByText('民商事')).toBeTruthy()
    expect(within(hero).getByText('在办')).toBeTruthy()
    expect(within(hero).getByText(/当事人/).textContent).toContain('某银行')
    expect(within(hero).getByText(/当事人/).textContent).toContain('某公司')
    expect(within(hero).getByText('标的额').textContent).toContain('¥3,200,000')
    expect(within(hero).getByText(/收案/).textContent).toContain('2025年3月17日')
  })

  it('项下案件紧凑卡：每案一卡（案号·机构·案由一行，程序/状态/标的/最近更新一行），案件名链接指向 /projects/:id/cases/:caseId', async () => {
    setupUi()
    await screen.findByText('（2026）粤06民终887号') // privacy-allow 虚构案号
    const row2 = document.getElementById('case-2')!
    // 第二行元数据收敛：案号 · 机构 · 案由 · 收案，全部在同一行元数据里
    expect(within(row2).getByText('（2026）粤06民终887号')).toBeTruthy()
    expect(within(row2).getByText('佛山市中级人民法院')).toBeTruthy()
    expect(within(row2).getByText('金融借款合同纠纷')).toBeTruthy()
    expect(within(row2).getByText('收案')).toBeTruthy()
    expect(within(row2).getByText('2026-03-05')).toBeTruthy()
    // 标题「某公司与某银行…」已含全部当事人姓名 → 不再重复渲染当事人行
    expect(within(row2).queryByText('被上诉人')).toBeNull()
    expect(within(row2).queryByText('上诉人')).toBeNull()
    // 状态行：程序类型 + 状态徽标 + 最近更新
    expect(within(row2).getByText('二审')).toBeTruthy()
    expect(within(row2).getByText('在办')).toBeTruthy()
    expect(within(row2).getByText('最近更新 2026-03-05')).toBeTruthy()
    // 案件名是真锚点，指向规范案件详情地址（不是旧的 /cases/:id）
    const nameLink = within(row2).getByRole('link', { name: '某公司与某银行金融借款合同纠纷二审' })
    expect(nameLink.getAttribute('href')).toBe('/projects/7/cases/2')
    // 卡片 CTA 也指向同一地址
    const cta = within(row2).getByRole('link', { name: '进入案件页：某公司与某银行金融借款合同纠纷二审' })
    expect(cta.getAttribute('href')).toBe('/projects/7/cases/2')
    const row1 = document.getElementById('case-1')!
    expect(within(row1).getByText('已结案')).toBeTruthy()
    // 标的额只在状态行出现一次（不再在 meta 行重复）；保全紧跟在状态行
    expect(within(row1).getAllByText('¥3,200,000')).toHaveLength(1)
    expect(within(row1).getByText('保全 ¥1,600,000')).toBeTruthy()
    // 行 1 标题「某银行诉某公司…」也包含当事人姓名 → 不画当事人行
    expect(within(row1).queryByText('原告')).toBeNull()
    // 点 CTA 进入案件详情页路由（stub 渲染；页面卸载后行节点不再是当前页）
    fireEvent.click(cta)
    expect(await screen.findByText('case-detail-stub')).toBeTruthy()
  })

  it('项下案件紧凑卡：标题未包含当事人姓名（泛称）时才补一行紧凑当事人行', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({
        id: 3,
        name: '买卖合同纠纷一审',
        case_numbers: [],
        parties: [
          { id: 5, case: 3, client: 1, legal_status: '原告', client_detail: clientBrief(1, '某银行', true) },
          { id: 6, case: 3, client: 2, legal_status: '被告', client_detail: clientBrief(2, '某公司', false) },
        ],
      }),
    ])
    setupUi()
    await screen.findByText('买卖合同纠纷一审')
    const row = document.getElementById('case-3')!
    // 标题不含当事人名 → 当事人行出现，且以「地位 + 姓名」紧凑展示
    expect(within(row).getByText('原告')).toBeTruthy()
    expect(within(row).getByText('某银行')).toBeTruthy()
    expect(within(row).getByText('被告')).toBeTruthy()
    expect(within(row).getByText('某公司')).toBeTruthy()
    // 无案号时元数据行仍保留机构/案由
    expect(within(row).getByText('佛山市南海区人民法院')).toBeTruthy()
    expect(within(row).getByText('金融借款合同纠纷')).toBeTruthy()
  })

  it('项目页不再内嵌 CaseSection 完整操作面板（无 tab、无内嵌记日志按钮；日志在案件详情页）', async () => {
    setupUi()
    await screen.findByText('（2026）粤06民终887号') // privacy-allow 虚构案号
    // 旧案件卡的三视图 tab 与卡内「＋ 记日志」都已迁走
    expect(screen.queryByRole('tablist', { name: '案件内容视图' })).toBeNull()
    expect(screen.queryByRole('tab', { name: '文件夹' })).toBeNull()
    expect(screen.queryByText('收到上诉状')).toBeNull()
    // 但「最近更新」仍从日志日期取（行 2 的日志是 2026-03-05）
    expect(within(document.getElementById('case-2')!).getByText('最近更新 2026-03-05')).toBeTruthy()
  })

  it('hero 快捷动作：「＋ 新建案件」打开建案弹窗（阶段固定为下一程序「执行」）', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    // hero 主按钮 + 项下案件节头各有一个「＋ 新建案件」，点 hero 的那个
    const hero = screen.getByRole('region', { name: '项目概览' })
    fireEvent.click(within(hero).getByRole('button', { name: '＋ 新建案件' }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByRole('heading', { name: '新建执行案件' })).toBeTruthy()
  })

  it('hero 快捷动作：「项目办理」打开项目级办理抽屉；「编辑」指向 /projects/:id/edit；「AI 上下文」打开笔记抽屉', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const hero = screen.getByRole('region', { name: '项目概览' })
    expect(within(hero).getByRole('link', { name: '编辑' }).getAttribute('href')).toBe('/projects/7/edit')
    fireEvent.click(within(hero).getByRole('button', { name: '项目办理' }))
    // 项目级办理抽屉：抬头写「办理」+『项目级』
    expect(await screen.findByText('办理')).toBeTruthy()
    expect(screen.getByText('项目级')).toBeTruthy()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByText('项目级')).toBeNull())
    fireEvent.click(within(hero).getByRole('button', { name: 'AI 上下文' }))
    expect(await screen.findByText(/这个项目上所有律师存的 AI 笔记/)).toBeTruthy()
  })

  it('hero 快捷动作：「＋ 记日志」展开一行 QuickCapture（可选归属案件，不弹 dialog）', async () => {
    setupUi()
    await screen.findByText('（2026）粤06民终887号') // privacy-allow 虚构案号
    const hero = screen.getByRole('region', { name: '项目概览' })
    fireEvent.click(within(hero).getByRole('button', { name: '＋ 记日志' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await screen.findByRole('region', { name: '记日志' })).toBeTruthy()
    expect(screen.getByPlaceholderText(/记一句/)).toBeTruthy()
    // 多案时给归属案件选择
    expect(screen.getByLabelText('归属案件')).toBeTruthy()
    // 再点一次收起
    fireEvent.click(within(hero).getByRole('button', { name: '＋ 记日志' }))
    expect(screen.queryByRole('region', { name: '记日志' })).toBeNull()
  })

  it('hero 快捷动作：「生成文书」打开选案弹窗，选一案链接到该案详情页（生成文书在案件页内）', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const hero = screen.getByRole('region', { name: '项目概览' })
    fireEvent.click(within(hero).getByRole('button', { name: '生成文书' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('选择要生成文书的案件')).toBeTruthy()
    const pick = within(dialog).getAllByRole('link').find((a) => a.getAttribute('href') === '/projects/7/cases/2')!
    expect(pick).toBeTruthy()
    // 点选后关闭弹窗并进入案件页
    fireEvent.click(pick)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('无案件（合同勾了阶段）：项下案件空态给引导 + 新建按钮，期限/就绪度各有空态或数据', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ representation_stages: ['一审'] }))
    casesMock.mockResolvedValueOnce([])
    remindersMock.mockImplementation(async () => [])
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    expect(await screen.findByText(/还没有项下案件/)).toBeTruthy()
    // 空态里的「＋ 新建案件」按钮可达（点开建案弹窗，阶段=一审）
    const empties = screen.getAllByRole('button', { name: '＋ 新建案件' })
    expect(empties.length).toBeGreaterThanOrEqual(1)
    fireEvent.click(empties[0]!)
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByRole('heading', { name: '新建一审案件' })).toBeTruthy()
    expect(screen.getByText(/尚无案件可汇总就绪度/)).toBeTruthy()
  })

  it('无期限空态：主区不重复渲染「关键期限」卡，右栏期限节只保留唯一「＋ 新增期限」入口（点开弹窗）', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ reminders: [] }))
    casesMock.mockResolvedValueOnce([makeCase({ id: 1, logs: [] })])
    remindersMock.mockImplementation(async () => [])
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    expect(await screen.findByText('暂无未来期限')).toBeTruthy()
    expect(screen.queryByText('关键期限')).toBeNull()
    expect(screen.queryByRole('button', { name: '新增一条期限' })).toBeNull()
    const rail = screen.getByRole('complementary', { name: '项目档案' })
    expect(within(rail).queryByRole('button', { name: '＋ 新增' })).toBeNull()
    fireEvent.click(within(rail).getByRole('button', { name: '＋ 新增期限' }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新增期限')).toBeTruthy()
  })

  it('合同未勾代理阶段且无案件：空态带「去编辑代理阶段」链接指向项目编辑页，且不露出新建案件', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ representation_stages: [] }))
    casesMock.mockResolvedValueOnce([])
    setupUi()
    expect(await screen.findByText('合同没有勾选代理阶段，也还没有立案的程序')).toBeTruthy()
    const link = screen.getByRole('link', { name: '去编辑代理阶段' })
    expect(link.getAttribute('href')).toBe('/projects/7/edit')
    // 合同没有可建阶段：hero/空态都不给新建案件按钮
    expect(screen.queryByRole('button', { name: '＋ 新建案件' })).toBeNull()
  })
})

/* ============ 程序链 / 程序图（保留既有行为） ============ */

describe('DealDetailPage 程序链与案件清单', () => {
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

  it('stepper 点击滚到对应案件行', async () => {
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

  it('上一阶段有多个案件时，建案弹窗不猜血缘：明说「先不写前序」（261 型）', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    setupUi()
    await screen.findByText('2 个案件')
    fireEvent.click(screen.getByText('＋ 新建二审案件'))

    await screen.findByRole('dialog')
    expect(screen.getByText(/有 2\s*个案件/)).toBeTruthy()
    expect(screen.getByText(/先不写前序/)).toBeTruthy()
  })

  it('「＋ 新建执行案件」打开建案弹窗，阶段固定为「执行」、默认名带上一程的案由', async () => {
    setupUi()
    fireEvent.click(await screen.findByText('＋ 新建执行案件'))

    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新建执行案件')).toBeTruthy()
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

  it('合同一个阶段都没勾（有案件）：只按案件出节点，没有下一步行也不露新建案件', async () => {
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
    expect(screen.queryByText('×2')).toBeNull()
    expect(screen.queryByTitle('跳到 一审')).toBeNull()
    expect(screen.getByTitle('跳到 对甲的一审')).toBeTruthy()
    expect(screen.getByTitle('跳到 对乙的一审')).toBeTruthy()
  })

  it('单案：顶部不画进度条（阶段/状态/机构在案件清单里已有），下一步行照旧；hero 摆出全部代理阶段', async () => {
    casesMock.mockResolvedValueOnce([makeCase({ id: 1 })])
    setupUi()
    // 等案件清单真的到位再断言，否则「还没渲染」会被误读成「确实不画」
    await screen.findByText('（2025）粤0605民初1234号') // privacy-allow 虚构案号
    expect(screen.queryByTitle(/^跳到 /)).toBeNull()
    expect(screen.queryByText('1 个案件')).toBeNull()
    // 单案也不是没话说：「下一步是什么」由最下方的行回答，而且带按钮
    expect(screen.getByText('＋ 新建二审案件')).toBeTruthy()
    // 合同勾了一审/二审/执行 → hero 里三个代理阶段 chip，已启动/未启动靠 title 区分
    const hero = screen.getByRole('region', { name: '项目概览' })
    const stageLabel = within(hero).getByText('代理阶段')
    expect(stageLabel).toBeTruthy()
    const todos = within(hero).getAllByTitle('未启动')
    expect(todos.map((el) => el.textContent)).toEqual(['二审', '执行'])
  })

  it('多案程序图（multi）：hero 不再重复代理阶段 chip（泳道列头与案件清单已经说过）', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    setupUi()
    await screen.findByText('2 个案件')
    expect(screen.queryByText('代理阶段')).toBeNull()
    expect(screen.queryByTitle('未启动')).toBeNull()
  })

  it('系列案形态（4 案互不相干）：程序图里一案一行，点行滚到该案', async () => {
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

    const chart = within(card).getByRole('group', { name: '项目总览' })
    expect(within(chart).getAllByTitle(/^跳到 /)).toHaveLength(4)
    expect(within(chart).getByTitle('跳到 某运业公司诉某电器公司买卖合同纠纷')).toBeTruthy()

    within(chart).getByTitle('跳到 黄某诉某电器公司劳动争议').click()
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
  })

  it('多线且每条线都是链条：程序图里每条线一个可折叠分支，线名只出现一次', async () => {
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, start_date: '2026-01-02', group_name: '甲案' }),
      makeCase({ id: 2, current_stage: '二审', previous_case_id: 1, start_date: '2026-05-02', group_name: '甲案' }),
      makeCase({ id: 3, start_date: '2026-02-02', group_name: '乙案' }),
      makeCase({ id: 4, current_stage: '二审', previous_case_id: 3, start_date: '2026-06-02', group_name: '乙案' }),
    ])
    setupUi()
    const chart = await screen.findByRole('group', { name: '项目总览' })
    expect(within(chart).getAllByText('一审 → 二审 · 2 个案件')).toHaveLength(2)
    expect(within(chart).getAllByText('甲案')).toHaveLength(1)
    expect(within(chart).getByText('乙案')).toBeTruthy()
    expect(within(chart).getAllByTitle(/^跳到 /)).toHaveLength(4)

    const branch = within(chart).getByRole('button', { expanded: true, name: /甲案/ })
    fireEvent.click(branch)
    expect(within(chart).getAllByTitle(/^跳到 /)).toHaveLength(2)
    fireEvent.click(within(chart).getByRole('button', { expanded: false, name: /甲案/ }))
    expect(within(chart).getAllByTitle(/^跳到 /)).toHaveLength(4)
  })

  it('平行两案（multi）补上前序后，页面当场变成「一条线」的进度条', async () => {
    const linked = [
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09', previous_case_id: 1 }),
    ]
    casesMock.mockResolvedValueOnce([
      makeCase({ id: 1, name: '对甲的一审', start_date: '2026-03-04' }),
      makeCase({ id: 2, name: '对乙的一审', start_date: '2026-03-09' }),
    ])
    casesMock.mockResolvedValue(linked)
    setupUi()

    await screen.findByText('2 个案件')
    expect(screen.queryByTitle('跳到 一审')).toBeNull()

    // 紧凑卡上每条无前序的案件都有一个「关联前序案件」入口
    fireEvent.click(screen.getAllByRole('button', { name: '关联前序案件' })[1]!)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByText('对甲的一审'))
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    await waitFor(() => expect(setPreviousMock).toHaveBeenCalledWith(2, 1))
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
    expect(screen.queryByTitle('跳到 二审')).toBeNull()
    expect(screen.queryByTitle('未启动')).toBeNull()
    expect(screen.queryByText('＋ 新建二审案件')).toBeNull()
  })
})

/* ============ 右栏与档案 ============ */

describe('DealDetailPage 右栏与档案', () => {
  it('期限三源合流按到期升序：今日日志级标红在前、合同直挂、案件直挂开庭；已完成与过期剔除', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const rail = screen.getByRole('complementary', { name: '项目档案' })
    const deadlineSection = within(rail).getByText('期限').closest('div')!.parentElement!
    const items = within(deadlineSection)
      .getAllByText(/补充代理意见递交|合同直挂期限|二审开庭/)
      .map((n) => n.textContent ?? '')
    expect(items[0]).toMatch(/补充代理意见递交/)
    expect(items[0]).toMatch(/^材料/)
    expect(items).toHaveLength(3)
    expect(within(deadlineSection).getByRole('img', { name: '今天到期' })).toBeTruthy()
    expect(within(deadlineSection).getByText(/今天到期/)).toBeTruthy()
    expect(within(deadlineSection).getAllByRole('img', { name: '10 天后' })).toHaveLength(2)
    expect(screen.queryByText('已完成的不该出现')).toBeNull()
    expect(screen.queryByText('昨天的已过期')).toBeNull()
    expect(remindersMock).toHaveBeenCalledWith(1)
    expect(remindersMock).toHaveBeenCalledWith(2)
  })

  it('hero「最近期限」chip：取未完成里最近一条（今天优先）、读屏拼全名+日期+剩余天数、点击滚到右栏期限节', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const chip = screen.getByRole('button', { name: `补充代理意见递交，${TODAY}，今天到期` })
    expect(chip.textContent).toBe('今天到期：补充代理意见递交')
    expect(document.getElementById('rail-deadlines')).toBeTruthy()
    fireEvent.click(chip)
    const calls = vi.mocked(Element.prototype.scrollIntoView).mock.calls
    expect(calls.at(-1)?.[0]).toMatchObject({ behavior: 'smooth', block: 'start' })
  })

  it('无期限时 hero 不渲染 chip；右栏期限空态有「＋ 新增期限」按钮，一点就开弹窗', async () => {
    getContractMock.mockResolvedValueOnce(makeContract({ reminders: [] }))
    casesMock.mockResolvedValueOnce([makeCase({ id: 1, logs: [] })])
    remindersMock.mockImplementation(async () => [])
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    expect(await screen.findByText('暂无未来期限')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /到期/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '＋ 新增期限' }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新增期限')).toBeTruthy()
  })

  it('法院联系人按机构分组、律师带证号、右栏涉案与收费取链上标的与合同费用', async () => {
    setupUi()
    await screen.findByText('梁某')
    expect(screen.getByText('法院联系人')).toBeTruthy()
    const rail = screen.getByRole('complementary', { name: '项目档案' })
    expect(within(rail).getAllByText('佛山市中级人民法院').length).toBeGreaterThanOrEqual(1)
    expect(await screen.findByText(/执业证号 144\*\*\*\*/)).toBeTruthy()
    expect(lawyersMock).toHaveBeenCalledWith({ ids: [1], signal: expect.anything() })
    // 「标的额」在 hero 与此处各出现一次（过滤掉 hero 概览里的那一处）
    expect(within(rail).getByText('标的额')).toBeTruthy()
    expect(screen.getByText('¥50,000 · 半风险')).toBeTruthy()
    expect(screen.getAllByText('8%')).toHaveLength(1)
  })

  it('合同层面的档案全在右栏卡：当事人（我方在前 + 角色）、收费一节（统计条 + 收款行的记收款 ＋）、合同要素', async () => {
    setupUi()
    await screen.findByText('当事人 · 2')
    const rail = screen.getByRole('complementary', { name: '项目档案' })
    expect(within(rail).getByText('委托人')).toBeTruthy()
    expect(within(rail).getByText('对方当事人')).toBeTruthy()
    const fee = within(rail).getByText('收费', { selector: 'h4' }).closest('div')!.parentElement!
    expect(within(fee).getAllByText(/前期律师费/).length).toBeGreaterThan(0)
    expect(within(rail).getByRole('button', { name: '记收款' })).toBeTruthy()
    expect(screen.queryByText('＋ 记收款')).toBeNull()
    expect(screen.queryByText('＋ 传发票')).toBeNull()
    expect(within(rail).getAllByText('已收')).toBeTruthy()
    expect(within(rail).getAllByText('已开票')).toBeTruthy()
    const facts = within(rail).getByText('合同要素').closest('div')!.parentElement!
    expect(within(facts).queryByText('收费方式')).toBeNull()
    expect(within(facts).queryByText('代理阶段')).toBeNull()
    expect(within(facts).getByText('签订日期')).toBeTruthy()
    expect(within(facts).getByText('2099GZT0001').tagName).toBe('SPAN') // privacy-allow 虚构案号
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
    const invoicedTexts = await screen.findAllByText('已开票')
    expect(invoicedTexts.length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('前期律师费')).toBeTruthy()
    const invoiceName = await screen.findByText(/发票（某银行.*20260401开具\.pdf/)
    expect(screen.getAllByTitle(/复制文件/).length).toBe(2)
    const fee = screen.getByText('收费', { selector: 'h4' }).closest('div')!.parentElement!
    expect(within(fee).getByText('未关联收款')).toBeTruthy()
    expect(within(fee).getByText('· 1 张待处理')).toBeTruthy()
    expect(within(fee).getByRole('button', { name: /关联到 ¥50,000 那笔收款/ })).toBeTruthy()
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

    fireEvent.click(screen.getByRole('button', { name: '删除这张发票' }))
    expect(screen.getByText('删除？')).toBeTruthy()
    expect(deletePaymentInvoice).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    await waitFor(() => expect(deletePaymentInvoice).toHaveBeenCalledWith(31))
  })

  it('点「关联」后局部刷新：重新拉合同（已开票金额跟着变），不需要手动刷页面', async () => {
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

    await waitFor(() => expect(attachPaymentInvoice).toHaveBeenCalledWith(21, 1))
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

  it('右栏合同文件夹树里点文件 → 文档栏 OnlyOffice 预览（合同通道）', async () => {
    vi.mocked(renameFolderEntry).mockResolvedValue({ subpath: '改后.docx', name: '改后.docx' })
    entriesMock.mockResolvedValue({
      browsable: true,
      message: null,
      path_display: '/tmp/合同',
      subpath: '',
      parent_subpath: '',
      folders: [],
      files: [{ name: '合同扫描件.docx', subpath: '合同扫描件.docx', size: 2048, modified_at: '2026-09-29T10:00:00' }],
    } as never)
    setupUi()
    const fileRow = await screen.findByRole('treeitem', { name: '合同扫描件.docx' })
    fireEvent.click(fileRow)
    const view = await screen.findByTestId('office-view')
    expect(view.getAttribute('data-mode')).toBe('edit')
    expect(view.getAttribute('data-url')).toBe(
      '/api/v1/contracts/7/folder-file?subpath=%E5%90%88%E5%90%8C%E6%89%AB%E6%8F%8F%E4%BB%B6.docx',
    )
    // 档案卡（右栏合同文件夹那张 section）的子树里没有画布
    const railCard = screen.getByText('合同文件夹').closest('section')!
    expect(railCard.contains(view)).toBe(false)
    // jsdom 净宽 1024 → 走③：文档占满整宽、排到内容之上
    expect(view.closest('.order-first')).not.toBeNull()
  })
})

/* ============ 版式 / 错误 / 其它 ============ */

describe('DealDetailPage 宽屏版式', () => {
  it('容器居中封顶 1600；无 880 二次限宽；源栏三张主题卡同处 aside；无案件时格不塌', async () => {
    casesMock.mockResolvedValueOnce([makeCase({ id: 1 })])
    const { container } = setupUi()
    await screen.findByText('（2025）粤0605民初1234号') // privacy-allow 虚构案号

    const main = container.querySelector('main')!
    expect(main.className).toContain('mx-auto')
    expect(main.className).toContain('@container')
    expect(main.className).toContain('min-[1600px]:max-w-[1600px]')
    expect(main.className).not.toContain('2200px')
    expect(main.className).not.toContain('2480px')
    expect(container.querySelector('.max-w-\\[880px\\]')).toBeNull()

    const aside = screen.getByRole('complementary', { name: '项目档案' })
    expect(aside.querySelectorAll(':scope > section').length).toBe(3)
  })
})

describe('DealDetailPage：案件加载失败重试', () => {
  it('casesError 时显示错误条与重试按钮', async () => {
    casesMock.mockRejectedValue(new Error('案件列表挂了'))
    setupUi()
    await waitFor(() => expect(document.body.textContent).toContain('某银行与某公司'))
    expect(document.body.textContent).toContain('重试')
  })
})

/* ============ 加载 / 重定向 / 助手上下文（原样保留） ============ */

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
  it('加载中给 spinner 文案；到达后主标题即合同名，类型/状态徽标在 hero', async () => {
    setupUi()
    expect(screen.getByText('正在加载委托…')).toBeTruthy()
    const h1 = await screen.findByRole('heading', { level: 1 })
    expect(h1.textContent).toBe('某银行与某公司金融借款合同纠纷诉讼委托合同')
    const hero = screen.getByRole('region', { name: '项目概览' })
    expect(within(hero).getByText('民商事')).toBeTruthy()
    // 建档编号同时出现在 hero 与档案「合同要素」里，两处都是真实字段
    expect(screen.getAllByText(/2025_MS_HT_0031/).length).toBeGreaterThanOrEqual(1)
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
    getContractMock.mockResolvedValueOnce(makeContract({ case_type: 'advisor', case_type_label: '常年法律顾问' }))
    setupUi()
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.queryByText('nonlit-stub')).toBeNull()
  })
})

describe('DealDetailPage：创建类动作与无障碍', () => {
  it('「＋ 新增」在右栏期限节头打开新增期限弹窗', async () => {
    setupUi()
    await screen.findByText('二审开庭')
    const btn = Array.from(document.querySelectorAll('button')).find((b) => (b.textContent ?? '').trim() === '＋ 新增')
    expect(btn).toBeTruthy()
    fireEvent.click(btn!)
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('新增期限')).toBeTruthy()
  })

  it('页面不放 Bot 入口（只在导航栏），也不挂嵌入对话区与拖拽把手', async () => {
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
