// @vitest-environment jsdom
/**
 * 「一张网立案」行的读取失败态（f-0129-f6）：**说出后端原因，并且行内就能重试**。
 *
 * 修复前：meta 只有一句抹平 403/超时/500 的「立案信息读取失败」，按钮被禁死，
 * 行内也没有重试入口（唯一出路是关掉抽屉重开赌一次 refetch）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ getFilingInfo: vi.fn(), getGuaranteeInfo: vi.fn() }))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { CourtActionsGroup } from './CourtActionsGroup'
import { useActionSession } from './use-action-session'

/** 立案就绪回包（字段取自契约，值全是构造的） */
const FILING = { case_id: 901, court_name: '某某区人民法院', has_court_credential: true }
/** 同组另一行（GuaranteeSection）也要能静默渲染 */
const GUARANTEE = {
  court_name: '某某区人民法院', preserve_amount: '1000000.00', preserve_category: '诉前保全',
  has_court_credential: true, our_party_is_plaintiff_side: true,
  quote_context: null, reusable_quotes: [], respondent_options: [], insurance_company_options: [],
}

/** 从抽屉那一层取 run/statusOf 槽位，不在测试里伪造它们的复杂类型 */
function Harness({ caseId }: { caseId: number }) {
  const { run, statusOf } = useActionSession()
  return <CourtActionsGroup caseId={caseId} caseLabel="一审" run={run} statusOf={statusOf} />
}

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <Harness caseId={901} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getGuaranteeInfo.mockResolvedValue(GUARANTEE)
})

describe('CourtActionsGroup 立案行读取失败', () => {
  it('失败时 meta 透传后端原因 + 行内「重试」，点了重取成功后回到就绪态', async () => {
    api.getFilingInfo.mockRejectedValueOnce(new Error('403 无权限')).mockResolvedValue(FILING)
    wrap()

    // 403 / 超时 / 500 不能同形：后端原话要能看见；按钮照旧禁点（误放行比读不到更糟）
    expect(await screen.findByText('403 无权限')).toBeTruthy()
    expect((screen.getByRole('button', { name: '开始立案' }) as HTMLButtonElement).disabled).toBe(true)
    // 可自恢复：行内就有重试，不必关抽屉重开
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    await waitFor(() => expect(screen.getByText(/法院账号已配/)).toBeTruthy())
    expect(api.getFilingInfo).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('button', { name: '重试' })).toBeNull()
    expect((screen.getByRole('button', { name: '开始立案' }) as HTMLButtonElement).disabled).toBe(false)
  })
})
