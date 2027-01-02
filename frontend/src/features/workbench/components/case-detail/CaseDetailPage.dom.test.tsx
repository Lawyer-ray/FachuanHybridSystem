// @vitest-environment jsdom
/**
 * CaseDetailPage（`/cases/:id` 案件独立详情页）渲染单测（jsdom）。
 *
 * mock 边界：../../api 的读取端点、OnlyOffice 画布、证据/回传核对/起草弹窗与
 * copilot store（只验证上下文绑定，不拉真会话）。覆盖：加载态、页头标题与面包屑、
 * 四个页签切换（日志 / 卷宗 / 证据 / 回传核对）、记日志入口、非法 id 重定向、
 * 加载失败错误态、助手上下文绑定 origin='case'。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getCaseDetail: vi.fn(),
  getContract: vi.fn(),
  listCasesByContract: vi.fn(),
  listRemindersByCase: vi.fn(),
  getCaseFolderBinding: vi.fn(),
  listFolderEntries: vi.fn(),
  listReminderTypes: vi.fn(),
  createReminder: vi.fn(),
  createCaseLog: vi.fn(),
  parseScheduleText: vi.fn(),
  listCaseRuns: vi.fn(),
  getCaseReadiness: vi.fn(),
  getCaseMaterialStatus: vi.fn(),
  listCaseTemplateBindings: vi.fn(),
  listAvailableCaseTemplates: vi.fn(),
  bindCaseTemplate: vi.fn(),
  unbindCaseTemplate: vi.fn(),
  generateCaseTemplateDoc: vi.fn(),
  updateCase: vi.fn(),
  createCaseNumber: vi.fn(),
  deleteCaseNumber: vi.fn(),
  createCaseParty: vi.fn(),
  updateCaseParty: vi.fn(),
  deleteCaseParty: vi.fn(),
  deleteCaseAssignment: vi.fn(),
  updateCaseLog: vi.fn(),
  deleteCaseLog: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))

const copilot = vi.hoisted(() => ({
  context: null as { origin: string; refId: number; title: string } | null,
  pageHint: '',
  openCopilot: vi.fn(),
  prefillCopilot: vi.fn(),
}))
vi.mock('@/features/copilot/launch', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/copilot/launch')>()),
  openCopilot: copilot.openCopilot,
  prefillCopilot: copilot.prefillCopilot,
}))
vi.mock('@/features/copilot/store', () => ({
  useCopilot: {
    getState: () => ({
      get context() {
        return copilot.context
      },
      setPageHint: (v: string) => {
        copilot.pageHint = v
      },
      enterContext: (c: { origin: string; refId: number; title: string }) => {
        copilot.context = c
        return Promise.resolve()
      },
      exitContext: () => {
        copilot.context = null
        return Promise.resolve()
      },
    }),
  },
}))

vi.mock('@/components/shared/onlyoffice/OfficeView', () => ({
  OfficeView: (p: { fileUrl: string; fileName: string; mode?: string }) => (
    <div data-testid="office-view" data-url={p.fileUrl} data-mode={p.mode}>
      {p.fileName}
    </div>
  ),
}))
vi.mock('@/features/evidence', () => ({
  EvidenceCasePanel: ({ caseId }: { caseId: number }) => <div data-testid="evidence-panel">证据 {caseId}</div>,
}))
vi.mock('@/features/material-prep', () => ({
  CaseVerifyCard: ({ caseId }: { caseId: number }) => <div data-testid="verify-card">核对 {caseId}</div>,
}))
vi.mock('@/features/doc-generation', () => ({
  DraftDialog: ({ open, caseId }: { open: boolean; caseId?: number | null }) =>
    open ? <div data-testid="draft-dialog">起草 {caseId}</div> : null,
}))
vi.mock('@/features/quick-capture', () => ({
  QuickCapture: ({ onEscape }: { onEscape?: () => void }) => (
    <div data-testid="quick-capture">
      <button type="button" onClick={onEscape}>
        收起
      </button>
    </div>
  ),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import type { CaseListItem, ContractListItem } from '../../types'
import { CaseDetailPage } from './CaseDetailPage'

function clientBrief(id: number, name: string, ours: boolean) {
  return {
    id,
    name,
    is_our_client: ours,
    phone: null,
    address: null,
    id_number: null,
    legal_representative: null,
  }
}

function makeCase(over: Partial<CaseListItem> = {}): CaseListItem {
  return {
    id: 11,
    name: '某银行诉某公司金融借款合同纠纷',
    status: '在办',
    is_filed: true,
    filing_number: null,
    case_type: 'civil',
    start_date: '2025-03-17',
    effective_date: null,
    specified_date: null,
    target_amount: '3200000',
    preservation_amount: null,
    cause_of_action: '金融借款合同纠纷',
    current_stage: '一审',
    contract_id: 7,
    previous_case_id: null,
    group_key: '',
    group_name: '',
    parties: [
      { id: 1, case: 11, client: 1, legal_status: '原告', client_detail: clientBrief(1, '某银行', true) },
      { id: 2, case: 11, client: 2, legal_status: '被告', client_detail: clientBrief(2, '某公司', false) },
    ],
    assignments: [
      { id: 1, case: 11, lawyer: 9, lawyer_detail: { id: 9, username: 'hs', real_name: '黄某', phone: '138' } },
    ],
    logs: [
      {
        id: 1,
        case: 11,
        content: '收到法院送达的开庭传票',
        actor: 9,
        attachments: [],
        reminders: [],
        actor_detail: { id: 9, username: 'hs', real_name: '黄某', phone: null },
        created_at: '2025-04-02T09:00:00Z',
        updated_at: '2025-04-02T09:00:00Z',
      },
    ],
    case_numbers: [{ id: 1, number: '（2025）粤0605民初1234号', remarks: '', created_at: '2025-04-02T00:00:00Z' }], // privacy-allow 虚构案号
    supervising_authorities: [
      { id: 1, name: '佛山市南海区人民法院', authority_type: 'trial', authority_type_display: '法院', created_at: '2025-03-17T00:00:00Z' },
    ],
    chats: [],
    contacts: [],
    ...over,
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
    specified_date: null,
    start_date: '2025-03-12',
    end_date: null,
    is_filed: true,
    filing_number: null,
    fee_mode: '固定收费',
    fixed_amount: '50000',
    risk_rate: null,
    custom_terms: null,
    representation_stages: ['一审'],
    law_firm_oa_url: null,
    law_firm_oa_case_number: null,
    law_firm_oa_guid: null,
    has_matched_templates: false,
    can_archive: false,
    case_count: 1,
    total_received: 0,
    total_invoiced: 0,
    unpaid_amount: null,
    contract_parties: [],
    assignments: [],
    primary_lawyer: null,
    reminders: [],
    payments: [],
    client_payment_records: [],
    supplementary_agreements: [],
    ...over,
  } as ContractListItem
}

function setupUi(path = '/projects/7/cases/11') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/projects" element={<div>projects-list</div>} />
          <Route path="/projects/:id/cases/:caseId" element={<CaseDetailPage />} />
          <Route path="/cases/:id" element={<CaseDetailPage />} />
          <Route path="/projects/:id" element={<div>project-detail</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  copilot.context = null
  copilot.pageHint = ''
  api.getCaseDetail.mockResolvedValue(makeCase())
  api.getContract.mockResolvedValue(makeContract())
  api.listCasesByContract.mockResolvedValue([
    makeCase({ id: 11 }),
    makeCase({ id: 12, name: '二审案', current_stage: '二审' }),
  ])
  api.listRemindersByCase.mockResolvedValue([])
  api.getCaseFolderBinding.mockResolvedValue({
    id: 1,
    case_id: 11,
    folder_path: '/tmp/案件',
    folder_path_display: '/tmp/案件',
    storage_type: 'local',
    is_accessible: true,
  })
  api.listFolderEntries.mockResolvedValue({
    browsable: true,
    message: null,
    path_display: '/tmp/案件',
    subpath: '',
    parent_subpath: '',
    folders: [],
    files: [{ name: '起诉状.pdf', subpath: '起诉状.pdf', size: 2048, modified_at: '2025-03-18T10:00:00' }],
  })
  api.listReminderTypes.mockResolvedValue([{ value: 'other', label: '其他' }])
  api.getCaseReadiness.mockResolvedValue({
    case_id: 11,
    stage: '一审',
    mode: 'filing',
    passed: 1,
    total: 2,
    ready: false,
    checks: [
      { key: 'party', label: '主体适格', ok: true, detail: '已填当事人', field: 'parties' },
      { key: 'jurisdiction', label: '管辖条件', ok: false, detail: '需确认管辖法院', field: 'supervising_authorities' },
    ],
  })
  api.getCaseMaterialStatus.mockResolvedValue({
    case_id: 11,
    profile_key: 'loan',
    profile_label: '借款/金融借贷',
    ok_count: 1,
    need_count: 2,
    missing_count: 1,
    stale_count: 0,
    ready: false,
    slots: [
      { key: 'contract', label: '借款/主合同', status: 'ok', file_names: ['借款合同.pdf'], reason: '' },
      { key: 'iou', label: '借据或放款凭证', status: 'miss', file_names: [], reason: '未找到含「借据/放款凭证」字样的材料' },
    ],
  })
  api.listCaseTemplateBindings.mockResolvedValue({ categories: [], total_count: 0 })
  api.listAvailableCaseTemplates.mockResolvedValue([])
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('CaseDetailPage 加载与页头', () => {
  it('加载中给 spinner 文案；到达后主标题即案件全名，面包屑指向所属项目', async () => {
    setupUi()
    expect(screen.getByText('正在加载案件…')).toBeTruthy()
    expect(await screen.findByRole('heading', { level: 1, name: '某银行诉某公司金融借款合同纠纷' })).toBeTruthy()
    const projLink = screen.getByRole('link', { name: /某银行与某公司金融借款合同纠纷诉讼委托合同/ })
    expect(projLink.getAttribute('href')).toBe('/projects/7')
    // 案号、阶段、受理机构、案由都在页头或右栏事实里
    expect(screen.getAllByText('一审').length).toBeGreaterThan(0)
    expect(screen.getAllByText('（2025）粤0605民初1234号').length).toBeGreaterThan(0) // privacy-allow 虚构案号
    expect(screen.getAllByText('佛山市南海区人民法院').length).toBeGreaterThan(0)
  })

  it('非法 id 直接重定向回项目列表，不发案件请求', async () => {
    setupUi('/cases/abc')
    expect(await screen.findByText('projects-list')).toBeTruthy()
    expect(api.getCaseDetail).not.toHaveBeenCalled()
  })

  it('案件加载失败：错误文案 + 重试 + 返回列表', async () => {
    api.getCaseDetail.mockRejectedValue(new Error('案件不存在'))
    setupUi()
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByText('返回列表')).toBeTruthy()
  })

  it('进入独立页把助手上下文绑到本案（origin=case），离开后解除', async () => {
    const { unmount } = setupUi()
    await waitFor(() => expect(copilot.context).not.toBeNull())
    expect(copilot.context).toMatchObject({ origin: 'case', refId: 11, title: '某银行诉某公司金融借款合同纠纷' })
    expect(copilot.pageHint).toContain('case_id=11')
    unmount()
    await waitFor(() => expect(copilot.context).toBeNull())
  })
})

describe('CaseDetailPage 概览与页签', () => {
  it('旧深链 ?tab=logs 与脏值 ?tab=bogus 均回落概览，同时可见日志与就绪度', async () => {
    const first = setupUi('/projects/7/cases/11?tab=logs')
    expect(await screen.findAllByText('收到法院送达的开庭传票')).toBeTruthy()
    expect(await screen.findByText('案件就绪度')).toBeTruthy()
    first.unmount()
    setupUi('/projects/7/cases/11?tab=bogus')
    expect(await screen.findAllByText('案件就绪度')).toBeTruthy()
  })

  it('规范地址收口：/cases/11（有合同 7）自动 replace 到 /projects/7/cases/11；错误项目 id 也收口', async () => {
    const first = setupUi('/cases/11')
    expect(await screen.findAllByText('案件就绪度')).toBeTruthy()
    // 导航后 URL 变成嵌套路径（MemoryRouter 不改 window.location，用项目链接断言）
    expect(first.getByRole('link', { name: /某银行与某公司金融借款合同纠纷诉讼委托合同/ }).getAttribute('href')).toBe('/projects/7')
    first.unmount()
    setupUi('/projects/999/cases/11')
    expect(await screen.findAllByText('案件就绪度')).toBeTruthy()
  })

  it('孤案（contract_id 为空）留在 /cases/:id，不强制嵌套', async () => {
    api.getCaseDetail.mockResolvedValue(makeCase({ id: 296, contract_id: null, name: '孤案' }))
    setupUi('/cases/296')
    expect(await screen.findByRole('heading', { level: 1, name: '孤案' })).toBeTruthy()
    // 孤案没有所属项目：面包屑显示「无所属项目」，没有项目链接
    expect(screen.getByText('无所属项目')).toBeTruthy()
    expect(screen.queryByRole('link', { name: /回到项目/ })).toBeNull()
  })

  it('默认展示概览工作台：就绪度 / 材料齐备度 / 卷宗文件夹 / 日志 / 基本信息 / 案号 / 当事人 / 律师都在，不含利冲与假 Agent 面板，页签条有四个页签', async () => {
    setupUi()
    expect(await screen.findByText('案件就绪度')).toBeTruthy()
    expect(screen.getByText('材料齐备度')).toBeTruthy()
    expect(await screen.findByText('卷宗文件夹')).toBeTruthy()
    expect(screen.getAllByText('收到法院送达的开庭传票').length).toBeGreaterThan(0)
    expect(screen.queryByText('利益冲突预检')).toBeNull()
    expect(screen.queryByTestId('case-agent-panel')).toBeNull()
    expect(screen.getByText('基本信息')).toBeTruthy()
    expect(screen.getByText(/案号 · 1/)).toBeTruthy()
    expect(screen.getAllByText(/当事人 · 2/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/办案律师 · 1/).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('tab').map((el) => el.textContent)).toEqual([
      '概览',
      '证据',
      '回传核对',
      '文书模板',
    ])
    // 页头「问 Bot」走全局真实 Bot（携带本案上下文）
    fireEvent.click(screen.getByRole('button', { name: /问 Bot/ }))
    expect(copilot.openCopilot).toHaveBeenCalledWith({
      origin: 'case',
      refId: 11,
      title: '某银行诉某公司金融借款合同纠纷',
    })
  })

  it('就绪度卡展示校验项与「有缺口 / 就绪」徽标；材料齐备度卡展示槽位状态', async () => {
    setupUi()
    expect(await screen.findByText('有缺口')).toBeTruthy()
    expect(screen.getByText(/起诉条件 · 1 项未通过（已过 1\/2）/)).toBeTruthy()
    expect(screen.getByText('管辖条件')).toBeTruthy()
    expect(await screen.findByText('缺 1 项')).toBeTruthy()
    expect(screen.getByText('齐全')).toBeTruthy()
    expect(screen.getByText('缺件')).toBeTruthy()
  })

  it('概览直接展示日志与卷宗；「证据」「回传核对」「文书模板」各自挂对应面板', async () => {
    setupUi()
    await screen.findByText('案件就绪度')

    expect(await screen.findAllByText('收到法院送达的开庭传票')).toBeTruthy()
    expect(screen.getByTitle('编辑这条日志')).toBeTruthy()
    expect(await screen.findByText('起诉状.pdf')).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: '证据' }))
    expect(await screen.findByTestId('evidence-panel')).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: '回传核对' }))
    expect(await screen.findByTestId('verify-card')).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: '文书模板' }))
    expect(await screen.findByText('案件文书模板 · 0')).toBeTruthy()
  })

  it('「＋ 记日志」展开 QuickCapture，Esc/收起后消失', async () => {
    setupUi()
    await screen.findByText('案件就绪度')
    expect(screen.queryByTestId('quick-capture')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /记日志/ }))
    expect(screen.getByTestId('quick-capture')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    expect(screen.queryByTestId('quick-capture')).toBeNull()
  })

  it('在概览页直接点卷宗文件，在右栏文档栏打开 OnlyOffice（kind=case 通道，URL 落 /cases/11）', async () => {
    setupUi()
    await screen.findByText('案件就绪度')
    fireEvent.click(await screen.findByText('起诉状.pdf'))
    const office = await screen.findByTestId('office-view')
    expect(office.getAttribute('data-mode')).toBe('view')
    expect(office.getAttribute('data-url')).toContain('/api/v1/cases/11/folder-file')
  })
})

describe('CaseDetailPage 右栏与同项目导航', () => {
  it('概览页右栏精简去重（不重复展示案件事实/办案律师），切到「证据」等其他页签后右栏完整展示当事人、办案律师与同项目其他案件', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const siblingLinks = screen.getAllByRole('link', { name: /二审案/ })
    expect(siblingLinks.length).toBeGreaterThan(0)
    expect(siblingLinks[0]!.getAttribute('href')).toBe('/projects/7/cases/12')
    // 概览页右栏不重复渲染「案件事实」（基本信息卡已有）
    expect(screen.queryByText('案件事实')).toBeNull()

    // 切到「证据」页签后，右栏恢复完整速查（当事人 / 办案律师 / 案件事实）
    fireEvent.click(screen.getByRole('tab', { name: '证据' }))
    expect(await screen.findByText('办案律师')).toBeTruthy()
    expect(screen.getByText('案件事实')).toBeTruthy()
    expect(screen.getAllByText('某银行').length).toBeGreaterThan(0)
    expect(screen.getAllByText('我方').length).toBeGreaterThan(0)
    expect(screen.getAllByText('对方').length).toBeGreaterThan(0)
  })

  it('右栏期限行的状态图形带 role=img + 中文 aria-label；空态给「＋ 新增期限」按钮', async () => {
    const pad = (n: number) => String(n).padStart(2, '0')
    const d = new Date()
    d.setDate(d.getDate() + 3)
    const threeDaysLater = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    api.listRemindersByCase.mockResolvedValue([
      {
        id: 90,
        case: 11,
        reminder_type: 'hearing',
        reminder_type_label: '开庭',
        content: '开庭审理',
        due_at: threeDaysLater + 'T09:00:00+08:00',
        is_completed: false,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      } as never,
    ])
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    expect(await screen.findByRole('img', { name: '3 天后' })).toBeTruthy()
  })

  it('期限空态（无任何提醒）带「＋ 新增期限」入口，点开新增期限弹窗；页头不渲染期限 chip', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    expect(await screen.findByText('暂无期限')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /到期/ })).toBeNull()
    expect(screen.queryByRole('button', { name: '＋ 新增' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '＋ 新增期限' }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
  })

  it('页头「最近期限」chip：3 天内给 3 天后到期 + aria-label 拼全名/日期/剩余天数，点击滚到右栏期限节', async () => {
    const pad = (n: number) => String(n).padStart(2, '0')
    const d = new Date()
    d.setDate(d.getDate() + 3)
    const threeDaysLater = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    api.listRemindersByCase.mockResolvedValue([
      {
        id: 91,
        case: 11,
        reminder_type: 'hearing',
        reminder_type_label: '开庭',
        content: '开庭审理',
        due_at: threeDaysLater + 'T09:00:00+08:00',
        is_completed: false,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      } as never,
    ])
    const scrollSpy = vi.fn()
    Element.prototype.scrollIntoView = scrollSpy
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const chip = await screen.findByRole('button', { name: `开庭审理，${threeDaysLater}，3 天后` })
    expect(chip.textContent).toBe('3 天后到期：开庭审理')
    expect(document.getElementById('rail-deadlines')).toBeTruthy()
    fireEvent.click(chip)
    expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
  })

  it('页头 ⋯ 菜单按「本次案件 / 项目」分组（分隔线 + 分组标题），办理保持描边次按钮、生成文书是唯一 dark 主按钮', async () => {
    setupUi()
    await screen.findByRole('heading', { level: 1 })
    const header = screen.getByRole('heading', { level: 1 }).closest('header')!
    // 主次：办理是描边次按钮，生成文书是 dark 主按钮，header 里 bg-foreground 实底只此一个
    const handle = within(header).getByRole('button', { name: '办理' })
    expect(handle.className).not.toContain('bg-foreground')
    const draft = within(header).getByRole('button', { name: '＋ 生成文书' })
    expect(draft.className).toContain('bg-foreground')
    expect(
      within(header)
        .getAllByRole('button')
        .filter((b) => b.className.includes('bg-foreground')),
    ).toHaveLength(1)

    fireEvent.pointerDown(within(header).getByRole('button', { name: '更多案件操作' }), {
      button: 0,
      ctrlKey: false,
      pointerType: 'mouse',
    })
    const menu = await screen.findByRole('menu')
    expect(within(menu).getAllByRole('menuitem').map((n) => n.textContent)).toEqual([
      '关联前序案件',
      '二审 · 二审案',
      '回到项目',
      '编辑项目',
    ])
    expect(within(menu).getAllByRole('separator')).toHaveLength(1)
    expect(within(menu).getByText('本次案件')).toBeTruthy()
    expect(within(menu).getByText('同项目其他案件')).toBeTruthy()
    expect(within(menu).getByText('项目')).toBeTruthy()
  })
})
