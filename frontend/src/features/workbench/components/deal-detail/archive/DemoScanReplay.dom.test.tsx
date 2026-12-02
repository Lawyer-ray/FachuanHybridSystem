// @vitest-environment jsdom
/**
 * 「扫描导入」演出契约（归档工作台右栏）。
 *
 * 钉的都是台上真会翻车的四件事：
 * 1. 12 页必须一页不落地推完——少一页就是讲稿说「12 页」而屏幕停在 11/12；
 * 2. 第 7 页重复 / 第 9 页无文本层这两条消歧必须出现（它们是「人只复核两条」的落点）；
 * 3. 暂停后不许再动、继续后接着走、跳过立刻到终态；
 * 4. 减少动效下直接铺满终态，且不再有播放控件。
 *
 * 收尾的「n/n 齐备」取调用方传进来的 `totalItems`（= 清单 `total_count`），
 * 所以这里同时钉住「面板不自己另写一个数字」：传 20 就得显示 20/20。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoScanReplay } from './DemoScanReplay'

/** 与组件里 `SCAN_PAGE_MS` 同一个节拍（450ms）：这是演出节奏的契约，不是实现细节。 */
const SCAN_PAGE_MS = 450

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function advancePages(n: number) {
  for (let i = 0; i < n; i += 1) {
    act(() => {
      vi.advanceTimersByTime(SCAN_PAGE_MS)
    })
  }
}

describe('DemoScanReplay：扫描导入演出', () => {
  it('enabled=false 时整块不渲染（正常办案路径零成本）', () => {
    const { container } = render(<DemoScanReplay enabled={false} totalItems={15} />)
    expect(container.innerHTML).toBe('')
  })

  it('逐页推进：页数、两条消歧、收尾齐备句都对得上', () => {
    render(<DemoScanReplay enabled totalItems={15} />)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 0/12')).toBeTruthy()

    advancePages(1)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 1/12')).toBeTruthy()
    expect(screen.getByText('第 1 页 → 识别为：委托代理合同（0.98）→ 已归位到第 4 项')).toBeTruthy()

    advancePages(1)
    expect(screen.getByText('第 2 页 → 识别为：授权委托书（0.96）→ 已归位到第 5 项')).toBeTruthy()

    // 推到第 7 页：重复件不进清单，只留一行说明
    advancePages(5)
    expect(screen.getByText('第 7 页与已有电子件重复，已跳过')).toBeTruthy()
    expect(screen.queryByText(/回放结束：材料已识别并归位/)).toBeNull()

    // 推到第 9 页：无文本层转人工
    advancePages(2)
    expect(screen.getByText('第 9 页无文本层，转人工')).toBeTruthy()

    // 走完 12 页：终态句用的是调用方给的 totalItems
    advancePages(3)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    expect(screen.getByText('回放结束：材料已识别并归位（清单共 15 项，以左侧实际状态为准）')).toBeTruthy()
    expect(screen.getByText('第 12 页 → 识别为：办案质量监督卡（0.92）→ 已归位到第 19 项')).toBeTruthy()
  })

  it('暂停后不再推进，继续后接着走', () => {
    render(<DemoScanReplay enabled totalItems={15} />)
    advancePages(1)

    fireEvent.click(screen.getByRole('button', { name: '暂停' }))
    advancePages(3)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 1/12')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '继续' }))
    advancePages(1)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 2/12')).toBeTruthy()
  })

  it('跳过：立刻铺满终态，不等定时器', () => {
    render(<DemoScanReplay enabled totalItems={20} />)
    fireEvent.click(screen.getByRole('button', { name: '跳过' }))

    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    expect(screen.getByText('回放结束：材料已识别并归位（清单共 20 项，以左侧实际状态为准）')).toBeTruthy()
    expect(screen.getByText('第 7 页与已有电子件重复，已跳过')).toBeTruthy()
    expect(screen.getByText('第 9 页无文本层，转人工')).toBeTruthy()
  })

  it('减少动效：直接铺满终态，且没有播放控件', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    render(<DemoScanReplay enabled totalItems={15} />)

    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    expect(screen.getByText('回放结束：材料已识别并归位（清单共 15 项，以左侧实际状态为准）')).toBeTruthy()
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })
})
