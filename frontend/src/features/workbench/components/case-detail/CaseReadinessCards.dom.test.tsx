// @vitest-environment jsdom
/**
 * 案件概览里三块只读判断卡的交互测试：就绪度、材料齐备度、利冲预检。
 * 只验交互与状态（开始检查 → 结果 → blocked 警告），数据口径在 notices.test.ts。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getCaseReadiness: vi.fn(),
  getCaseMaterialStatus: vi.fn(),
  checkCaseConflict: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import { ConflictCard, MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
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
    ok_count: 1,
    need_count: 2,
    missing_count: 1,
    stale_count: 0,
    ready: false,
    slots: [
      { key: 'contract', label: '借款/主合同', status: 'ok', file_names: ['借款合同.pdf'], reason: '' },
      { key: 'iou', label: '借据或放款凭证', status: 'miss', file_names: [], reason: '未找到含「借据/放款凭证」字样的材料' },
      { key: 'guarantee', label: '担保合同', status: 'na', file_names: [], reason: '本案无保证人' },
    ],
  })
})

describe('ReadinessCard', () => {
  it('展示就绪度校验项、通过数与依据字段', async () => {
    wrap(<ReadinessCard caseId={11} />)
    expect(await screen.findByText('有缺口')).toBeTruthy()
    expect(screen.getByText('主体适格')).toBeTruthy()
    expect(screen.getByText('管辖条件')).toBeTruthy()
    expect(screen.getByText('需确认管辖法院')).toBeTruthy()
    expect(screen.getByText(/依据 parties/)).toBeTruthy()
  })

  it('就绪时显示「就绪」徽标', async () => {
    api.getCaseReadiness.mockResolvedValueOnce({
      case_id: 11, stage: '一审', mode: 'filing', passed: 1, total: 1, ready: true,
      checks: [{ key: 'party', label: '主体适格', ok: true, detail: '', field: '' }],
    })
    wrap(<ReadinessCard caseId={11} />)
    expect(await screen.findByText('就绪')).toBeTruthy()
  })
})

describe('MaterialStatusCard', () => {
  it('展示槽位状态与文件名', async () => {
    wrap(<MaterialStatusCard caseId={11} />)
    expect(await screen.findByText('缺 1 项')).toBeTruthy()
    expect(screen.getByText('借款/主合同')).toBeTruthy()
    expect(screen.getByText('借款合同.pdf')).toBeTruthy()
    expect(screen.getByText('不适用')).toBeTruthy()
  })
})

describe('ConflictCard', () => {
  it('未检查时给说明；点「开始检查」后出结论（无冲突）', async () => {
    api.checkCaseConflict.mockResolvedValueOnce({ case_id: 11, checked_parties: 2, hits: [], blocked: false })
    wrap(<ConflictCard caseId={11} />)
    expect(screen.getByText(/点右上角「开始检查」/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /开始检查/ }))
    await waitFor(() => expect(api.checkCaseConflict).toHaveBeenCalledWith(11))
    expect(await screen.findByText(/未发现同名冲突/)).toBeTruthy()
  })

  it('有 red 命中时给阻断警告与命中明细', async () => {
    api.checkCaseConflict.mockResolvedValueOnce({
      case_id: 11,
      checked_parties: 2,
      blocked: true,
      hits: [
        {
          level: 'red',
          party_name: '某公司',
          legal_status: '被告',
          reason: '同名且证件号相同——同一人出现在对方阵营',
          matched_case_name: '另一案',
        },
      ],
    })
    wrap(<ConflictCard caseId={11} />)
    fireEvent.click(screen.getByRole('button', { name: /开始检查/ }))
    expect(await screen.findByText(/存在确定冲突/)).toBeTruthy()
    expect(screen.getByText('确定冲突')).toBeTruthy()
    expect(screen.getByText('某公司')).toBeTruthy()
    expect(screen.getByText(/命中案件：另一案/)).toBeTruthy()
  })
})
