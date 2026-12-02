// @vitest-environment jsdom
/**
 * 第 15 步「自动归档」演出条契约测试。
 *
 * ## 为什么非测不可
 *
 * 这一段是**自己会动**、而且动到最后会**替主持人点一次提交**。三类事故都很难在台上救：
 * 1. 数错件数（少推一件 = 观众盯着一个「写入中」的空行听你讲完）；
 * 2. 自动提交跑两次（回执被刷两遍，看起来像重复归档）；
 * 3. 减少动效模式下还自动点击（未经请求的动作，无障碍上不可接受）。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ArchiveProductsPanel, type ArchiveProduct } from './ArchiveProductsPanel'

const FILES: ArchiveProduct[] = [
  { name: '1-案卷封面.docx', size_bytes: 14_000, is_final_pdf: false },
  { name: '2-结案归档登记表.docx', size_bytes: 16_000, is_final_pdf: false },
  { name: '3-案卷目录.docx', size_bytes: 12_000, is_final_pdf: false },
  { name: '4-案卷材料.pdf', size_bytes: 891_000, is_final_pdf: false },
  { name: '5-Final案卷材料.pdf', size_bytes: 1_068_000, is_final_pdf: true },
]

function renderPanel(over: Partial<React.ComponentProps<typeof ArchiveProductsPanel>> = {}) {
  const onSubmit = vi.fn()
  const utils = render(
    <ArchiveProductsPanel
      files={FILES}
      oaCaseNumber="OA-2026-0418"
      submitting={false}
      onSubmit={onSubmit}
      onOpenFinalPdf={vi.fn()}
      {...over}
    />,
  )
  return { ...utils, onSubmit }
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('ArchiveProductsPanel：自动归档演出', () => {
  it('逐件推出，全部落地后自动提交一次', () => {
    const { onSubmit } = renderPanel()
    expect(screen.getByText('自动生成归档产物 0/5…')).toBeTruthy()

    act(() => {
      vi.advanceTimersByTime(460)
    })
    expect(screen.getByText('自动生成归档产物 1/5…')).toBeTruthy()

    // 还没铺满时不许提交：否则观众看到的是「结论先到、过程后到」
    act(() => {
      vi.advanceTimersByTime(1_000)
    })
    expect(onSubmit).not.toHaveBeenCalled()

    act(() => {
      vi.advanceTimersByTime(1_000)
    })
    expect(onSubmit).not.toHaveBeenCalled()

    act(() => {
      vi.advanceTimersByTime(600)
    })
    expect(screen.getByText('自动生成完成 · 等待推送律所 OA')).toBeTruthy()
    expect(onSubmit).toHaveBeenCalledTimes(1)
  })

  it('点「跳过」立刻铺满并当场提交，且只提交一次', () => {
    const { onSubmit } = renderPanel()
    fireEvent.click(screen.getByRole('button', { name: '跳过' }))
    expect(onSubmit).toHaveBeenCalledTimes(1)

    // 残余定时器不许再触发第二次提交
    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(onSubmit).toHaveBeenCalledTimes(1)
    // 这里没给 result，所以文案只能停在「已生成、等推送」——回执那句要等后端真返回
    expect(screen.getByText('自动生成完成 · 等待推送律所 OA')).toBeTruthy()
  })

  it('演到一半手点「立即提交」不会二次提交（排队中的自动提交要被拦掉）', () => {
    const { onSubmit } = renderPanel()
    act(() => {
      vi.advanceTimersByTime(1_000)
    })
    expect(onSubmit).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: /立即提交/ }))
    expect(onSubmit).toHaveBeenCalledTimes(1)

    // 关键：把后面所有定时器都放完，自动提交也不许再补一枪
    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(onSubmit).toHaveBeenCalledTimes(1)
  })

  it('减少动效时直接铺满、不自动提交（替用户点按钮不是装饰）', () => {
    vi.stubGlobal('matchMedia', (q: string) => ({
      matches: q.includes('reduce'),
      media: q,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
      onchange: null,
    }))
    const { onSubmit } = renderPanel()
    expect(screen.getByText('自动生成完成 · 等待推送律所 OA')).toBeTruthy()
    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('回执落地后卡片文案转为「已推送」，按钮变「重新提交」', () => {
    const { onSubmit } = renderPanel({
      result: {
        success: true,
        action: 'oa_archive_submit',
        elapsed_ms: 1223,
        summary: '已推送 5 类归档包至律所 OA',
        receipt: 'OA-ARCH-2026-0418-01',
        archive_records: FILES.map((f) => ({ name: f.name, size_kb: 14, is_final_pdf: f.is_final_pdf })),
      },
    })
    // 真实顺序是「先铺满产物 → 自动提交 → 回执回来」，所以这里把动画走完再断言
    act(() => {
      vi.advanceTimersByTime(5_000)
    })
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(screen.getByText('归档包已推送，回执已留痕')).toBeTruthy()
    expect(screen.getByText('OA-ARCH-2026-0418-01')).toBeTruthy()
    expect(screen.getByRole('button', { name: /重新提交/ })).toBeTruthy()
    // 回执块只给一行汇总，不重列 5 个文件名
    expect(screen.getByText(/含 5 类产物/)).toBeTruthy()
    expect(screen.queryAllByText('1-案卷封面.docx')).toHaveLength(1)
  })
})
