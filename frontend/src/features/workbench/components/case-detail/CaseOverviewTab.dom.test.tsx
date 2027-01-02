// @vitest-environment jsdom
/**
 * 案件概览左主列工作台测试：就绪度、材料齐备度、卷宗文件夹与办案日志同屏呈现，
 * 不再混入利冲预检或项目级案件清单宽表。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getCaseReadiness: vi.fn(),
  getCaseMaterialStatus: vi.fn(),
  getCaseFolderBinding: vi.fn(),
  listFolderEntries: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))

import type { CaseListItem } from '../../types'
import { CaseOverviewTab } from './CaseOverviewTab'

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
    parties: [],
    assignments: [],
    logs: [
      {
        id: 101,
        content: '收到法院送达的开庭传票',
        created_at: '2025-04-10T09:00:00Z',
        attachments: [],
        reminders: [],
        actor_detail: { id: 9, username: 'hs', real_name: '某律师' },
      } as never,
    ],
    case_numbers: [],
    supervising_authorities: [],
    chats: [],
    contacts: [],
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getCaseReadiness.mockResolvedValue({
    case_id: 11,
    stage: '一审',
    mode: 'filing',
    passed: 1,
    total: 1,
    ready: true,
    checks: [{ key: 'party', label: '主体适格', ok: true, detail: '', field: '' }],
  })
  api.getCaseMaterialStatus.mockResolvedValue({
    case_id: 11,
    profile_key: 'sale',
    profile_label: '买卖合同',
    ok_count: 1,
    need_count: 1,
    missing_count: 0,
    stale_count: 0,
    ready: true,
    slots: [{ key: 'contract', label: '买卖合同或订单', status: 'ok', file_names: [], reason: '' }],
  })
  api.getCaseFolderBinding.mockResolvedValue(null)
  api.listFolderEntries.mockResolvedValue({ path: '', entries: [] })
})

describe('CaseOverviewTab 概览工作台', () => {
  it('同屏呈现就绪度、材料齐备度、卷宗文件夹与办案日志（不含利冲预检或案件清单）', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <CaseOverviewTab
          raw={makeCase()}
          caseId={11}
          onChanged={vi.fn()}
          onOpenAttachment={vi.fn()}
          onOpenFile={vi.fn()}
          selectedSubpath={null}
          onFolderMutated={vi.fn()}
        />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByText('就绪')).toBeTruthy())
    expect(await screen.findByText('卷宗文件夹')).toBeTruthy()
    expect(screen.getByText('＋ 绑定文件夹')).toBeTruthy()
    expect(screen.getAllByText('收到法院送达的开庭传票').length).toBeGreaterThan(0)
    expect(screen.queryByText('利益冲突预检')).toBeNull()
    expect(screen.queryByTestId('ledger-table')).toBeNull()
  })
})
