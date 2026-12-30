// @vitest-environment jsdom
/**
 * 「办理」抽屉：**一个入口、两个互斥的作用域**。
 *
 * 钉住六条（都是这几轮改动的判据）：
 * 1. 从**案件卡**打开 → 只摆本案级（一张网立案 / 申请担保 / 同步一张网案号 / 所函用印）；
 *    「在律所 OA 建卷」「结案归档」「申请开票」「同步 OA 案号」是合同级的，**一个都不许出现**
 *    （摆出来读起来就是「二审还要再建一次卷、再开一次票」）。
 * 2. 两个案号来源各说各的：本案级叫「同步一张网案号」，项目级叫「同步 OA 案号」。
 * 3. 立案与同步案号**不在案件卡上**重复出现（卡片只留「办理」一个入口）。
 * 4. 申请担保走弹窗：询价（发起 / 绑定历史 / 选用报价）+ 被申请人 + 保险公司，最后提交。
 * 5. 从**页头**打开（`caseId=null`）→ 只有项目级，没有立案。
 * 6. 「按需办理」默认折叠；归档清单本体在工作台，抽屉里只留进度与「确认归档」。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getFilingInfo: vi.fn(),
  getGuaranteeInfo: vi.fn(),
  listOaFilingConfigs: vi.fn(),
  getArchiveChecklist: vi.fn(),
  startFiling: vi.fn(),
  startGuarantee: vi.fn(),
  startOaFiling: vi.fn(),
  confirmArchive: vi.fn(),
  getFilingSession: vi.fn(),
  getGuaranteeSession: vi.fn(),
  getOaFilingSession: vi.fn(),
  openInvoiceInOA: vi.fn(),
  startInvoiceTakeover: vi.fn(),
  openStampInOA: vi.fn(),
  // 询价三件（发起 / 绑定历史 / 重试）
  ensureGuaranteeQuote: vi.fn(),
  bindGuaranteeQuote: vi.fn(),
  retryGuaranteeQuote: vi.fn(),
  // 归档工作台里的动作（抽屉不展开时不该被调用）
  generateArchiveFolder: vi.fn(),
  syncCaseMaterials: vi.fn(),
  scaleArchiveToA4: vi.fn(),
  toggleCompactArchive: vi.fn(),
  uploadArchiveItem: vi.fn(),
  deleteArchiveMaterial: vi.fn(),
  reorderArchiveMaterials: vi.fn(),
  moveArchiveMaterial: vi.fn(),
  clearAllArchiveMaterials: vi.fn(),
  learnArchiveRules: vi.fn(),
  openArchiveInOA: vi.fn(),
  startArchiveTakeover: vi.fn(),
  startStampTakeover: vi.fn(),
  getArchiveTemplatePreview: vi.fn(),
  saveArchiveOverrides: vi.fn(),
  deleteArchiveOverrides: vi.fn(),
  getArchiveOverrides: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
const takeoverMock = vi.hoisted(() => ({ BrowserTakeoverDialog: vi.fn() }))
vi.mock('@/features/browser-takeover', async () => {
  const React = await import('react')
  return {
    BrowserTakeoverDialog: (props: { open: boolean; sessionId?: string | null }) => {
      takeoverMock.BrowserTakeoverDialog(props)
      return props.open ? React.createElement('div', { 'data-testid': 'takeover-dialog' }) : null
    },
  }
})

import { CaseActionsSheet } from './CaseActionsSheet'

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const FILING = {
  case_id: 488,
  case_name: '某案',
  court_name: '佛山市顺德区人民法院',
  cause_of_action: '买卖合同纠纷',
  target_amount: '1000.00',
  our_party_is_plaintiff_side: true,
  has_court_credential: true,
  has_http_plugin: true,
  plugin_available: true,
  suggested_filing_type: 'civil',
  default_filing_engine: 'api',
}

/** 担保信息：已绑过一次成功的询价（两家报价，平安最低=推荐），一个被申请人 */
const GUARANTEE = {
  case_id: 488,
  case_name: '某案',
  court_name: '佛山市顺德区人民法院',
  cause_of_action: '买卖合同纠纷',
  preserve_amount: '1000000.00',
  preserve_category: '诉前保全',
  has_case_number: false,
  has_court_credential: true,
  our_party_is_plaintiff_side: true,
  insurance_company_name: '阳光财产保险股份有限公司',
  insurance_company_options: ['阳光财产保险股份有限公司', '中国平安财产保险股份有限公司'],
  consultant_code: '',
  quote_context: {
    binding_id: 1,
    quote_id: 9,
    status: 'success',
    error_message: '',
    preserve_amount_snapshot: '1000000.00',
    recommended_company: '中国平安财产保险股份有限公司',
    can_retry: false,
    created_at: null,
    finished_at: null,
    success_count: 2,
    failed_count: 0,
    total_companies: 2,
    items: [
      { id: 1, company_name: '中国平安财产保险股份有限公司', premium: '500', min_amount: '500', max_amount: '800', max_apply_amount: '100000000', status: 'success', error_message: '', is_recommended: true },
      { id: 2, company_name: '阳光财产保险股份有限公司', premium: '600', min_amount: '600', max_amount: '900', max_apply_amount: '100000000', status: 'success', error_message: '', is_recommended: false },
    ],
  },
  reusable_quotes: [
    { quote_id: 9, status: 'success', success_count: 2, total_companies: 2, created_at: null, created_at_display: '2026-11-01 10:00', preserve_amount: '1000000', is_bound: true },
  ],
  respondent_options: [
    { party_id: 11, name: '乙公司', legal_status: 'defendant', legal_status_display: '被告', is_our_client: false },
  ],
  plugin_available: true,
}

