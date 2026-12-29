// @vitest-environment jsdom
/**
 * 「选择案件或项目并存入卷宗」弹窗布局与确认动作（jsdom）。
 *
 * 锁定 owner 截图反馈的三处布局修复（都只看结果类名/结构）：
 * 1. 弹窗本身 `overflow-hidden` + `overflow-x-hidden`，宽度 `min(560px,92vw)`（不再出横向滚动条）；
 * 2. 列表容器可纵向滚动且有合理最大高度（`overflow-y-auto` + `max-h-`），
 *    长案名 `truncate`、项 `min-w-0`（长文本不会把弹窗撑出横向滚动）；
 * 3. 点确认仍走原回调路径（filingId + caseId），不改变业务逻辑。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  searchCases: vi.fn(async () => []),
}))
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  return { ...actual, searchCases: apiMock.searchCases }
})

const confirmMock = vi.hoisted(() =>
  vi.fn((_vars: { filingId: number; caseId?: number; contractId?: number }, opts?: { onSuccess?: () => void }) => {
    opts?.onSuccess?.()
  }),
)
vi.mock('../hooks/use-inbox', () => ({
  useConfirmReturnedFiling: () => ({ mutate: confirmMock, isPending: false }),
}))

import { ConfirmCaseDialog } from './ConfirmCaseDialog'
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

function renderDialog(over: Partial<ReturnedFiling> = {}) {
  const onClose = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <ConfirmCaseDialog filing={filing(over)} onClose={onClose} />
    </QueryClientProvider>,
  )
  return { onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.searchCases.mockResolvedValue([])
  confirmMock.mockImplementation((_vars, opts) => {
    opts?.onSuccess?.()
  })
})

describe('ConfirmCaseDialog：布局', () => {
  it('弹窗根容器 overflow-hidden + overflow-x-hidden，宽度 min(560px,92vw)', async () => {
    renderDialog()

    const dialog = await screen.findByRole('dialog')
    expect(dialog.className).toContain('overflow-hidden')
    expect(dialog.className).toContain('overflow-x-hidden')
    expect(dialog.className).toContain('w-[min(560px,92vw)]')
    expect(dialog.className).toContain('flex-col')
  })

  it('案件检索结果列表可纵向滚动 + 有 max-h 上限；列表项 min-w-0、案名 truncate', async () => {
    renderDialog()

    const list = await screen.findByRole('list', { name: '案件检索结果' })
    expect(list.className).toContain('overflow-y-auto')
    expect(list.className).toMatch(/(^|\s)max-h-\[/)
    // 列表项与按钮不允许长案名把弹窗撑出横向滚动
    expect(list.className).toContain('min-w-0')
    expect(list.className).toContain('overflow-x-hidden')

    // 候选清单同样有可滚动上限、项 min-w-0
    const candidates = screen.getByRole('list', { name: '系统候选' })
    expect(candidates.className).toContain('overflow-y-auto')
    expect(candidates.className).toMatch(/(^|\s)max-h-\[/)
    const firstCandidateItem = candidates.querySelector('li') as HTMLElement
    expect(firstCandidateItem.className).toContain('min-w-0')
    const nameSpan = screen.getByText('某某买卖合同纠纷案')
    expect(nameSpan.className).toContain('truncate')
  })
})

describe('ConfirmCaseDialog：确认动作', () => {
  it('选中候选后点「确认存入卷宗」仍调用原回调（filingId + caseId）', async () => {
    const { onClose } = renderDialog()

    fireEvent.click(await screen.findByText('某某买卖合同纠纷案'))
    fireEvent.click(screen.getByRole('button', { name: '确认存入卷宗' }))

    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1))
    expect(confirmMock.mock.calls[0]?.[0]).toEqual({ filingId: 900, caseId: 3 })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('未选中任何目标时确认按钮禁用（不改变原行为）', async () => {
    renderDialog()
    const button = (await screen.findByRole('button', { name: '确认存入卷宗' })) as HTMLButtonElement
    expect(button.disabled).toBe(true)
  })
})
