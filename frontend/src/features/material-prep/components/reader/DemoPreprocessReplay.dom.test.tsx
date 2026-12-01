// @vitest-environment jsdom
/**
 * 预处理演练条的节奏与可控性契约。
 *
 * ## 为什么非测不可
 *
 * 这一段的第一版按 1.5s/帧推进，主持人话没说完画面就跳走了（现场真实反馈）。
 * 改成 4.5s/6s/8s 之后，三个性质必须被钉住，否则下次调参又会悄悄把节奏调回去：
 * 1. 每帧的停留时长就是台词长度，不能自己缩水；
 * 2. 「暂停」要真的停住，且**继续时接着剩余时间走**（不能白送主持人一整帧）；
 * 3. 点胶囊要能直接跳到那一帧并停住（回看某一步不用整段重播）。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoPreprocessReplay } from './DemoPreprocessReplay'

function renderStrip() {
  const callbacks = { onFocusSeg: vi.fn(), onOpenEngineDisagreements: vi.fn(), onOpenMeta: vi.fn() }
  render(<DemoPreprocessReplay {...callbacks} />)
  return callbacks
}

/** 当前帧标题（条上最左那个粗体） */
function currentLabel(): string {
  return screen.getByRole('status').querySelector('.font-semibold')?.textContent ?? ''
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DemoPreprocessReplay：慢到能讲、能停、能跳', () => {
  it('按 4.5s / 6s / 8s 推进，终点帧停住不再自动走', () => {
    renderStrip()
    expect(currentLabel()).toContain('收到 45 页乱序扫描件')

    act(() => {
      vi.advanceTimersByTime(4_499)
    })
    expect(currentLabel()).toContain('收到 45 页乱序扫描件')

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(currentLabel()).toContain('双引擎纠偏旋正')

    act(() => {
      vi.advanceTimersByTime(6_000)
    })
    expect(currentLabel()).toContain('自动分段')

    act(() => {
      vi.advanceTimersByTime(8_000)
    })
    expect(currentLabel()).toContain('行级分歧人工复核')

    // 终点：再等半分钟也停在原地（后面要留给主持人自己讲完再按空格）
    act(() => {
      vi.advanceTimersByTime(30_000)
    })
    expect(currentLabel()).toContain('行级分歧人工复核')
  })

  it('暂停真的停住，继续时只走剩余时间', () => {
    renderStrip()
    act(() => {
      vi.advanceTimersByTime(2_000)
    })
    fireEvent.click(screen.getByRole('button', { name: '暂停自动演练' }))

    // 暂停后放 30s 也不许换帧
    act(() => {
      vi.advanceTimersByTime(30_000)
    })
    expect(currentLabel()).toContain('收到 45 页乱序扫描件')

    fireEvent.click(screen.getByRole('button', { name: '继续自动演练' }))
    // 第一帧共 4.5s，已经走过 2s → 再走 2.5s 就该换帧
    act(() => {
      vi.advanceTimersByTime(2_499)
    })
    expect(currentLabel()).toContain('收到 45 页乱序扫描件')

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(currentLabel()).toContain('双引擎纠偏旋正')
  })

  it('点胶囊直接跳到那一帧并停住', () => {
    renderStrip()
    fireEvent.click(screen.getByRole('button', { name: /回到 3\/4/ }))
    expect(currentLabel()).toContain('自动分段')

    // 跳过去之后是暂停态：不许自己再往下走
    act(() => {
      vi.advanceTimersByTime(20_000)
    })
    expect(currentLabel()).toContain('自动分段')
    expect(screen.getByRole('button', { name: '继续自动演练' })).toBeTruthy()
  })

  it('「立即自动分段」把第一帧的等待直接跳过去', () => {
    const { onOpenMeta } = renderStrip()
    fireEvent.click(screen.getByRole('button', { name: /立即自动分段/ }))
    expect(currentLabel()).toContain('双引擎纠偏旋正')
    expect(onOpenMeta).not.toHaveBeenCalled()
  })
})
