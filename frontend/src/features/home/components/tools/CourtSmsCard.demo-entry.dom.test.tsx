// @vitest-environment jsdom
/**
 * CourtSmsCard 的**演示预填 / `?demoCourtSmsId` 深链 / 重开刷新**（jsdom）。
 *
 * 为什么这些断言值得存在：这三条都是「现场演示才走到」的路，平时没人在本地点，
 * 一坏就是在客户面前坏：
 * - 演示栈打开首页要预填一条真短信样本（案号与种子案件逐字一致），否则主持人得现场手打，
 *   而打错一个字符后端就匹配不到案件、落到「人工分配」——演的正是那条不该出现的链路；
 * - `?demoCourtSmsId=<id>` 要自动打开那条记录的处理弹窗；**同一个 id 只消费一次**：
 *   卡片重渲染（切页签、轮询刷新都会重渲染）不能反复 `openExisting`，
 *   否则每次都重置流程、把已经推进的阶段打回起点；
 * - 非法 id（空串 / 0 / 负数 / 非数字）一律忽略，不能拿 `NaN` 去打接口；
 * - 终态下重开弹窗要先 `refresh` 对一次账（弹窗关着时后端可能已经推进完），
 *   但处理中重开不要再刷（会白白打一次详情接口，且打断正在跑的轮询节奏）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const flowMock = vi.hoisted(() => ({
  phase: 'idle' as string,
  outcome: null as string | null,
  smsId: null as number | null,
  detail: null,
  stage: 0,
  submitError: null,
  actionBusy: false,
  source: 'sms' as 'sms' | 'material',
  intake: null,
  submit: vi.fn(async () => true),
  submitFiles: vi.fn(async () => true),
  openExisting: vi.fn(),
  assignCase: vi.fn(),
  retry: vi.fn(),
  resume: vi.fn(),
  abortAndRemove: vi.fn(),
  refresh: vi.fn(async () => {}),
  reset: vi.fn(),
}))

vi.mock('./court-sms/use-court-sms', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./court-sms/use-court-sms')>()
  // 真实 hook 每次渲染都返回新对象：这里同样返回新对象，重渲染才会重跑卡片里的 effect
  return { ...actual, useCourtSms: () => ({ ...flowMock }) }
})
// 收短信（手机号）流程：卡片挂载就会探测「怎么收」，测试里整块 mock 掉，避免真打接口
const collectMock = vi.hoisted(() => ({
  phase: 'idle' as string,
  capability: { mode: 'api' as 'api' | 'browser', plugins: true, uses_browser: false } as
    | { mode: 'api' | 'browser'; plugins: boolean; uses_browser: boolean }
    | null,
  status: '',
  imported: [] as { sms_id: number; case_number: string; court: string; subject: string }[],
  skipped: [] as string[],
  failed: [] as string[],
  message: '',
  start: vi.fn(async () => {}),
  reset: vi.fn(),
}))

vi.mock('./court-sms/use-court-sms-collect', () => ({ useCourtSmsCollect: () => collectMock }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))
vi.mock('./court-sms/CourtSmsFlowDialog', () => ({
  CourtSmsFlowDialog: ({ open }: { open: boolean }) => (open ? <div>流程弹窗</div> : null),
}))
vi.mock('./court-sms/CourtSmsHistoryDialog', () => ({
  CourtSmsHistoryDialog: () => null,
}))

import { CourtSmsCard, DEMO_SMS_PREFILL } from './CourtSmsCard'

function wrap(children: ReactNode, initialEntry = '/') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  )
}

function smsBox(): HTMLTextAreaElement {
  return screen.getByPlaceholderText(/粘贴短信全文/) as HTMLTextAreaElement
}

beforeEach(() => {
  vi.clearAllMocks()
  flowMock.phase = 'idle'
  flowMock.outcome = null
  flowMock.smsId = null
  flowMock.source = 'sms'
  flowMock.intake = null
  flowMock.openExisting = vi.fn()
  flowMock.refresh = vi.fn(async () => {})
  collectMock.phase = 'idle'
  collectMock.start = vi.fn(async () => {})
  window.sessionStorage.clear()
})

afterEach(() => {
  window.sessionStorage.clear()
})

describe('CourtSmsCard：演示栈预填', () => {
  it('演示栈打开首页就预填短信样本（案号与种子案件一致，不用现场手打）', () => {
    window.sessionStorage.setItem('fachuan.demo', 'step')

    render(wrap(<CourtSmsCard />))

    expect(smsBox().value).toBe(DEMO_SMS_PREFILL)
    // 预填的必须是带完整案号的那条：案号对不上，后端每次都会落到人工分配
    expect(smsBox().value).toContain('（2026）粤0112民初10427号')  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
  })

  it('默认停在「短信 + 后四位」页签（演示栈与真实库一致）', () => {
    window.sessionStorage.setItem('fachuan.demo', 'step')

    render(wrap(<CourtSmsCard />))

    expect(screen.getByRole('tab', { name: '短信 + 后四位' }).getAttribute('aria-selected')).toBe('true')
  })

  it('非演示栈不预填（生产/开发库的输入框必须是空的）', () => {
    render(wrap(<CourtSmsCard />))

    expect(smsBox().value).toBe('')
  })
})

describe('CourtSmsCard：?demoCourtSmsId 深链', () => {
  it('带合法 id 时自动跟进该记录并打开处理弹窗', async () => {
    render(wrap(<CourtSmsCard />, '/?demoCourtSmsId=42'))

    await waitFor(() => expect(flowMock.openExisting).toHaveBeenCalledWith(42))
    expect(screen.getByText('流程弹窗')).toBeTruthy()
  })

  it('卡片重渲染不会重复跟进同一条记录（重复 openExisting 会把流程打回起点）', async () => {
    render(wrap(<CourtSmsCard />, '/?demoCourtSmsId=42'))
    await waitFor(() => expect(flowMock.openExisting).toHaveBeenCalledTimes(1))

    // 切页签会让卡片重渲染（effect 依赖的 flow 对象换了引用）
    fireEvent.click(screen.getByRole('tab', { name: '客户材料' }))

    await new Promise((r) => setTimeout(r, 20))
    expect(flowMock.openExisting).toHaveBeenCalledTimes(1)
  })

  it('id 为 0 或负数时忽略（没有 id=0 的记录）', async () => {
    render(wrap(<CourtSmsCard />, '/?demoCourtSmsId=0'))

    await new Promise((r) => setTimeout(r, 20))
    expect(flowMock.openExisting).not.toHaveBeenCalled()
    expect(screen.queryByText('流程弹窗')).toBeNull()
  })

  it('id 不是数字时忽略，不拿 NaN 去打接口', async () => {
    render(wrap(<CourtSmsCard />, '/?demoCourtSmsId=abc'))

    await new Promise((r) => setTimeout(r, 20))
    expect(flowMock.openExisting).not.toHaveBeenCalled()
  })
})

describe('CourtSmsCard：重开入口的刷新时机', () => {
  it('超时态（后台还在跑）重开也先对一次账', async () => {
    flowMock.phase = 'timeout'
    render(wrap(<CourtSmsCard />))

    fireEvent.click(screen.getByText('后台运行 · 查看'))

    await waitFor(() => expect(flowMock.refresh).toHaveBeenCalledTimes(1))
    expect(screen.getByText('流程弹窗')).toBeTruthy()
  })

  it('处理中重开不刷新（轮询还在跑，多打一次详情接口只会打断节奏）', async () => {
    flowMock.phase = 'processing'
    render(wrap(<CourtSmsCard />))

    fireEvent.click(screen.getByText('处理中 · 查看'))

    expect(screen.getByText('流程弹窗')).toBeTruthy()
    await new Promise((r) => setTimeout(r, 20))
    expect(flowMock.refresh).not.toHaveBeenCalled()
  })
})
