// @vitest-environment jsdom
/**
 * 「扫描导入」演出契约（归档工作台）。
 *
 * 2026-12-03 改版后的分工：**面板只负责进度，内容由清单负责**。用户实指
 * 「不需要出现扫描文件的文案，有进度条就行，扫描到什么内容就自动出现在下面的清单里」，
 * 所以这里钉的是：
 * 1. 12 页必须一页不落地推完（讲稿说「12 页」，屏幕就得走到 12/12）；
 *    0. **没有进度条**：用户实指「扫描仪不需要进度条，请删掉」——只留 n/12 那行计数，
 *       别再把一条横条加回来（`role=progressbar` 一律不该出现）；
 * 2. 逐页结果**通过 `onFiled` 交给上层**（面板自己不再刷日志——第一、二条一起守的就是
 *    「面板里没有第 N 页识别为⋯⋯那种句子」）；
 * 3. 第 7 页重复 / 第 9 页无文本层**什么都不归位**（这是「人只复核两条」的落点）；
 * 4. 暂停后不动、继续后接着走、跳过立刻到终态；
 * 5. 减少动效下直接铺满终态，且不再有播放控件。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoScanReplay } from './DemoScanReplay'
import { toScanFileName, type ScanFiledState } from './scan-replay'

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

/** 收集每次进位后的归位结果（面板每推进一页回调一次） */
function spyFiled() {
  const seen: ScanFiledState[] = []
  return { onFiled: (s: ScanFiledState) => seen.push(s), seen, last: () => seen[seen.length - 1] }
}

describe('DemoScanReplay：扫描导入演出', () => {
  it('enabled=false 时整块不渲染（正常办案路径零成本），也不回调', () => {
    const { onFiled, seen } = spyFiled()
    const { container } = render(<DemoScanReplay enabled={false} onFiled={onFiled} />)
    expect(container.innerHTML).toBe('')
    expect(seen).toHaveLength(0)
  })

  it('只有进度条：面板里不许出现逐页识别文案', () => {
    render(<DemoScanReplay enabled />)
    advancePages(6)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 6/12')).toBeTruthy()
    // 旧版那串「第 N 页 → 识别为：X（0.98）→ 已归位到第 M 项」必须彻底消失
    expect(screen.queryByText(/已归位到第/)).toBeNull()
    expect(screen.queryByText(/识别为：/)).toBeNull()
    // 收尾句与「演示回放：识别结果为脚本预置」也不再往面板里塞
    expect(screen.queryByText(/回放结束/)).toBeNull()
    expect(screen.queryByText(/脚本预置/)).toBeNull()
  })

  it('逐页把归位结果交给上层：同一项多页会累积成多份材料', () => {
    const { onFiled, last } = spyFiled()
    render(<DemoScanReplay enabled onFiled={onFiled} />)
    const keys = () => [...(last()?.byItemNo.keys() ?? [])].sort((a, b) => a - b)

    expect(keys()).toEqual([])

    advancePages(1) // 第 1 页：委托代理合同 → 第 4 项
    expect(keys()).toEqual([4])
    expect([...(last()?.byItemNo.get(4) ?? [])]).toEqual([toScanFileName('委托代理合同')])

    advancePages(2) // 第 3 页：风险告知书 → 还是第 4 项（一项两份材料）
    expect([...(last()?.byItemNo.get(4) ?? [])]).toEqual([
      toScanFileName('委托代理合同'),
      toScanFileName('风险告知书'),
    ])
    expect(keys()).toEqual([4, 5])

    advancePages(2) // 第 4 页 → 第 8 项；第 5 页 → 第 11 项
    expect(keys()).toEqual([4, 5, 8, 11])
    expect(last()?.byItemNo.get(11)).toEqual([toScanFileName('证据目录')])

    // 第 7 页是重复件：只多第 6 项，重复页自己一项都不新增
    advancePages(2)
    expect(keys()).toEqual([4, 5, 6, 8, 11])
    // 第 9 页无文本层：只多第 9 项，那一页同样不归位
    advancePages(2)
    expect(keys()).toEqual([4, 5, 6, 8, 9, 11])
  })

  it('推到终态：12/12，且 9 个落点项都有材料', () => {
    const { onFiled, last } = spyFiled()
    render(<DemoScanReplay enabled onFiled={onFiled} />)
    advancePages(12)

    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    expect([...(last()?.byItemNo.keys() ?? [])].sort((a, b) => a - b)).toEqual([4, 5, 6, 8, 9, 11, 17, 18, 19])
    // 第 4 项两份、其余各一份 = 10 份材料（12 页里两页没归位）
    const total = [...(last()?.byItemNo.values() ?? [])].reduce((n, docs) => n + docs.length, 0)
    expect(total).toBe(10)
  })

  it('暂停后不再推进，继续后接着走', () => {
    render(<DemoScanReplay enabled />)
    advancePages(1)

    fireEvent.click(screen.getByRole('button', { name: '暂停' }))
    advancePages(3)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 1/12')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '继续' }))
    advancePages(1)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 2/12')).toBeTruthy()
  })

  it('跳过：立刻铺满终态，不等定时器', () => {
    const { onFiled, last } = spyFiled()
    render(<DemoScanReplay enabled onFiled={onFiled} />)
    fireEvent.click(screen.getByRole('button', { name: '跳过' }))

    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    expect(last()?.byItemNo.size).toBe(9)
  })

  it('减少动效：直接铺满终态，且没有播放控件', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    render(<DemoScanReplay enabled />)

    expect(screen.getByText('扫描仪 · 12 页 / 已识别 12/12')).toBeTruthy()
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })

  it('没有进度条：只剩一行计数（用户实指「扫描仪不需要进度条」）', () => {
    render(<DemoScanReplay enabled />)
    advancePages(3)
    expect(screen.getByText('扫描仪 · 12 页 / 已识别 3/12')).toBeTruthy()
    expect(screen.queryByRole('progressbar')).toBeNull()
  })
})
