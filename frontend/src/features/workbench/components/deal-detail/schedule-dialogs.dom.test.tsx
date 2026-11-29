// @vitest-environment jsdom
/**
 * 新增期限弹窗的接线测试（记日志已改为案件卡内联输入，请求形状见 case-log-capture.test.ts）。
 *
 * 钉住的是**请求形状**（后端字段名与二选一绑定），不是排版：
 * - 新增期限挂「委托」与挂「案件」分别只发 contract_id / case_id —— 后端对
 *   ReminderIn 的三选一有 CheckConstraint，多发一个 null 也算一次绑定尝试；
 * - 校验没过不许发请求。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  createReminder: vi.fn(),
  createCaseLog: vi.fn(),
  listReminderTypes: vi.fn(),
}))
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { AddDeadlineDialog } from './AddDeadlineDialog'

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{node}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listReminderTypes.mockResolvedValue([
    { value: 'hearing', label: '开庭' },
    { value: 'other', label: '其他' },
  ])
  api.createReminder.mockResolvedValue(undefined)
  api.createCaseLog.mockResolvedValue({ id: 1 })
})

describe('AddDeadlineDialog', () => {
  it('默认挂「整个委托」：只发 contract_id', async () => {
    const onSaved = vi.fn()
    wrap(
      <AddDeadlineDialog
        open
        contractId={7}
        cases={[{ id: 3, proc: '一审' }]}
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
    )

    fireEvent.change(screen.getByLabelText('期限内容'), { target: { value: '开庭' } })
    fireEvent.click(screen.getByRole('button', { name: '新增' }))

    await waitFor(() => expect(api.createReminder).toHaveBeenCalledTimes(1))
    const arg = api.createReminder.mock.calls[0]![0]
    expect(arg).toMatchObject({ contractId: 7, content: '开庭' })
    expect(arg).not.toHaveProperty('caseId')
    expect(onSaved).toHaveBeenCalled()
  })

  it('切到某个案件：只发 case_id，不再发 contract_id', async () => {
    wrap(
      <AddDeadlineDialog
        open
        contractId={7}
        cases={[{ id: 3, proc: '一审' }]}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText('期限归属'), { target: { value: 'case:3' } })
    fireEvent.change(screen.getByLabelText('期限内容'), { target: { value: '举证期限' } })
    fireEvent.click(screen.getByRole('button', { name: '新增' }))

    await waitFor(() => expect(api.createReminder).toHaveBeenCalledTimes(1))
    const arg = api.createReminder.mock.calls[0]![0]
    expect(arg).toMatchObject({ caseId: 3, content: '举证期限' })
    expect(arg).not.toHaveProperty('contractId')
  })

  it('类型下拉来自后端 /reminders/types（不在前端硬编码中文）', async () => {
    wrap(
      <AddDeadlineDialog open contractId={7} cases={[]} onClose={vi.fn()} onSaved={vi.fn()} />,
    )
    await waitFor(() => expect(api.listReminderTypes).toHaveBeenCalled())
    expect(await screen.findByRole('option', { name: '开庭' })).toBeTruthy()
  })
})
