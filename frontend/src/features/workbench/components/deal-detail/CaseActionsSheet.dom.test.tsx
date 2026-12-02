// @vitest-environment jsdom
/**
 * 「办理」抽屉：**一个入口、两个互斥的作用域**。
 *
 * 钉住五条（都是这次改动的判据）：
 * 1. 从**案件卡**打开 → 只摆本案级（立案 / 同步案号 / 担保 / 所函用印）；
 *    「在律所 OA 建卷」「结案归档」「申请开票」是合同级的一次性动作，**一个都不许出现**
 *    （摆出来读起来就是「二审还要再建一次卷、再开一次票」）。
 * 2. 本案级不叠「建议下一步」卡：只剩一件一次性动作，一条里程碑就够。
 * 3. 从**页头**打开（`caseId=null`）→ 只有项目级：OA 建卷 / 开票 / 归档，没有立案。
 * 4. 「按需办理」默认折叠——低频动作不占常驻空间，展开后仍然全都在。
 * 5. 归档清单本体在工作台，抽屉里只留进度与「确认归档」（明细不在这里）。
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
  openStampInOA: vi.fn(),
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
  api.getGuaranteeInfo.mockResolvedValue({
    case_id: 488, case_name: '某案', court_name: '佛山市顺德区人民法院', cause_of_action: null,
    preserve_amount: null, preserve_category: '诉前保全', has_case_number: false,
    has_court_credential: true, our_party_is_plaintiff_side: true,
    insurance_company_name: '阳光财险', insurance_company_options: ['阳光财险'],
  })
  api.listOaFilingConfigs.mockResolvedValue([{ id: 'OA1', oa_system_name: '金诚同达OA', has_credential: true }])  // privacy-allow OA 对接名
  api.getArchiveChecklist.mockResolvedValue(checklist())
})

describe('本案级（从案件卡打开）', () => {
  it('只摆本案级：案件抽屉里没有「在律所 OA 建卷」「结案归档」「申请开票」', async () => {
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
    // 卡片上没有的那几件：担保 + 所函与用印（立案那一行留着当「为什么点不了」的诊断位）
    expect(await screen.findByText('到法院办理（一审）')).toBeTruthy()
    expect(screen.getByText('一张网立案')).toBeTruthy()
    expect(screen.getAllByText('申请担保').length).toBeGreaterThan(0)
    expect(screen.getByText('本案文书与用印（一审）')).toBeTruthy()
    expect(screen.getByText('生成所函')).toBeTruthy()
    expect(screen.getAllByText('申请所函盖章').length).toBeGreaterThan(0)

    // 合同级的一次性动作一件都不许出现（不是置灰，是不出现）
    expect(screen.queryByText('在律所 OA 建卷')).toBeNull()
    expect(screen.queryByText('结案归档')).toBeNull()
    expect(screen.queryByText('申请开票')).toBeNull()
    expect(screen.queryByText('OA 立案')).toBeNull()
    expect(screen.queryByText('建议下一步')).toBeNull()
    // 也不该顺手去读归档清单 / OA 配置——它们只服务于项目级
    expect(api.getArchiveChecklist).not.toHaveBeenCalled()
    expect(api.listOaFilingConfigs).not.toHaveBeenCalled()
    // 只是打开看一看，不能自己发提交
    expect(api.startFiling).not.toHaveBeenCalled()
    expect(api.startGuarantee).not.toHaveBeenCalled()
    expect(api.startOaFiling).not.toHaveBeenCalled()
  })

  it('立案 / 同步案号不在抽屉里重复一遍（它们在案件卡上）', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)
    await screen.findByText('到法院办理（一审）')

    expect(screen.queryByRole('button', { name: '同步案号' })).toBeNull()
    expect(screen.queryByText(/立案提交到法院后才有案号/)).toBeNull()
    // 「顺序只是建议……」那段也不该再出现
    expect(screen.queryByText(/顺序只是建议/)).toBeNull()
  })

  it('缺法院账号：立案行说清原因，按钮点不动', async () => {
    api.getFilingInfo.mockResolvedValue({ ...FILING, has_court_credential: false })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={488} caseLabel="一审" litigation onChanged={vi.fn()} />)

    expect(await screen.findByText('缺这个法院的一张网账号：先在后台「账号凭证」配好再立案')).toBeTruthy()
    expect((screen.getByRole('button', { name: '开始立案' }) as HTMLButtonElement).disabled).toBe(true)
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
    expect(screen.queryByText('到法院立案（一张网）')).toBeNull()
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

  it('按需办理展开：OA 建卷 / 导入案号 / 开票 / OA 归档页都在，没有所函与担保', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')

    expect(screen.queryByRole('button', { name: '打开 OA 开票' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /按需办理/ }))

    expect(await screen.findByText('申请开票')).toBeTruthy()
    expect(screen.getByText('OA 立案')).toBeTruthy()
    expect(screen.getByText('打开 OA 归档页')).toBeTruthy()
    expect(screen.getByText('OA 里已经建好卷了？导入案号')).toBeTruthy()
    // 本案级的两组不进项目抽屉
    expect(screen.queryByText('生成所函')).toBeNull()
    expect(screen.queryByText('申请担保')).toBeNull()
  })

  it('非诉 / 顾问项目：里程碑里没有「到法院立案」', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation={false} oaCaseNumber="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')

    expect(screen.getAllByText('在律所 OA 建卷').length).toBeGreaterThan(0)
    expect(screen.getAllByText('结案归档').length).toBeGreaterThan(0)
    expect(screen.queryByText('到法院立案（一张网）')).toBeNull()
    expect(api.getFilingInfo).not.toHaveBeenCalled()
  })

  it('必填案卷没齐时，「确认归档」禁用；工作台入口始终可点', async () => {
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')

    expect((await screen.findAllByText(/缺 1 项必填/)).length).toBeGreaterThan(0)
    expect((screen.getByRole('button', { name: '确认归档' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByRole('button', { name: /归档工作台/ })).toBeTruthy()
  })

  it('合同有律所ID（oaUrl 带 keyid）：开票与归档页都走本机直开，不打服务端', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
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
    expect(openSpy).toHaveBeenCalledWith(
      expect.stringContaining(`FapiaoRequestReg.aspx?ProjectID=${GUID}`),
      '_blank',
      'noopener,noreferrer',
    )
    expect(api.openInvoiceInOA).not.toHaveBeenCalled()

    // OA 归档页也是直开（同一份 oaUrl）
    fireEvent.click(screen.getByRole('button', { name: '打开 OA' }))
    expect(openSpy).toHaveBeenCalledWith(expect.stringContaining(`keyid=${GUID}`), '_blank', 'noopener,noreferrer')
    expect(api.openArchiveInOA).not.toHaveBeenCalled()
    openSpy.mockRestore()
  })

  it('合同没有律所ID：退回服务端链路（而不是留个点不动的按钮）', async () => {
    api.openInvoiceInOA.mockResolvedValue({ success: true, message: '浏览器已打开，请查看' })
    api.openArchiveInOA.mockResolvedValue({ success: true, message: '浏览器已打开，请查看' })
    wrap(<CaseActionsSheet open onClose={vi.fn()} contractId={448} caseId={null} litigation oaCaseNumber="" oaUrl="" onChanged={vi.fn()} />)
    await screen.findByText('建议下一步')
    fireEvent.click(screen.getByRole('button', { name: /按需办理/ }))

    // 两个降级按钮都叫「服务端打开」：第一个是开票、第二个是归档页
    const fallbacks = await screen.findAllByRole('button', { name: '服务端打开' })
    expect(fallbacks).toHaveLength(2)
    fireEvent.click(fallbacks[0]!)
    await waitFor(() => expect(api.openInvoiceInOA).toHaveBeenCalledWith(448))
    expect(screen.getByText(/合同上没有律所ID/)).toBeTruthy()
  })

  it('只有律所ID、没有 oaUrl 的老合同：照样本机直开（这是新增契约字段换来的）', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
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
    expect(openSpy).toHaveBeenCalledWith(
      expect.stringContaining(`FapiaoRequestReg.aspx?ProjectID=${GUID}`),
      '_blank',
      'noopener,noreferrer',
    )
    expect(api.openInvoiceInOA).not.toHaveBeenCalled()
    openSpy.mockRestore()
  })
})