/** 清单：2 项里 1 项必填未完成 → 不能归档 */
function checklist(over: Record<string, unknown> = {}) {
  return {
    archive_category: 'litigation',
    archive_category_label: '诉讼/仲裁',
    compact_archive: false,
    items: [
      { code: 'lt_1', name: '案卷封面', required: true, completed: true, template: 'case_cover', auto_detect: null, source: 'template', material_ids: [], materials: [], has_case_material: false },
      { code: 'lt_9', name: '起诉状', required: true, completed: false, template: null, auto_detect: null, source: 'case', material_ids: [], materials: [], has_case_material: true },
    ],
    completed_count: 1,
    total_count: 2,
    required_completed_count: 1,
    required_total_count: 2,
    completion_percentage: 50,
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getFilingInfo.mockResolvedValue(FILING)
  api.getGuaranteeInfo.mockResolvedValue(GUARANTEE)
  api.listOaFilingConfigs.mockResolvedValue([{ id: 'OA1', oa_system_name: '金诚同达OA', has_credential: true }])  // privacy-allow OA 对接名
  api.getArchiveChecklist.mockResolvedValue(checklist())
})

describe('本案级（从案件卡打开）', () => {
  it('只摆本案级：案件抽屉里没有「在律所 OA 建卷」「结案归档」「申请开票」「同步 OA 案号」', async () => {
    wrap(
      <CaseActionsSheet
        open
        onClose={vi.fn()}
        contractId={448}
        contractName="某市饲料公司诉乙某合同纠纷一案"
        caseId={488}
        caseLabel="一审"
        litigation
        oaCaseNumber=""
        onChanged={vi.fn()}
      />,
    )

    expect(await screen.findByText('办理')).toBeTruthy()
    // 两组合起来就是本案的全部动作
    expect(await screen.findByText('到法院办理（一审）')).toBeTruthy()
    expect(screen.getByText('一张网立案')).toBeTruthy()
    expect(screen.getAllByText('申请担保').length).toBeGreaterThan(0)
    expect(screen.getAllByText('同步一张网案号').length).toBeGreaterThan(0)
    expect(screen.getByText('本案文书与用印（一审）')).toBeTruthy()
    expect(screen.getByText('生成所函')).toBeTruthy()
    expect(screen.getAllByText('申请所函盖章').length).toBeGreaterThan(0)

    // 合同级的一次性动作一件都不许出现（不是置灰，是不出现）
    expect(screen.queryByText('在律所 OA 建卷')).toBeNull()
    expect(screen.queryByText('结案归档')).toBeNull()
    expect(screen.queryByText('申请开票')).toBeNull()
    expect(screen.queryByText('OA 立案')).toBeNull()
    expect(screen.queryByText('同步 OA 案号')).toBeNull()
    expect(screen.queryByText('建议下一步')).toBeNull()
    // 也不该顺手去读归档清单 / OA 配置——它们只服务于项目级
    expect(api.getArchiveChecklist).not.toHaveBeenCalled()
    expect(api.listOaFilingConfigs).not.toHaveBeenCalled()
    // 只是打开看一看，不能自己发提交
    expect(api.startFiling).not.toHaveBeenCalled()
    expect(api.startGuarantee).not.toHaveBeenCalled()
    expect(api.ensureGuaranteeQuote).not.toHaveBeenCalled()
    expect(api.startOaFiling).not.toHaveBeenCalled()
  })

  it('申请所函盖章走无头预填 + 接管弹窗（startStampTakeover(caseId)）', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    api.startStampTakeover.mockResolvedValue({
      session_id: 'stamp-1',
      status: 'running',
      url: 'https://ims.jtn.com/projdoc/officedocreg.aspx?&FirstModel=PROJECT&SecondModel=PROJECT005',
    })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)
    await screen.findByText('到法院办理（一审）')

    fireEvent.click(await screen.findByRole('button', { name: '打开用印页' }))
    await waitFor(() => expect(api.startStampTakeover).toHaveBeenCalledWith(488))
    await waitFor(() => expect(takeoverMock.BrowserTakeoverDialog).toHaveBeenCalled())
    expect(takeoverMock.BrowserTakeoverDialog.mock.calls.at(-1)?.[0]).toMatchObject({
      open: true,
      sessionId: 'stamp-1',
    })
    expect(openSpy).not.toHaveBeenCalled()
    openSpy.mockRestore()
  })

  it('两个案号来源各说各的：本案级只有「同步一张网案号」', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)
    await screen.findByText('到法院办理（一审）')

    // 按钮上就写全称：截图 / tooltip 里脱离上下文也不会有歧义
    expect(screen.getByRole('button', { name: '同步一张网案号' })).toBeTruthy()
    // 旧的两段解释文案不再出现
    expect(screen.queryByText(/立案提交到法院后才有案号/)).toBeNull()
    expect(screen.queryByText(/顺序只是建议/)).toBeNull()
  })

  it('缺法院账号：按钮点不动，原因只在悬浮提示里（行内不写黄字）', async () => {
    api.getFilingInfo.mockResolvedValue({ ...FILING, has_court_credential: false })
    api.getGuaranteeInfo.mockResolvedValue({ ...GUARANTEE, has_court_credential: false })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)
    await screen.findByText('到法院办理（一审）')

    const filingBtn = screen.getByRole('button', { name: '开始立案' }) as HTMLButtonElement
    const guaranteeBtn = await screen.findByRole('button', { name: '申请担保' })
    await waitFor(() => expect((guaranteeBtn as HTMLButtonElement).disabled).toBe(true))
    expect(filingBtn.disabled).toBe(true)
    // 原因挂在外层 span 的 title 上（禁用的 button 自己不吃 hover，也不显示 title）
    expect(filingBtn.closest('span')?.getAttribute('title')).toMatch(/缺这个法院的一张网账号/)
    expect(guaranteeBtn.closest('span')?.getAttribute('title')).toMatch(/缺这个法院的一张网账号/)
    // 行内没有那段黄字
    expect(screen.queryByText(/先去后台「账号凭证」配一条/)).toBeNull()
  })

  it('询价与担保都在行内（没有弹窗）：报价来自接口、可选用，提交时带上选定公司', async () => {
    api.startGuarantee.mockResolvedValue({ success: true, message: '已提交', session_id: null, status: 'in_progress' })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)
    await screen.findByText('到法院办理（一审）')

    // 询价行在担保行上面，报价表直接摊在行内（不是弹窗）
    expect(await screen.findByText('财产保全询价')).toBeTruthy()
    expect(screen.getAllByText(/已获取报价 2\/2/).length).toBeGreaterThan(0)
    expect(screen.getByRole('list')).toBeTruthy()
    expect(screen.getByRole('button', { name: '发起询价' })).toBeTruthy()
    expect(screen.getByLabelText('同保全金额历史询价记录')).toBeTruthy()
    expect(screen.getByRole('button', { name: '绑定' })).toBeTruthy()
    // 用印那条慢备选、生成所函的 meta、同步案号那句解释、底部说明都下线了
    expect(screen.queryByText(/用服务端自动搜案/)).toBeNull()
    expect(screen.queryByText(/本机直开用印登记页/)).toBeNull()
    expect(screen.queryByText(/点下去都是真的提交/)).toBeNull()
    expect(screen.queryByText(/套模板生成 docx/)).toBeNull()
    expect(screen.queryByText(/从一张网回填本案的案号与审判组织成员/)).toBeNull()
    // 担保行的 meta 只留「类别 · 保全金额」，公司名在下拉里，不重复进 meta
    expect(screen.queryByText(/未维护保全金额/)).toBeNull()

    // 默认选中后端给的阳光，改用推荐（平安）那家
    expect(screen.getAllByRole('button', { name: '已选用' }).length).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: '选用' }))
    expect(screen.getByRole('button', { name: '已选用' })).toBeTruthy()

    // 提交：带上选定的公司；被申请人只有一个 → 不传（后端语义「不传即全选」）
    fireEvent.click(screen.getByRole('button', { name: '申请担保' }))
    await waitFor(() =>
      expect(api.startGuarantee).toHaveBeenCalledWith({
        caseId: 488,
        insuranceCompanyName: '中国平安财产保险股份有限公司',
        consultantCode: '',
        selectedRespondentIds: null,
      }),
    )
  })

  it('没有保全金额：两个按钮都禁用，原因只在悬浮提示里', async () => {
    api.getGuaranteeInfo.mockResolvedValue({
      ...GUARANTEE,
      preserve_amount: null,
      quote_context: null,
      reusable_quotes: [],
    })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)

    expect(await screen.findByText('财产保全询价')).toBeTruthy()
    const quoteBtn = screen.getByRole('button', { name: '发起询价' })
    const submitBtn = screen.getByRole('button', { name: '申请担保' })
    await waitFor(() => expect((quoteBtn as HTMLButtonElement).disabled).toBe(true))
    expect((submitBtn as HTMLButtonElement).disabled).toBe(true)
    expect(quoteBtn.closest('span')?.getAttribute('title')).toMatch(/保全金额（preservation_amount）/)
    expect(submitBtn.closest('span')?.getAttribute('title')).toMatch(/保全金额（preservation_amount）/)
    // 行内不写这段原因（只留 tooltip）
    expect(screen.queryByText(/保全金额（preservation_amount）/)).toBeNull()
  })
})

