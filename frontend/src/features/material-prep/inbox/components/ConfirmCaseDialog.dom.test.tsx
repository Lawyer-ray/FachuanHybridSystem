// @vitest-environment jsdom
/**
 * 「选择案件或项目并存入卷宗」内联面板的布局、检索与确认动作（jsdom）。
 *
 * 面板嵌在收件箱右侧详情栏内（`section[role="region"]`），不再渲染居中 Dialog/遮罩。
 * 锁定：
 * 1. 没有 `dialog` 角色，根节点是 `region`；检索框 + 结果列表 + 确认/取消都在面板内；
 * 2. 一次检索并发查案件与项目，结果按「案件」「项目」分组展示；
 * 3. 点确认走原回调路径（filingId + caseId / contractId），成功收起面板；
 * 4. 键盘：Esc 收起、检索框里唯一结果可 Enter 选中；展开时焦点落在检索框。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

type CaseHit = { id: number; name: string; filing_number: string | null; case_numbers: [] }
type ContractHit = { id: number; name: string; filing_number: string | null }

const apiMock = vi.hoisted(() => ({
  searchCases: vi.fn<() => Promise<CaseHit[]>>(async () => []),
  searchContracts: vi.fn<() => Promise<ContractHit[]>>(async () => []),
}))
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  return {
    ...actual,
    searchCases: apiMock.searchCases,
    searchContracts: apiMock.searchContracts,
  }
})

const confirmMock = vi.hoisted(() =>
  vi.fn((_vars: { filingId: number; caseId?: number; contractId?: number }, opts?: { onSuccess?: () => void }) => {
    opts?.onSuccess?.()
  }),
)
vi.mock('../hooks/use-inbox', () => ({
  useConfirmReturnedFiling: () => ({ mutate: confirmMock, isPending: false }),
}))

import { ConfirmCasePanel } from './ConfirmCaseDialog'
import type { ReturnedFiling } from '../types'

function filing(over: Partial<ReturnedFiling> = {}): ReturnedFiling {
  return {
    id: 900,
    inbox_message_id: 81,
    status: 'needs_confirm',
    target_kind: 'case',
    status_label: '待归位',
    case_id: null,
    case_name: '',
    matched_by: 'none',
    review_reason: '',
    version_findings: [],
    folder_path: '',
    files: [],
    segments: [],
    candidates: [
      { target_kind: 'case', case_id: 3, name: '某某买卖合同纠纷案', reason: '当事人命中', score: 0.6 },
      { target_kind: 'case', case_id: 4, name: '某某建设工程施工合同纠纷案', reason: '案号命中', score: 0.4 },
    ],
    error: '',
    created_at: new Date().toISOString(),
    ...over,
  }
}

function renderPanel(over: Partial<ReturnedFiling> = {}) {
  const onClose = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <ConfirmCasePanel id="inbox-confirm-case-panel" filing={filing(over)} onClose={onClose} />
    </QueryClientProvider>,
  )
  return { onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.searchCases.mockResolvedValue([])
  apiMock.searchContracts.mockResolvedValue([])
  confirmMock.mockImplementation((_vars, opts) => {
    opts?.onSuccess?.()
  })
})

describe('ConfirmCasePanel：内联布局', () => {
  it('渲染为 region 而不是居中 Dialog；检索框与结果列表都在面板内', async () => {
    renderPanel()

    const panel = await screen.findByRole('region', { name: '选择案件或项目并存入卷宗' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(panel.className).toContain('rounded-panel')
    expect(screen.getByRole('textbox', { name: '检索案件或项目' })).toBeTruthy()

    const candidates = screen.getByRole('list', { name: '系统候选' })
    expect(candidates.className).toContain('overflow-y-auto')
    expect(candidates.className).toMatch(/(^|\s)max-h-\[/)
    const firstCandidateItem = candidates.querySelector('li') as HTMLElement
    expect(firstCandidateItem.className).toContain('min-w-0')
    expect(screen.getByText('某某买卖合同纠纷案').className).toContain('truncate')
  })

  it('展开时焦点落在检索框（键盘用户直接输入）', async () => {
    renderPanel()
    const input = await screen.findByRole('textbox', { name: '检索案件或项目' })
    expect(document.activeElement).toBe(input)
  })

  it('收起时把焦点还给触发按钮（不丢回 body）', async () => {
    const trigger = document.createElement('button')
    document.body.appendChild(trigger)
    trigger.focus()
    const onClose = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <ConfirmCasePanel id="inbox-confirm-case-panel" filing={filing()} onClose={onClose} />
      </QueryClientProvider>,
    )
    await screen.findByRole('textbox', { name: '检索案件或项目' })
    expect(document.activeElement).not.toBe(trigger)
    unmount()
    expect(document.activeElement).toBe(trigger)
    trigger.remove()
  })
})

describe('ConfirmCasePanel：检索案件与项目', () => {
  it('输入关键词同时查案件与项目，结果按「案件」「项目」分组', async () => {
    apiMock.searchCases.mockResolvedValue([
      { id: 11, name: '张小明买卖合同纠纷案', filing_number: '2026_民事_AJ_1', case_numbers: [] },
    ])
    apiMock.searchContracts.mockResolvedValue([{ id: 22, name: '张小明常年法律顾问项目', filing_number: '2026_合同_HT_1' }])
    renderPanel()

    fireEvent.change(screen.getByRole('textbox', { name: '检索案件或项目' }), { target: { value: '张小明' } })

    const caseList = await screen.findByRole('list', { name: '案件检索结果' })
    expect(caseList.textContent).toContain('张小明买卖合同纠纷案')
    expect(caseList.textContent).toContain('2026_民事_AJ_1')

    const contractList = await screen.findByRole('list', { name: '项目检索结果' })
    expect(contractList.textContent).toContain('张小明常年法律顾问项目')
    expect(contractList.textContent).toContain('2026_合同_HT_1')

    await waitFor(() => {
      expect(apiMock.searchCases).toHaveBeenCalledWith('张小明', expect.any(AbortSignal))
      expect(apiMock.searchContracts).toHaveBeenCalledWith('张小明', expect.any(AbortSignal))
    })
    expect(screen.getByRole('heading', { name: '案件' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: '项目' })).toBeTruthy()
  })

  it('两边都无结果时给空态提示（不是一片空白）', async () => {
    renderPanel()
    fireEvent.change(screen.getByRole('textbox', { name: '检索案件或项目' }), { target: { value: '不存在的人' } })

    expect(await screen.findByText('没有匹配的案件或项目，换个关键词或当事人试试。')).toBeTruthy()
  })
})

describe('ConfirmCasePanel：确认动作', () => {
  it('选中候选案件后点「确认存入卷宗」调用原回调（filingId + caseId）并收起面板', async () => {
    const { onClose } = renderPanel()

    fireEvent.click(await screen.findByText('某某买卖合同纠纷案'))
    fireEvent.click(screen.getByRole('button', { name: '确认存入卷宗' }))

    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1))
    expect(confirmMock.mock.calls[0]?.[0]).toEqual({ filingId: 900, caseId: 3 })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('选中项目结果后点确认传 contractId', async () => {
    apiMock.searchContracts.mockResolvedValue([{ id: 77, name: '某法律顾问项目', filing_number: null }])
    const { onClose } = renderPanel()
    fireEvent.change(screen.getByRole('textbox', { name: '检索案件或项目' }), { target: { value: '顾问' } })

    const list = await screen.findByRole('list', { name: '项目检索结果' })
    fireEvent.click(list.querySelector('button') as HTMLButtonElement)
    fireEvent.click(screen.getByRole('button', { name: '确认存入卷宗' }))

    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1))
    expect(confirmMock.mock.calls[0]?.[0]).toEqual({ filingId: 900, contractId: 77 })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('未选中任何目标时确认按钮禁用（不改变原行为）', async () => {
    renderPanel()
    const button = (await screen.findByRole('button', { name: '确认存入卷宗' })) as HTMLButtonElement
    expect(button.disabled).toBe(true)
  })

  it('点「取消」收起面板', async () => {
    const { onClose } = renderPanel()
    fireEvent.click(await screen.findByRole('button', { name: '取消' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})

describe('ConfirmCasePanel：键盘可用', () => {
  it('Esc 收起面板', async () => {
    const { onClose } = renderPanel()
    const panel = await screen.findByRole('region', { name: '选择案件或项目并存入卷宗' })
    fireEvent.keyDown(panel, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('检索框里只有一个结果时按 Enter 选中它', async () => {
    apiMock.searchCases.mockResolvedValue([{ id: 11, name: '唯一命中的案件', filing_number: null, case_numbers: [] }])
    renderPanel()
    const input = screen.getByRole('textbox', { name: '检索案件或项目' })

    fireEvent.change(input, { target: { value: '唯一' } })
    await screen.findByText('唯一命中的案件')
    await waitFor(() => expect(apiMock.searchCases).toHaveBeenCalled())

    fireEvent.keyDown(input, { key: 'Enter' })
    const confirmBtn = screen.getByRole('button', { name: '确认存入卷宗' }) as HTMLButtonElement
    await waitFor(() => expect(confirmBtn.disabled).toBe(false))
  })
})
