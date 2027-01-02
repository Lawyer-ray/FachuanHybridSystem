// @vitest-environment jsdom
/**
 * 案件概览里两块只读判断卡的交互测试：就绪度、材料齐备度。
 * 利冲审查属于项目（合同）层面，见 deal-detail/RailArchive.dom.test.tsx。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getCaseReadiness: vi.fn(),
  getCaseMaterialStatus: vi.fn(),
}))
const copilotLaunch = vi.hoisted(() => ({
  prefillCopilot: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('@/features/copilot/launch', () => copilotLaunch)

import { MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'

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
      { key: 'party', label: '主体适格', ok: true, detail: '已填当事人', field: 'Case.parties[].legal_status' },
      { key: 'jurisdiction', label: '管辖条件', ok: false, detail: '需确认管辖法院', field: 'Case.supervising_authorities[]' },
    ],
  })
  api.getCaseMaterialStatus.mockResolvedValue({
    case_id: 11,
    profile_key: 'sale',
    profile_label: '买卖合同',
    ok_count: 1,
    need_count: 2,
    missing_count: 1,
    stale_count: 0,
    ready: false,
    slots: [
      { key: 'contract', label: '买卖合同或订单', status: 'ok', file_names: ['购销合同.pdf'], reason: '' },
      { key: 'delivery', label: '交付/验收凭证', status: 'miss', file_names: [], reason: '未找到含「送货单/发货单」字样的材料' },
      { key: 'guarantee', label: '担保合同', status: 'na', file_names: [], reason: '本案无保证人' },
    ],
  })
})

describe('ReadinessCard', () => {
  it('展示就绪度校验项、通过数与中文数据源名（不裸露代码路径）', async () => {
    wrap(<ReadinessCard caseId={11} />)
    expect(await screen.findByText('有缺口')).toBeTruthy()
    expect(screen.getByText('主体适格')).toBeTruthy()
    expect(screen.getByText('管辖条件')).toBeTruthy()
    expect(screen.getByText('需确认管辖法院')).toBeTruthy()
    expect(screen.getByText('· 当事人登记')).toBeTruthy()
    expect(screen.getByText('· 管辖法院')).toBeTruthy()
    expect(screen.queryByText(/Case\.supervising_authorities/)).toBeNull()
  })

  it('就绪时显示「就绪」徽标', async () => {
    api.getCaseReadiness.mockResolvedValueOnce({
      case_id: 11,
      stage: '一审',
      mode: 'filing',
      passed: 1,
      total: 1,
      ready: true,
      checks: [{ key: 'party', label: '主体适格', ok: true, detail: '', field: '' }],
    })
    wrap(<ReadinessCard caseId={11} />)
    expect(await screen.findByText('就绪')).toBeTruthy()
  })
})

describe('MaterialStatusCard', () => {
  it('展示命中的案由规则标签、槽位状态与文件名', async () => {
    wrap(<MaterialStatusCard caseId={11} caseName="甲诉乙买卖合同纠纷" />)
    expect(await screen.findByText('缺 1 项')).toBeTruthy()
    expect(screen.getByText('买卖合同规则')).toBeTruthy()
    expect(screen.getByText('买卖合同或订单')).toBeTruthy()
    expect(screen.getByText('购销合同.pdf')).toBeTruthy()
    expect(screen.getByText('不适用')).toBeTruthy()
  })

  it('点「Agent 核查」通过全局 Bot 预填本案核查指令', async () => {
    wrap(<MaterialStatusCard caseId={11} caseName="甲诉乙买卖合同纠纷" />)
    await screen.findByText('缺 1 项')
    fireEvent.click(screen.getByRole('button', { name: /Agent 核查/ }))
    expect(copilotLaunch.prefillCopilot).toHaveBeenCalledWith(
      expect.stringContaining('核心证据与缺口材料清单'),
      { origin: 'case', refId: 11, title: '甲诉乙买卖合同纠纷' },
    )
  })
})
