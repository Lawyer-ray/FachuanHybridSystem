// @vitest-environment jsdom
/**
 * 案件概览「可写」卡片的交互测试：基本信息编辑、案号增删、当事人增删改地位。
 * 只验交互契约（发哪个接口、带什么字段、成功后回调 onChanged、失败给错误文案）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  updateCase: vi.fn(),
  createCaseNumber: vi.fn(),
  deleteCaseNumber: vi.fn(),
  createCaseParty: vi.fn(),
  updateCaseParty: vi.fn(),
  deleteCaseParty: vi.fn(),
  deleteCaseAssignment: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))
vi.mock('../party-picker/PartyPicker', () => ({
  PartyPicker: (p: {
    disabled?: boolean
    onPick: (hit: { id: number; name: string }) => void
    onAddFromCompany: () => void
    onCreateManual: () => void
  }) => (
    <div data-testid="party-picker">
      <button type="button" disabled={p.disabled} onClick={() => p.onPick({ id: 99, name: '新客户' })}>
        选客户
      </button>
      <button type="button" onClick={p.onAddFromCompany}>查企业</button>
      <button type="button" onClick={p.onCreateManual}>新建自然人</button>
    </div>
  ),
}))

import type { CaseListItem, ContractListItem } from '../../types'
import { BasicInfoCard } from './CaseBasicInfoCard'
import { CaseNumbersCard } from './CaseNumbersCard'
import { PartiesCard } from './CasePartiesCard'

function makeCase(over: Partial<CaseListItem> = {}): CaseListItem {
  return {
    id: 11,
    name: '某银行诉某公司金融借款合同纠纷', // privacy-allow 虚构案由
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
      {
        id: 1,
        case: 11,
        client: 1,
        legal_status: '原告',
        client_detail: { id: 1, name: '某银行', is_our_client: true, phone: null, address: null, id_number: null, legal_representative: null },
      },
      {
        id: 2,
        case: 11,
        client: 2,
        legal_status: '被告',
        client_detail: { id: 2, name: '某公司', is_our_client: false, phone: null, address: null, id_number: null, legal_representative: null },
      },
    ],
    assignments: [
      { id: 1, case: 11, lawyer: 9, lawyer_detail: { id: 9, username: 'hs', real_name: '黄某', phone: '138' } },
    ],
    logs: [],
    case_numbers: [{ id: 5, number: '（2025）粤0605民初1234号', remarks: '一审', created_at: '2025-04-02T00:00:00Z' }], // privacy-allow 虚构案号
    supervising_authorities: [],
    chats: [],
    contacts: [],
    ...over,
  }
}

function makeContract(over: Partial<ContractListItem> = {}): ContractListItem {
  return {
    id: 7,
    name: '委托合同',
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
    representation_stages: ['一审', '二审'],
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

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('BasicInfoCard', () => {
  it('只读态展示事实行；点「编辑」进入表单，改名称后保存只发脏字段', async () => {
    const onChanged = vi.fn()
    api.updateCase.mockResolvedValue(makeCase({ name: '改名后' }))
    wrap(<BasicInfoCard raw={makeCase()} contract={makeContract()} caseId={11} onChanged={onChanged} />)
    expect(screen.getByText('基本信息')).toBeTruthy()
    expect(screen.getByText('一审')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    const nameInput = screen.getByLabelText('案件名称') as HTMLInputElement
    fireEvent.change(nameInput, { target: { value: '改名后' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(api.updateCase).toHaveBeenCalledWith(11, { name: '改名后' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('空名称提交给出错误、不发请求', () => {
    wrap(<BasicInfoCard raw={makeCase()} contract={makeContract()} caseId={11} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.change(screen.getByLabelText('案件名称'), { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    expect(screen.getByText('案件名称不能为空')).toBeTruthy()
    expect(api.updateCase).not.toHaveBeenCalled()
  })

  it('改状态为已结案发 status=closed；改阶段把中文标签转代码', async () => {
    api.updateCase.mockResolvedValue(makeCase())
    wrap(<BasicInfoCard raw={makeCase()} contract={makeContract()} caseId={11} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.change(screen.getByLabelText('案件状态'), { target: { value: 'closed' } })
    fireEvent.change(screen.getByLabelText('当前阶段'), { target: { value: '二审' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() =>
      expect(api.updateCase).toHaveBeenCalledWith(11, { status: 'closed', current_stage: 'second_trial' }),
    )
  })

  it('编辑态点「取消」回到只读，不发请求', () => {
    wrap(<BasicInfoCard raw={makeCase()} contract={makeContract()} caseId={11} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(api.updateCase).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: '编辑' })).toBeTruthy()
  })

  it('保存失败显示错误文案，停留在编辑态', async () => {
    api.updateCase.mockRejectedValue(new Error('当前阶段必须属于代理阶段集合'))
    wrap(<BasicInfoCard raw={makeCase()} contract={makeContract()} caseId={11} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '编辑' }))
    fireEvent.change(screen.getByLabelText('案件名称'), { target: { value: '新名' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    expect(await screen.findByText('当前阶段必须属于代理阶段集合')).toBeTruthy()
    expect(screen.getByLabelText('案件名称')).toBeTruthy()
  })

  it('没有事实行时给空态提示', () => {
    const empty = makeCase({
      case_numbers: [],
      supervising_authorities: [],
      start_date: '',
      cause_of_action: '',
      target_amount: null,
      preservation_amount: null,
      filing_number: null,
      current_stage: null,
      status: '',
    })
    wrap(<BasicInfoCard raw={empty} contract={null} caseId={11} onChanged={vi.fn()} />)
    expect(screen.getByText('还没有填写案件事实。')).toBeTruthy()
  })
})

describe('CaseNumbersCard', () => {
  it('列出案号并支持删除', async () => {
    const onChanged = vi.fn()
    api.deleteCaseNumber.mockResolvedValue(undefined)
    wrap(<CaseNumbersCard raw={makeCase()} caseId={11} onChanged={onChanged} />)
    expect(screen.getByText('（2025）粤0605民初1234号')).toBeTruthy() // privacy-allow 虚构案号
    expect(screen.getByText('案号 · 1')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    await waitFor(() => expect(api.deleteCaseNumber).toHaveBeenCalledWith(5))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('输入新案号点「添加案号」：规范化全角括号后提交', async () => {
    const onChanged = vi.fn()
    api.createCaseNumber.mockResolvedValue({ id: 6, number: '(2025)粤0605民初5678号', remarks: '', created_at: '2025-05-01T00:00:00Z' }) // privacy-allow 虚构案号
    wrap(<CaseNumbersCard raw={makeCase({ case_numbers: [] })} caseId={11} onChanged={onChanged} />)
    expect(screen.getByText('还没有案号。立案后把案号补在这里。')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('新案号'), { target: { value: '  （2025）粤0605民初5678号  ' } }) // privacy-allow 虚构案号
    fireEvent.click(screen.getByRole('button', { name: '添加案号' }))
    await waitFor(() => expect(api.createCaseNumber).toHaveBeenCalledWith(11, '(2025)粤0605民初5678号')) // privacy-allow 虚构案号
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect((screen.getByLabelText('新案号') as HTMLInputElement).value).toBe('')
  })

  it('空输入提交按钮禁用，不发请求', () => {
    wrap(<CaseNumbersCard raw={makeCase({ case_numbers: [] })} caseId={11} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '添加案号' }))
    expect(api.createCaseNumber).not.toHaveBeenCalled()
  })
})

describe('PartiesCard', () => {
  it('列出当事人（我方/对方）、切换诉讼地位发 update、移除发 delete', async () => {
    const onChanged = vi.fn()
    api.updateCaseParty.mockResolvedValue({})
    api.deleteCaseParty.mockResolvedValue(undefined)
    wrap(<PartiesCard raw={makeCase()} caseId={11} onChanged={onChanged} />)
    expect(screen.getByText('某银行')).toBeTruthy()
    expect(screen.getByText('某公司')).toBeTruthy()
    expect(screen.getByText('当事人 · 2')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('某公司 的诉讼地位'), { target: { value: 'third' } })
    await waitFor(() => expect(api.updateCaseParty).toHaveBeenCalledWith(2, 'third'))

    fireEvent.click(screen.getAllByRole('button', { name: '移除' })[0]!)
    await waitFor(() => expect(api.deleteCaseParty).toHaveBeenCalledWith(1))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('有合同时仅允许从合同/补充协议当事人中选择并指定诉讼地位（不出现全局 PartyPicker）', async () => {
    const onChanged = vi.fn()
    api.createCaseParty.mockResolvedValue({})
    const contractWithParties = makeContract({
      contract_parties: [
        {
          id: 101,
          contract_id: 7,
          client_id: 1,
          role: 'PRINCIPAL',
          role_label: '委托人',
          relation: null,
          client_detail: { id: 1, name: '某银行', is_our_client: true } as never,
        },
        {
          id: 102,
          contract_id: 7,
          client_id: 30,
          role: 'OPPOSING',
          role_label: '对方当事人',
          relation: null,
          client_detail: { id: 30, name: '丙方公司', is_our_client: false } as never,
        },
      ],
      supplementary_agreements: [
        {
          id: 201,
          contract: 7,
          name: '补充协议一',
          created_at: '2025-04-01T00:00:00Z',
          updated_at: '2025-04-01T00:00:00Z',
          parties: [
            {
              id: 301,
              client: 31,
              role: 'PRINCIPAL',
              role_label: '委托人',
              client_name: '丁方公司',
              is_our_client: true,
              client_detail: { id: 31, name: '丁方公司', is_our_client: true } as never,
            },
          ],
        },
      ],
    })
    wrap(<PartiesCard raw={makeCase()} contract={contractWithParties} caseId={11} onChanged={onChanged} />)
    expect(screen.queryByTestId('party-picker')).toBeNull()

    // 某银行(id=1) 已在案中，下拉只剩未加入的 丙方公司(30) 与 补充协议的 丁方公司(31)
    const partySelect = screen.getByLabelText('选择合同当事人') as HTMLSelectElement
    expect(Array.from(partySelect.options).map((o) => o.value)).toEqual(['30', '31'])

    fireEvent.change(partySelect, { target: { value: '31' } })
    const statusSelect = screen.getByLabelText('选择诉讼地位') as HTMLSelectElement
    // 选到我方委托人自动默认「原告」，且支持手动改为其他地位
    expect(statusSelect.value).toBe('plaintiff')
    fireEvent.change(statusSelect, { target: { value: 'third' } })
    fireEvent.click(screen.getByRole('button', { name: '添加到本案' }))

    await waitFor(() => expect(api.createCaseParty).toHaveBeenCalledWith(11, 31, 'third'))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(screen.getByRole('link', { name: '编辑项目' }).getAttribute('href')).toBe('/projects/7/edit')
  })

  it('孤案（无合同）回落到 PartyPicker 选客户', async () => {
    api.createCaseParty.mockResolvedValue({})
    wrap(<PartiesCard raw={makeCase()} contract={null} caseId={11} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '选客户' }))
    await waitFor(() => expect(api.createCaseParty).toHaveBeenCalledWith(11, 99, 'defendant'))
    fireEvent.click(screen.getByRole('button', { name: '查企业' }))
    fireEvent.click(screen.getByRole('button', { name: '新建自然人' }))
    expect(api.createCaseParty).toHaveBeenCalledTimes(1)
  })

  it('没有当事人时给空态提示', () => {
    wrap(<PartiesCard raw={makeCase({ parties: [] })} caseId={11} onChanged={vi.fn()} />)
    expect(screen.getByText('还没有在本案中指定当事人。')).toBeTruthy()
  })
})
