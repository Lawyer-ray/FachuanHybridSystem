// @vitest-environment jsdom
/**
 * QuickCapture 的重试契约（jsdom）。
 *
 * 组件要把「这批候选上一次**写进去过没有**」告诉策略（`retry`）：案件日志域据此
 * 跳过建日志，否则每次重试都会在时间轴上多出一条用户没写过的记录。这条链子跨了
 * 组件与策略两层，策略自己的单测看不到，所以在组件这一层钉住。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({ toast: { info: vi.fn(), success: vi.fn(), warning: vi.fn(), error: vi.fn() } }))

const captured = vi.hoisted(() => ({
  onConfirmText: null as null | ((rows: unknown[]) => Promise<number>),
}))

vi.mock('@/features/document-recognition', () => ({
  preloadRecognizeDialog: vi.fn(),
  fileRejectReason: () => null,
  RecognizeDialogLazy: (props: { onConfirmText: (rows: unknown[]) => Promise<number> }) => {
    captured.onConfirmText = props.onConfirmText
    return <div data-testid="recognize-dialog-stub" />
  },
}))

import { QuickCapture } from './QuickCapture'
import type { CaptureStrategy } from './types'

function row(key: string) {
  // 组件只透传候选行，这里给最小形状即可（策略在测试里是桩）
  return { key, content: key, label: key, reminderType: 'hearing', dueLocal: '2026-12-20T09:30', contextText: '' }
}

function strategy(overrides: Partial<CaptureStrategy> = {}): CaptureStrategy {
  return {
    placeholder: '记一句',
    submitLabel: '记下',
    parse: async () => [row('a'), row('b')] as never,
    savePlainText: () => Promise.resolve(true),
    saveDatedRows: vi.fn(async () => ({ created: 0, failedKeys: [] })),
    datedSavedText: (n) => `写入 ${n} 条`,
    partialSavedText: (c, f) => `${c} 条写入，${f} 条未写入`,
    ...overrides,
  }
}

beforeEach(() => {
  captured.onConfirmText = null
})

describe('QuickCapture · 重试契约', () => {
  it('首次写入 retry=false；部分失败后重试 retry=true（策略据此不再重复建主记录）', async () => {
    const saveDatedRows = vi.fn(
      async (_rows: unknown[], _text: string, _opts: { retry: boolean }) => ({ created: 1, failedKeys: ['b'] }),
    )
    render(<QuickCapture strategy={strategy({ saveDatedRows })} onSaved={vi.fn()} />)

    fireEvent.change(screen.getByPlaceholderText('记一句'), { target: { value: '收到传票' } })
    fireEvent.click(screen.getByRole('button', { name: '记下' }))
    await waitFor(() => expect(captured.onConfirmText).not.toBeNull())

    const confirm = captured.onConfirmText!
    expect(await confirm([row('a'), row('b')])).toBe(1)
    expect(saveDatedRows.mock.calls[0]![2]).toEqual({ retry: false })

    // 重试：只剩没写进去的那行，且必须告诉策略「上一批已经写过一条」
    await confirm([row('b')])
    expect(saveDatedRows.mock.calls[1]![2]).toEqual({ retry: true })
  })

  it('整批全失败时重试 retry 仍为 false——那次什么都没落库，主记录要重做', async () => {
    const saveDatedRows = vi.fn(
      async (_rows: unknown[], _text: string, _opts: { retry: boolean }) => ({ created: 0, failedKeys: ['a', 'b'] }),
    )
    render(<QuickCapture strategy={strategy({ saveDatedRows })} onSaved={vi.fn()} />)

    fireEvent.change(screen.getByPlaceholderText('记一句'), { target: { value: '收到传票' } })
    fireEvent.click(screen.getByRole('button', { name: '记下' }))
    await waitFor(() => expect(captured.onConfirmText).not.toBeNull())

    const confirm = captured.onConfirmText!
    await confirm([row('a'), row('b')])
    await confirm([row('a'), row('b')])
    expect(saveDatedRows.mock.calls[1]![2]).toEqual({ retry: false })
  })
})
