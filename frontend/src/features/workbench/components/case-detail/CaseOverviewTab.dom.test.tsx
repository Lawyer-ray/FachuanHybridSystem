// @vitest-environment jsdom
/**
 * 案件概览左主列测试：案件就绪度 / 材料齐备度 / 同项目案件清单（LedgerTable 列设置持久化）。
 * 结构化档案卡（基本信息 / 案号 / 当事人 / 办案律师）已归位到右栏 `CaseOverviewRail`，
 * 完整两栏协同由 `CaseDetailPage.dom.test.tsx` 覆盖。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getCaseReadiness: vi.fn(),
  getCaseMaterialStatus: vi.fn(),
  listCasesByContract: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import type { CaseListItem } from '../../types'
import { CaseOverviewTab } from './CaseOverviewTab'
import { LEDGER_COLUMN_STORAGE_KEY } from './ledger-columns'

function makeCase(over: Partial<CaseListItem> = {}): CaseListItem {
  return {
    id: 11,
    name: '示例买卖合同纠纷',
    status: '在办',
    is_filed: true,
    filing_number: null,
    case_type: 'civil',
    start_date: '2025-03-17',
    effective_date: null,
    specified_date: null,
    target_amount: '3200000',
    preservation_amount: null,
    cause_of_action: '买卖合同纠纷',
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
        client_detail: {
          id: 1,
          name: '某公司',
          is_our_client: true,
          phone: null,
          address: null,
          id_number: null,
          legal_representative: null,
        },
      },
      {
        id: 2,
        case: 11,
        client: 2,
        legal_status: '被告',
        client_detail: {
          id: 2,
          name: '乙公司',
          is_our_client: false,
          phone: null,
          address: null,
          id_number: null,
          legal_representative: null,
        },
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

function renderTab() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <CaseOverviewTab raw={makeCase()} caseId={1} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  api.getCaseReadiness.mockResolvedValue({
    case_id: 1,
    stage: '一审',
    mode: 'filing',
    passed: 1,
    total: 1,
    ready: true,
    checks: [{ key: 'party', label: '主体适格', ok: true, detail: '', field: '' }],
  })
  api.getCaseMaterialStatus.mockResolvedValue({
    case_id: 1,
    profile_key: 'sale',
    profile_label: '买卖合同',
    ok_count: 1,
    need_count: 1,
    missing_count: 0,
    stale_count: 0,
    ready: true,
    slots: [{ key: 'contract', label: '买卖合同或订单', status: 'ok', file_names: [], reason: '' }],
  })
  api.listCasesByContract.mockResolvedValue([
    makeCase(),
    makeCase({ id: 12, name: '示例乙公司买卖合同纠纷', current_stage: '二审' }), // privacy-allow 虚构案由
  ])
})

describe('CaseOverviewTab 概览左主列', () => {
  it('展示就绪度、材料齐备度与案件清单（不含利冲预检，结构化档案归位右栏）', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())

    expect(screen.queryByText('利益冲突预检')).toBeNull()
    const titles = screen.getAllByRole('heading', { level: 4 }).map((h) => h.textContent ?? '')
    expect(titles).toEqual(['案件就绪度', '材料齐备度', '案件清单 · 2'])
  })

  it('案件清单块用 LedgerTable 渲染同项目案件：列头、行数、列设置持久化到 v2 键', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('案件清单 · 2')).toBeTruthy())

    const ledger = screen.getByTestId('ledger-table')
    expect(
      within(ledger)
        .getAllByRole('columnheader')
        .map((h) => h.querySelector('span, button')?.textContent),
    ).toEqual(['案件名称', '案号', '程序', '当事人', '承办律师', '收案日', '标的额', '状态'])
    expect(within(ledger).getByText('示例买卖合同纠纷')).toBeTruthy()
    expect(within(ledger).getByText('示例乙公司买卖合同纠纷')).toBeTruthy()
    expect(within(ledger).getAllByText('（2025）粤0605民初1234号').length).toBe(2) // privacy-allow 虚构案号

    fireEvent.click(within(ledger).getByRole('button', { name: '列设置' }))
    const dialog = screen.getByRole('dialog', { name: '列设置' })
    fireEvent.click(within(dialog).getByLabelText('案由'))
    const saved = window.localStorage.getItem(LEDGER_COLUMN_STORAGE_KEY)
    expect(saved).toBeTruthy()
    const parsed = JSON.parse(saved!) as { schemaVersion: number; columns: Array<{ id: string; visible: boolean }> }
    expect(parsed.schemaVersion).toBe(2)
    expect(parsed.columns.find((c) => c.id === 'cause')?.visible).toBe(true)
  })
})
