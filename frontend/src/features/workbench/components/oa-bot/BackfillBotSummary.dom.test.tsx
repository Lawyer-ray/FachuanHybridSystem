// @vitest-environment jsdom
/**
 * OA 回填机器人「这一轮跑到哪了」的进度展示。
 *
 * ## 为什么单独测这一块
 *
 * 现场出过一次事故：任务入队了，但演示队列的执行器没在跑，弹窗里是一条 **0% 静止
 * 进度条**——谁也分不清它是在排队还是在动。所以这里钉三条：
 * 1. 总数还没数出来（`total_count = 0`）时画**流动条**，不能是一条死的 0%；
 * 2. 这种情况下要**明说**可能在等什么（worker 没起是最常见的原因）；
 * 3. 总数已知时回到真实百分比，别再流动。
 */

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { BackfillBotSummary } from './BackfillBotSummary'

const EMPTY_SUMMARY = {
  filled_count: 0,
  matched_count: 0,
  multiple_count: 0,
  not_found_count: 0,
  error_count: 0,
  processed_count: 0,
  total_count: 0,
}

describe('BackfillBotSummary：进度条要能分清「排队」与「卡死」', () => {
  it('total_count 还没数出来时画流动条，并提示可能是 worker 没起', () => {
    render(
      <BackfillBotSummary
        lastRunAt="2026-12-02T10:00:00+08:00"
        lastSummary={EMPTY_SUMMARY}
        activeSession={{
          session_id: 1,
          status: 'pending',
          progress_message: '机器人同步任务已入队，等待执行',
          processed_count: 0,
          total_count: 0,
          error_message: '',
          summary: {},
        }}
      />,
    )
    expect(screen.getByRole('progressbar', { name: /尚无可计算的百分比/ })).toBeTruthy()
    expect(screen.getByText(/make demo-worker/)).toBeTruthy()
  })

  it('总数已知时按真实百分比画条（不再是流动条）', () => {
    render(
      <BackfillBotSummary
        lastRunAt=""
        lastSummary={EMPTY_SUMMARY}
        activeSession={{
          session_id: 2,
          status: 'running',
          progress_message: '第 6/12 条',
          processed_count: 6,
          total_count: 12,
          error_message: '',
          summary: {},
        }}
      />,
    )
    const bar = screen.getByRole('progressbar', { name: '同步进度' })
    expect(bar.getAttribute('aria-valuenow')).toBe('50')
    expect(screen.queryByText(/make demo-worker/)).toBeNull()
  })

  it('空闲时不出进度块（不占屏、不误导）', () => {
    const { container } = render(
      <BackfillBotSummary lastRunAt="" lastSummary={EMPTY_SUMMARY} activeSession={null} />,
    )
    expect(container.querySelector('[role="progressbar"]')).toBeNull()
  })
})