describe('项目级（从页头打开）', () => {
  it('未建卷：下一步就是建卷，里程碑按「建卷 → 归档」排；没有立案', async () => {
    wrap(
      <CaseActionsSheet
        open
        onClose={vi.fn()}
        contractId={448}
        contractName="某市饲料公司诉乙某合同纠纷一案"
        caseId={null}
        litigation
        oaCaseNumber=""
        onChanged={vi.fn()}
      />,
    )

    expect(await screen.findByText('建议下一步')).toBeTruthy()
    // 「提交 OA」出现两处：建议下一步卡 + 里程碑行（每行都能自己动手，这是刻意的）
    expect(screen.getAllByRole('button', { name: '提交 OA' }).length).toBeGreaterThan(1)
    // 「在律所 OA 建卷」「结案归档」各出现两次：下一步卡/摘要卡 + 里程碑行，这是刻意的
    expect(screen.getAllByText('在律所 OA 建卷').length).toBeGreaterThan(1)
    expect(screen.getAllByText('结案归档').length).toBeGreaterThan(1)
    // 页头没有具体案件 → 不出立案（法院侧动作只从案件卡进）
    expect(screen.queryByText('一张网立案')).toBeNull()
    expect(screen.queryByText('同步一张网案号')).toBeNull()
    expect(api.getFilingInfo).not.toHaveBeenCalled()
    // 归档摘要：抽屉里只留进度，清单本体不在
    expect((await screen.findAllByText(/缺 1 项必填/)).length).toBeGreaterThan(0)
    expect(screen.queryByText('生成归档文件夹')).toBeNull()
    expect(api.getArchiveChecklist).toHaveBeenCalledWith(448)
    expect(api.confirmArchive).not.toHaveBeenCalled()
  })

  it('已建卷 + 清单没齐：没有待办时不硬推下一步', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="OA-2026-0412" onChanged={vi.fn()} />)

    expect(await screen.findByText('卷号 OA-2026-0412')).toBeTruthy()
    expect(screen.getByText('没有待办')).toBeTruthy()
  })

  it('按需办理展开：OA 建卷 / 同步 OA 案号 / 开票 / OA 归档页都在，没有所函与担保', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')

    expect(screen.queryByRole('button', { name: '打开 OA 开票' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /按需办理/ }))

    expect(await screen.findByText('申请开票')).toBeTruthy()
    expect(screen.getByText('OA 立案')).toBeTruthy()
    expect(screen.getByText('打开 OA 归档页')).toBeTruthy()
    // 项目级也有自己的「同步案号」，但写的是 OA 那一边
    expect(screen.getByRole('button', { name: '同步 OA 案号' })).toBeTruthy()
    expect(screen.queryByText('同步一张网案号')).toBeNull()
    // 本案级的两组不进项目抽屉
    expect(screen.queryByText('生成所函')).toBeNull()
    expect(screen.queryByText('申请担保')).toBeNull()
  })

  it('非诉 / 顾问项目：里程碑里没有「到法院立案」', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation={false} oaCaseNumber="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')

    expect(screen.getAllByText('在律所 OA 建卷').length).toBeGreaterThan(0)
    expect(screen.getAllByText('结案归档').length).toBeGreaterThan(0)
    expect(screen.queryByText('一张网立案')).toBeNull()
    expect(api.getFilingInfo).not.toHaveBeenCalled()
  })

  it('必填案卷没齐时，「确认归档」禁用；工作台入口始终可点', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')

    expect((await screen.findAllByText(/缺 1 项必填/)).length).toBeGreaterThan(0)
    expect((screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByRole('button', { name: /归档工作台/ })).toBeTruthy()
  })

  it('合同有律所ID（oaUrl 带 keyid）：开票与归档页都走服务端无头预填 + 接管弹窗', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    api.startInvoiceTakeover.mockResolvedValue({ session_id: 's1', status: 'running', url: 'https://ims.jtn.com/x' })
    api.startArchiveTakeover.mockResolvedValue({
      session_id: 's2',
      status: 'running',
      url: 'https://ims.jtn.com/projclose/projcloseapp.aspx?keyid=g1',
    })
    const GUID = 'e2871487-7f6f-4d31-9a9b-1c2d3e4f5a6b'
    wrap(
      <CaseActionsSheet
        open
        onClose={vi.fn()}
        contractId={448}
        caseId={null}
        litigation
        oaCaseNumber="OA-1"
        oaUrl={`https://ims.jtn.com/project/projectView.aspx?keyid=${GUID}&FirstModel=PROJECT&SecondModel=PROJECT002`}
        onChanged={vi.fn()}
      />,
    )
    await screen.findByText('卷号 OA-1')
    fireEvent.click(screen.getByRole('button', { name: /按需办理/ }))

    fireEvent.click(await screen.findByRole('button', { name: '打开 OA 开票' }))
    await waitFor(() => expect(api.startInvoiceTakeover).toHaveBeenCalledWith(448))
    await waitFor(() => expect(takeoverMock.BrowserTakeoverDialog).toHaveBeenCalled())

    // 归档页同样走无头预填 + 接管弹窗，不再本机 window.open
    takeoverMock.BrowserTakeoverDialog.mockClear()
    fireEvent.click(screen.getByRole('button', { name: '打开 OA' }))
    await waitFor(() => expect(api.startArchiveTakeover).toHaveBeenCalledWith(448))
    await waitFor(() => expect(takeoverMock.BrowserTakeoverDialog).toHaveBeenCalled())
    expect(takeoverMock.BrowserTakeoverDialog.mock.calls.at(-1)?.[0]).toMatchObject({
      open: true,
      sessionId: 's2',
    })
    expect(openSpy).not.toHaveBeenCalled()
    expect(api.openArchiveInOA).not.toHaveBeenCalled()
    openSpy.mockRestore()
  })

  it('合同没有律所ID：归档页同样走服务端接管链路（而不是留个点不动的按钮）', async () => {
    api.startInvoiceTakeover.mockResolvedValue({ session_id: 's1', status: 'running', url: 'https://ims.jtn.com/x' })
    api.startArchiveTakeover.mockResolvedValue({
      session_id: 's2',
      status: 'running',
      url: 'https://ims.jtn.com/projclose/projcloseapp.aspx',
    })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="" oaUrl="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')
    fireEvent.click(screen.getByRole('button', { name: /按需办理/ }))

    fireEvent.click(await screen.findByRole('button', { name: '打开 OA 开票' }))
    await waitFor(() => expect(api.startInvoiceTakeover).toHaveBeenCalledWith(448))
    expect(screen.getByText(/合同上没有律所ID/)).toBeTruthy()
    takeoverMock.BrowserTakeoverDialog.mockClear()
    fireEvent.click(screen.getByRole('button', { name: '打开 OA' }))
    await waitFor(() => expect(api.startArchiveTakeover).toHaveBeenCalledWith(448))
    await waitFor(() => expect(takeoverMock.BrowserTakeoverDialog).toHaveBeenCalled())
    expect(takeoverMock.BrowserTakeoverDialog.mock.calls.at(-1)?.[0]).toMatchObject({
      open: true,
      sessionId: 's2',
    })
  })

  it('只有律所ID、没有 oaUrl 的老合同：开票同样走服务端 prefill，不 window.open', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    api.startInvoiceTakeover.mockResolvedValue({ session_id: 's1', status: 'running', url: 'https://ims.jtn.com/x' })
    const GUID = '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d'
    wrap(
      <CaseActionsSheet
        open
        onClose={vi.fn()}
        contractId={448}
        caseId={null}
        litigation
        oaCaseNumber="OA-1"
        oaUrl=""
        oaGuid={GUID}
        onChanged={vi.fn()}
      />,
    )
    await screen.findByText('卷号 OA-1')
    fireEvent.click(screen.getByRole('button', { name: /按需办理/ }))

    fireEvent.click(await screen.findByRole('button', { name: '打开 OA 开票' }))
    await waitFor(() => expect(api.startInvoiceTakeover).toHaveBeenCalledWith(448))
    expect(openSpy).not.toHaveBeenCalled()
    openSpy.mockRestore()
  })
})
