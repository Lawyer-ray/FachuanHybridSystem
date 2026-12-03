// @vitest-environment jsdom
/**
 * 关联案件选择器（jsdom）。
 *
 * 为什么这些断言值得存在：这个下拉是「可选」的——不选也能识别，所以它的失败不会
 * 被任何人发现，直到历史留痕挂错案件。要钉的三件事：
 * - 挂载即拉一屏在办案件（minLength=0）：律师多数场景手上就一个案子，不该先猜关键词；
 * - 空结果显示「可不关联直接识别」：没有这句话时，一个空下拉会被当成"加载失败"，
 *   律师只能关掉弹窗重来；
 * - 选项文案一定是「案号 · 案件名」，案号缺失时用「案件 N」兜底（不能渲染成
 *   `undefined · 名称`——留痕列表里那行就是律师唯一能认出这条记录的信息）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
// 演示种子案号（虚构，与 seed_demo_litigation.DEMO_CASE_NUMBER 同源）——
// 收在常量里只标记一次 privacy-allow。
const DEMO_CASE_NO = '（2026）粤0112民初10427号'  // privacy-allow

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const searchMock = vi.hoisted(() =>
  vi.fn<(kw: string, opts?: unknown) => Promise<Array<{ id: number; name: string; case_numbers?: string[] }>>>(
    async () => [],
  ),
)
vi.mock('@/features/document-recognition', () => ({
  searchCasesForBinding: (kw: string, opts?: unknown) => searchMock(kw, opts),
}))

import { RenewalCasePicker } from './RenewalCasePicker'

function wrap(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function renderPicker() {
  const onPick = vi.fn()
  const onCancel = vi.fn()
  const utils = render(wrap(<RenewalCasePicker onPick={onPick} onCancel={onCancel} />))
  return { ...utils, onPick, onCancel }
}

beforeEach(() => {
  searchMock.mockReset()
  searchMock.mockResolvedValue([])
})

describe('RenewalCasePicker', () => {
  it('挂载即用空关键词检索（不展开不该有请求，展开就要有一屏候选）', async () => {
    renderPicker()

    // 首帧还没有结果：显示「搜索中…」而不是空态，否则会闪一下「没有匹配的案件」
    expect(screen.getByText('搜索中…')).toBeTruthy()

    await waitFor(() => expect(searchMock).toHaveBeenCalled())
    expect(searchMock.mock.calls[0]?.[0]).toBe('')
    expect(searchMock.mock.calls[0]?.[1]).toMatchObject({ limit: 10 })
  })

  it('没有候选时明确说「可不关联直接识别」（空下拉不能被当成加载失败）', async () => {
    renderPicker()

    expect(await screen.findByText('没有匹配的案件，可不关联直接识别')).toBeTruthy()
    // 搜索结束后「搜索中…」必须消失，否则用户以为请求卡住了
    expect(screen.queryByText('搜索中…')).toBeNull()
  })

  it('选项按「案号 · 案件名」渲染，无权案号时退到「案件 N」', async () => {
    searchMock.mockResolvedValue([
      { id: 406, name: '恒晟五金诉雅居家具', case_numbers: [DEMO_CASE_NO] },
      { id: 407, name: '未编号案件', case_numbers: [] },
    ])
    renderPicker()

    expect(await screen.findByText(`${DEMO_CASE_NO} · 恒晟五金诉雅居家具`)).toBeTruthy()
    expect(screen.getByText('案件 407 · 未编号案件')).toBeTruthy()
  })

  it('点选项把 id 与展示名一起交给父级（只回存这两样，不存整条搜索结果）', async () => {
    searchMock.mockResolvedValue([{ id: 406, name: '恒晟五金诉雅居家具', case_numbers: [DEMO_CASE_NO] }])
    const { onPick } = renderPicker()

    fireEvent.click(await screen.findByText(`${DEMO_CASE_NO} · 恒晟五金诉雅居家具`))

    expect(onPick).toHaveBeenCalledWith({ id: 406, label: `${DEMO_CASE_NO} · 恒晟五金诉雅居家具` })
  })

  it('输入关键词后按新词重查，防抖值进检索函数', async () => {
    // 防抖是 250ms：用假定时器推进，别让单测真的等
    vi.useFakeTimers()
    renderPicker()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(searchMock).toHaveBeenCalledTimes(1)

    fireEvent.change(screen.getByPlaceholderText('搜案号 / 案件名 / 当事人'), { target: { value: '10427' } })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300)
    })

    expect(searchMock).toHaveBeenLastCalledWith('10427', expect.anything())
    vi.useRealTimers()
  })

  it('「取消」只收起选择器，不选任何案件', async () => {
    const { onCancel, onPick } = renderPicker()

    fireEvent.click(screen.getByText('取消'))

    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onPick).not.toHaveBeenCalled()
  })
})
