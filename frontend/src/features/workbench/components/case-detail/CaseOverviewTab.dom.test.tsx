// @vitest-environment jsdom
/**
 * 案件概览页签：块顺序自定义（上移/下移、首块钉死、恢复默认、localStorage 持久化）。
 *
 * 只验交互与顺序契约，不重复测各卡片内部（见 CaseReadinessCards / CaseInfoCards 各自单测）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getCaseReadiness: vi.fn(),
  getCaseMaterialStatus: vi.fn(),
  checkCaseConflict: vi.fn(),
  listCasesByContract: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))
vi.mock('../party-picker/PartyPicker', () => ({
  PartyPicker: () => <div data-testid="party-picker" />,
}))

import type { CaseListItem, ContractListItem } from '../../types'
import { CaseOverviewTab } from './CaseOverviewTab'
import { LEDGER_COLUMN_STORAGE_KEY } from './ledger-columns'
import { OVERVIEW_ORDER_STORAGE_KEY } from './overview-block-order'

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
        client_detail: {
          id: 1,
          name: '某银行',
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
          name: '某公司',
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

function renderTab() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <CaseOverviewTab raw={makeCase()} contract={makeContract()} caseId={1} onChanged={() => {}} />
    </QueryClientProvider>,
  )
}

/** 当前渲染出的块 id 顺序（按 DOM 顺序） */
function blockIds(): string[] {
  return Array.from(document.querySelectorAll('[data-overview-block]')).map(
    (el) => el.getAttribute('data-overview-block') ?? '',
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
    ok_count: 1,
    need_count: 0,
    missing_count: 0,
    stale_count: 0,
    ready: true,
    slots: [{ key: 'contract', label: '借款/主合同', status: 'ok', file_names: [], reason: '' }],
  })
  api.checkCaseConflict.mockResolvedValue({ case_id: 1, checked_parties: 2, hits: [], blocked: false })
  api.listCasesByContract.mockResolvedValue([
    makeCase(),
    makeCase({ id: 12, name: '示例乙公司买卖合同纠纷', current_stage: '二审' }), // privacy-allow 虚构案由
  ])
})

describe('CaseOverviewTab 块顺序', () => {
  it('默认渲染 7 块（就绪与材料 → 利冲 → 基本信息 → 案号 → 当事人 → 办案律师 → 案件清单）', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())

    expect(blockIds()).toEqual([
      'readiness-material',
      'conflict',
      'basic',
      'numbers',
      'parties',
      'lawyers',
      'ledger',
    ])
    // 标题顺序：就绪度/材料在首块内，之后依次利冲、基本信息、案号、当事人、办案律师、案件清单
    const titles = screen
      .getAllByRole('heading', { level: 4 })
      .map((h) => h.textContent ?? '')
    expect(titles).toEqual([
      '案件就绪度',
      '材料齐备度',
      '利益冲突预检',
      '基本信息',
      '案号 · 1',
      '当事人 · 2',
      '办案律师 · 1',
      '案件清单 · 2',
    ])
  })

  it('点「下移 利冲预检」→ 利冲跑到基本信息之后', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: '下移 利冲预检' }))

    expect(blockIds()).toEqual([
      'readiness-material',
      'basic',
      'conflict',
      'numbers',
      'parties',
      'lawyers',
      'ledger',
    ])
    const titles = screen
      .getAllByRole('heading', { level: 4 })
      .map((h) => h.textContent ?? '')
    expect(titles.indexOf('利益冲突预检')).toBeGreaterThan(titles.indexOf('基本信息'))
  })

  it('「上移 就绪与材料」按钮始终 disabled（首块钉死）', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())

    const up = screen.getByRole('button', { name: '上移 就绪与材料' }) as HTMLButtonElement
    expect(up.disabled).toBe(true)
    // 下移首块同样 disabled（首块不可移）
    const down = screen.getByRole('button', { name: '下移 就绪与材料' }) as HTMLButtonElement
    expect(down.disabled).toBe(true)
  })

  it('点「恢复默认顺序」→ 回到默认顺序', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: '下移 利冲预检' }))
    expect(blockIds()[1]).toBe('basic')

    fireEvent.click(screen.getByRole('button', { name: '恢复默认顺序' }))
    expect(blockIds()).toEqual([
      'readiness-material',
      'conflict',
      'basic',
      'numbers',
      'parties',
      'lawyers',
      'ledger',
    ])
  })

  it('顺序持久化到 localStorage（schemaVersion=1）', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: '下移 利冲预检' }))

    const raw = window.localStorage.getItem(OVERVIEW_ORDER_STORAGE_KEY)
    expect(raw).toBeTruthy()
    expect(JSON.parse(raw!)).toEqual({
      schemaVersion: 1,
      order: ['readiness-material', 'basic', 'conflict', 'numbers', 'parties', 'lawyers', 'ledger'],
    })
  })

  it('案件清单块用 LedgerTable 渲染同项目案件：列头、行数、列设置持久化到 v2 键', async () => {
    renderTab()
    await waitFor(() => expect(screen.getByText('案件清单 · 2')).toBeTruthy())

    const ledger = screen.getByTestId('ledger-table')
    expect(within(ledger).getAllByRole('columnheader').map((h) => h.querySelector('span, button')?.textContent)).toEqual([
      '案件名称',
      '案号',
      '程序',
      '当事人',
      '承办律师',
      '收案日',
      '标的额',
      '状态',
    ])
    // 同项目两案都在表里（含本案一条 + 同项目另一案）
    expect(within(ledger).getByText('某银行诉某公司金融借款合同纠纷')).toBeTruthy()
    expect(within(ledger).getByText('示例乙公司买卖合同纠纷')).toBeTruthy()
    expect(within(ledger).getAllByText('（2025）粤0605民初1234号').length).toBe(2) // privacy-allow 虚构案号

    // 列设置（勾选隐藏列「案由」）写进 fc.caseLedger.columns.v2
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
