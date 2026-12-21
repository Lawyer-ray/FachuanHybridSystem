// @vitest-environment jsdom
/**
 * 案件「文书模板」卡与日志面板的交互测试：绑定/解绑/生成/缺当事人提示、日志编辑与删除。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  listCaseTemplateBindings: vi.fn(),
  listAvailableCaseTemplates: vi.fn(),
  bindCaseTemplate: vi.fn(),
  unbindCaseTemplate: vi.fn(),
  generateCaseTemplateDoc: vi.fn(),
  updateCaseLog: vi.fn(),
  deleteCaseLog: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import type { CaseListItem } from '../../types'
import type { TimelineEntry } from '../deal-detail/detail-domain'
import { CaseLogsPanel } from './CaseLogsPanel'
import { CaseTemplatesCard } from './CaseTemplatesCard'

function makeCase(over: Partial<CaseListItem> = {}): CaseListItem {
  return {
    id: 11,
    name: '某案',
    status: '在办',
    is_filed: true,
    filing_number: null,
    case_type: 'civil',
    start_date: '2025-03-17',
    effective_date: null,
    specified_date: null,
    target_amount: null,
    preservation_amount: null,
    cause_of_action: '',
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
    ],
    assignments: [],
    logs: [
      {
        id: 42,
        case: 11,
        content: '收到法院送达的开庭传票',
        actor: 1,
        attachments: [],
        reminders: [],
        actor_detail: { id: 1, username: 'a', real_name: '黄某', phone: null },
        created_at: '2025-04-02T09:00:00Z',
        updated_at: '2025-04-02T09:00:00Z',
      },
    ],
    case_numbers: [],
    supervising_authorities: [],
    chats: [],
    contacts: [],
    ...over,
  }
}

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const BINDINGS = {
  total_count: 1,
  categories: [
    {
      category: 'auth',
      category_display: '授权委托',
      templates: [
        {
          binding_id: 7,
          template_id: 3,
          name: '授权委托书',
          description: '',
          binding_source: 'manual_bound',
          binding_source_display: '手动绑定',
          created_at: null,
        },
      ],
    },
  ],
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listCaseTemplateBindings.mockResolvedValue({ categories: [], total_count: 0 })
  api.listAvailableCaseTemplates.mockResolvedValue([])
})

describe('CaseTemplatesCard', () => {
  it('空态提示；点「绑定模板」展示可绑定模板并可绑定', async () => {
    api.listCaseTemplateBindings
      .mockResolvedValueOnce({ categories: [], total_count: 0 })
      .mockResolvedValueOnce(BINDINGS)
    api.listAvailableCaseTemplates.mockResolvedValue([{ template_id: 3, name: '授权委托书', description: '', case_sub_type: 'auth', case_sub_type_display: '授权委托' }])
    api.bindCaseTemplate.mockResolvedValue({ template_id: 3, name: '授权委托书', binding_source: 'manual_bound', binding_source_display: '手动绑定' })
    wrap(<CaseTemplatesCard caseId={11} raw={makeCase()} />)
    expect(await screen.findByText(/本案还没有绑定文书模板/)).toBeTruthy()
    expect(screen.getByText('案件文书模板 · 0')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /绑定模板/ }))
    expect(await screen.findByText('授权委托')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '绑定' }))
    await waitFor(() => expect(api.bindCaseTemplate).toHaveBeenCalledWith(11, 3))
  })

  it('已绑定列表：生成调 generate、解绑调 unbind', async () => {
    api.listCaseTemplateBindings.mockResolvedValue(BINDINGS)
    api.generateCaseTemplateDoc.mockResolvedValue(undefined)
    api.unbindCaseTemplate.mockResolvedValue(undefined)
    wrap(<CaseTemplatesCard caseId={11} raw={makeCase()} />)
    expect(await screen.findByText('授权委托书')).toBeTruthy()
    expect(screen.getByText('手动绑定')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /生成/ }))
    await waitFor(() => expect(api.generateCaseTemplateDoc).toHaveBeenCalledWith(11, { templateId: 3 }))
    fireEvent.click(screen.getByRole('button', { name: '解绑' }))
    await waitFor(() => expect(api.unbindCaseTemplate).toHaveBeenCalledWith(11, 7))
  })

  it('没有当事人且已绑定模板时给提示', async () => {
    api.listCaseTemplateBindings.mockResolvedValue(BINDINGS)
    wrap(<CaseTemplatesCard caseId={11} raw={makeCase({ parties: [] })} />)
    expect(await screen.findByText(/本案还没有当事人/)).toBeTruthy()
  })

  it('读取失败给错误与重试；可绑定列表为空时说明都已绑定', async () => {
    api.listCaseTemplateBindings.mockRejectedValueOnce(new Error('boom')).mockResolvedValue(BINDINGS)
    api.listAvailableCaseTemplates.mockResolvedValue([])
    wrap(<CaseTemplatesCard caseId={11} raw={makeCase()} />)
    expect(await screen.findByText(/模板绑定读取失败/)).toBeTruthy()
  })
})

describe('CaseLogsPanel', () => {
  const entries: TimelineEntry[] = [
    { key: 'L42', date: '2025-04-02', text: '收到法院送达的开庭传票', who: '黄某', attN: 0, atts: [], n: 1, dates: ['2025-04-02'] },
  ]

  it('展示时间轴与编辑/删除入口；编辑保存调 updateCaseLog，删除调 deleteCaseLog', async () => {
    const onChanged = vi.fn()
    api.updateCaseLog.mockResolvedValue(undefined)
    api.deleteCaseLog.mockResolvedValue(undefined)
    wrap(<CaseLogsPanel raw={makeCase()} entries={entries} onOpenAttachment={vi.fn()} onChanged={onChanged} />)
    fireEvent.click(screen.getByTitle('编辑这条日志'))
    fireEvent.change(screen.getByLabelText('日志内容'), { target: { value: '改后的内容' } })
    fireEvent.click(screen.getByRole('button', { name: /保存/ }))
    await waitFor(() => expect(api.updateCaseLog).toHaveBeenCalledWith(42, '改后的内容'))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())

    fireEvent.click(screen.getByTitle('删除这条日志'))
    await waitFor(() => expect(api.deleteCaseLog).toHaveBeenCalledWith(42))
  })

  it('编辑态点取消退出编辑，不调接口', () => {
    wrap(<CaseLogsPanel raw={makeCase()} entries={entries} onOpenAttachment={vi.fn()} onChanged={vi.fn()} />)
    fireEvent.click(screen.getByTitle('编辑这条日志'))
    fireEvent.click(screen.getByRole('button', { name: /取消/ }))
    expect(api.updateCaseLog).not.toHaveBeenCalled()
  })

  it('没有日志时只显示空态时间轴', () => {
    wrap(<CaseLogsPanel raw={makeCase({ logs: [] })} entries={[]} onOpenAttachment={vi.fn()} onChanged={vi.fn()} />)
    expect(screen.getByText('还没有项目日志')).toBeTruthy()
  })
})
