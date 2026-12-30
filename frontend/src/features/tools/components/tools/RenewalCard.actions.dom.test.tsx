// @vitest-environment jsdom
/**
 * 首页「续封申请书」卡的**关联案件与历史留痕操作**（jsdom）。
 *
 * 为什么这些断言值得存在：这一片全是「点一下就真打后端」的动作，而它们的状态全在卡片
 * 本地，出错不会有任何报错——只会静默做错事：
 * - 「关联案件」决定这条留痕挂到哪个案子（历史里认不认得出、自动续封按谁归属）。
 *   关联与取消都必须真的改文案，否则律师以为换过了，实际留在上一个案子；
 * - 历史里「打开」要把留痕当时的 `case_id` 一起装回去（自动生成的记录本来就关联了案件，
 *   不带 case_id 就会被说成「未关联案件」）；
 * - 「发到传输助手」**不可撤销也不幂等**：同一份文书点两次就进两次传输助手。
 *   所以要点期间按钮必须禁用并显示「发送中…」，且成功后的话术只说「已提交投递」，
 *   不许说「已发到」（后台 worker 还没真的投递）；
 * - 到期提示只在留痕带 `next_due_date` 时才渲染，脏值由 `dueHint` 返回 null 兜住。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
// 演示种子案号（虚构，与 seed_demo_litigation.DEMO_CASE_NUMBER 同源）。
// 收在常量里只标记一次 privacy-allow，避免每个断言各带一条注释。
const DEMO_CASE_NO = '（2026）粤0112民初10427号'  // privacy-allow

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const featureMock = vi.hoisted(() => ({
  useRenewalDraft: vi.fn(),
  RenewalPreviewDialog: () => <div>预览弹窗</div>,
  RenewalCasePicker: ({ onPick, onCancel }: { onPick: (item: { id: number; label: string }) => void; onCancel: () => void }) => (
    <div>
      案件选择器
      <button type="button" onClick={() => onPick({ id: 406, label: `${DEMO_CASE_NO} · 恒晟五金` })}>
        选第一个案件
      </button>
      <button type="button" onClick={onCancel}>
        取消选案
      </button>
    </div>
  ),
  listRecords: vi.fn(),
  loadRecordDraft: vi.fn(),
  recordDownloadUrl: vi.fn(),
  deleteRecord: vi.fn(),
  sendRenewalToWechat: vi.fn<(recordId: number) => Promise<{ success: boolean; message: string; chat_id?: string; file_count?: number }>>(),
  dueHint: vi.fn(),
}))

vi.mock('@/features/preservation-renewal', () => featureMock)
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))

import { RenewalCard } from './RenewalCard'

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

function hookState(overrides: Record<string, unknown> = {}) {
  return {
    phase: 'idle',
    draft: null,
    error: null,
    progress: null,
    extract: vi.fn(),
    render: vi.fn(),
    update: vi.fn(),
    load: vi.fn(),
    reset: vi.fn(),
    ...overrides,
  }
}

function record(overrides: Record<string, unknown> = {}) {
  return {
    id: 3,
    original_names: ['裁定书.pdf'],
    status: 'success' as const,
    error_message: '',
    created_at: '2026-11-30T16:46:00Z',
    ...overrides,
  }
}

function findButton(label: RegExp): HTMLButtonElement {
  const btn = Array.from(document.querySelectorAll('button')).find((b) => label.test(b.textContent ?? ''))
  if (!btn) throw new Error(`找不到按钮：${label}`)
  return btn as HTMLButtonElement
}

beforeEach(() => {
  featureMock.listRecords.mockReset().mockResolvedValue({ items: [], total: 0 })
  featureMock.loadRecordDraft.mockReset()
  featureMock.recordDownloadUrl.mockReset()
  featureMock.deleteRecord.mockReset().mockResolvedValue(undefined)
  featureMock.sendRenewalToWechat.mockReset()
  featureMock.dueHint.mockReset()
  toastMock.success.mockReset()
  toastMock.error.mockReset()
  featureMock.useRenewalDraft.mockReturnValue(hookState())
})

describe('RenewalCard：关联案件', () => {
  it('默认写明「未关联案件」并提示法院联系人要手工核对', () => {
    render(<RenewalCard />, { wrapper })

    expect(screen.getByText('未关联案件（法院联系人需手工核对）')).toBeTruthy()
    expect(screen.queryByText('关联案件')).toBeTruthy()
  })

  it('点「关联案件」展开选择器，选中后文案带上案号与案件名', () => {
    render(<RenewalCard />, { wrapper })

    fireEvent.click(screen.getByText('关联案件'))
    expect(screen.getByText('案件选择器')).toBeTruthy()

    fireEvent.click(screen.getByText('选第一个案件'))

    expect(screen.getByText('关联案件：（2026）粤0112民初10427号 · 恒晟五金')).toBeTruthy()  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    // 选完即收起，不留一个已经没用的下拉占高度
    expect(screen.queryByText('案件选择器')).toBeNull()
  })

  it('「取消关联」把案件清掉（换案子时不能留着旧关联）', () => {
    render(<RenewalCard />, { wrapper })

    fireEvent.click(screen.getByText('关联案件'))
    fireEvent.click(screen.getByText('选第一个案件'))
    fireEvent.click(screen.getByText('取消关联'))

    expect(screen.getByText('未关联案件（法院联系人需手工核对）')).toBeTruthy()
  })

  it('选择器里点「取消」只收起下拉，不关联任何案件', () => {
    render(<RenewalCard />, { wrapper })

    fireEvent.click(screen.getByText('关联案件'))
    fireEvent.click(screen.getByText('取消选案'))

    expect(screen.queryByText('案件选择器')).toBeNull()
    expect(screen.getByText('未关联案件（法院联系人需手工核对）')).toBeTruthy()
  })

  it('带案件识别时把 case_id 一起传下去（留痕才挂得到案件上）', async () => {
    const extract = vi.fn()
    featureMock.useRenewalDraft.mockReturnValue(hookState({ extract }))
    const { container } = render(<RenewalCard />, { wrapper })

    fireEvent.click(screen.getByText('关联案件'))
    fireEvent.click(screen.getByText('选第一个案件'))
    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['a'], '裁定书.pdf')] } })

    await waitFor(() => expect(extract).toHaveBeenCalledTimes(1))
    expect(extract.mock.calls[0]![1]).toBe(406)
  })

  it('空选择不发起识别（用户点开文件框又清空时不该白跑一次后端）', async () => {
    const extract = vi.fn()
    featureMock.useRenewalDraft.mockReturnValue(hookState({ extract }))
    const { container } = render(<RenewalCard />, { wrapper })

    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [] } })

    await new Promise((r) => setTimeout(r, 10))
    expect(extract).not.toHaveBeenCalled()
  })
})

describe('RenewalCard：识别进度兜底', () => {
  it('进度还没回来时进度条有最小宽度、阶段文案说「准备中…」', () => {
    featureMock.useRenewalDraft.mockReturnValue(hookState({ phase: 'extracting', progress: null }))
    render(<RenewalCard />, { wrapper })

    expect(screen.getByText('准备中…')).toBeTruthy()
    // 宽度不能是 NaN% 或 0%（0% 会被当成"卡住了"）
    const bar = screen.getByTestId('renewal-progress').querySelector('[style]') as HTMLElement
    expect(bar.style.width).toBe('3%')
  })
})

describe('RenewalCard：历史留痕', () => {
  it('自动生成的记录带徽标，并显示到期提示', async () => {
    featureMock.dueHint.mockReturnValue({ days: 12, label: '剩 12 天', tone: 'soon' })
    featureMock.listRecords.mockResolvedValue({
      items: [record({ id: 5, auto_generated_at: '2026-11-01T00:00:00Z', next_due_date: '2026-12-12' })],
      total: 1,
    })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))

    expect(await screen.findByText('自动生成')).toBeTruthy()
    expect(screen.getByText('剩 12 天')).toBeTruthy()
    expect(featureMock.dueHint).toHaveBeenCalledWith('2026-12-12')
  })

  it('没有到期日的记录不渲染这一片（不显示「剩 NaN 天」）', async () => {
    featureMock.listRecords.mockResolvedValue({ items: [record({ next_due_date: null })], total: 1 })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))

    expect(await screen.findByText('裁定书.pdf')).toBeTruthy()
    expect(featureMock.dueHint).not.toHaveBeenCalled()
  })

  it('文件名全空时显示「（无文件名）」，状态标签按草稿/失败分别显示', async () => {
    featureMock.listRecords.mockResolvedValue({
      items: [
        record({ id: 1, original_names: [], status: 'draft' }),
        record({ id: 2, original_names: ['a.pdf'], status: 'failed' }),
      ],
      total: 2,
    })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))

    expect(await screen.findByText('（无文件名）')).toBeTruthy()
    expect(screen.getByText('已识别')).toBeTruthy()
    expect(screen.getByText('失败')).toBeTruthy()
  })

  it('点 X 关掉历史弹窗（弹窗必须自己关得上，不能逼人刷页面）', async () => {
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 1 })], total: 1 })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    expect(await screen.findByText('续封申请书 · 历史')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))

    await waitFor(() => expect(screen.queryByText('续封申请书 · 历史')).toBeNull())
  })

  it('只有「已生成」的记录才有下载与投递入口（草稿没有产物文件）', async () => {
    featureMock.listRecords.mockResolvedValue({
      items: [record({ id: 1, status: 'draft' })],
      total: 1,
    })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))

    expect(await screen.findByText('已识别')).toBeTruthy()
    expect(screen.queryByText('下载')).toBeNull()
    expect(screen.queryByText('发到传输助手')).toBeNull()
  })

  it('「打开」把留痕当时的 case_id 一起装回卡片（自动生成的记录不该被说成未关联）', async () => {
    const load = vi.fn()
    featureMock.useRenewalDraft.mockReturnValue(hookState({ load }))
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 7, case_id: 12 })], total: 1 })
    featureMock.loadRecordDraft.mockResolvedValue({ court_name: '示例法院' })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('打开'))

    await waitFor(() => expect(load).toHaveBeenCalledWith({ court_name: '示例法院' }))
    // 没有案件名时用「案件 {id}」兜底，不能显示成空
    expect(await screen.findByText('关联案件：案件 12')).toBeTruthy()
  })

  it('记录带案件名时优先用案件名', async () => {
    const load = vi.fn()
    featureMock.useRenewalDraft.mockReturnValue(hookState({ load }))
    featureMock.listRecords.mockResolvedValue({
      items: [record({ id: 7, case_id: 12, case_name: '恒晟五金诉雅居家具' })],
      total: 1,
    })
    featureMock.loadRecordDraft.mockResolvedValue({ court_name: '示例法院' })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('打开'))

    expect(await screen.findByText('关联案件：恒晟五金诉雅居家具')).toBeTruthy()
  })

  it('「下载」走一次性票据地址并在新标签打开', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 9 })], total: 1 })
    featureMock.recordDownloadUrl.mockResolvedValue('https://example.test/t?ticket=t')
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('下载'))

    await waitFor(() => expect(openSpy).toHaveBeenCalledWith('https://example.test/t?ticket=t', '_blank', 'noopener'))
    openSpy.mockRestore()
  })

  it('「删除」删掉后重新拉一次列表', async () => {
    featureMock.listRecords
      .mockResolvedValueOnce({ items: [record({ id: 4 })], total: 1 })
      .mockResolvedValueOnce({ items: [], total: 0 })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('删除'))

    await waitFor(() => expect(featureMock.deleteRecord).toHaveBeenCalledWith(4))
    await waitFor(() => expect(screen.getByText('还没有记录。')).toBeTruthy())
  })

  it('删除失败弹后端文案，列表保持原样', async () => {
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 4 })], total: 1 })
    featureMock.deleteRecord.mockRejectedValue(new Error('记录已被清理'))
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('删除'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('记录已被清理'))
    expect(screen.getByText('裁定书.pdf')).toBeTruthy()
  })
})

describe('RenewalCard：发到传输助手', () => {
  it('投递期间按钮禁用并显示「发送中…」（同一份文书不许进两次传输助手）', async () => {
    let release!: (value: { success: boolean; message: string; chat_id?: string; file_count?: number }) => void
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 9 })], total: 1 })
    featureMock.sendRenewalToWechat.mockImplementation(
      () => new Promise((resolve) => {
        release = resolve
      }),
    )
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    const send = await screen.findByText('发到传输助手')
    fireEvent.click(send)

    await waitFor(() => expect(screen.getByText('发送中…')).toBeTruthy())
    expect(findButton(/发送中…/).disabled).toBe(true)

    release({ success: true, message: '已入队', chat_id: '文件传输助手', file_count: 2 })
    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('已提交投递（后台发送） →「文件传输助手」，共 2 个文件'))
  })

  it('回执不带会话名与文件数时只说「已提交投递（后台发送）」', async () => {
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 9 })], total: 1 })
    featureMock.sendRenewalToWechat.mockResolvedValue({ success: true, message: '已入队' })
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('发到传输助手'))

    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('已提交投递（后台发送）'))
  })

  it('投递失败弹后端原因（例如微信没登录）', async () => {
    featureMock.listRecords.mockResolvedValue({ items: [record({ id: 9 })], total: 1 })
    featureMock.sendRenewalToWechat.mockRejectedValue(new Error('微信未登录，请先在桌面端扫码'))
    render(<RenewalCard />, { wrapper })

    fireEvent.click(findButton(/^历史$/))
    fireEvent.click(await screen.findByText('发到传输助手'))

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('微信未登录，请先在桌面端扫码'))
  })
})
