// @vitest-environment jsdom
/**
 * OA 立案演练：12 步轨迹必须**按真实耗时走一遍**。
 *
 * ## 为什么非测不可
 *
 * 这段原来是一次性铺满的（后端 1.3s 回来就整屏 12/12），现场主持人想讲「先登录、
 * 再校验归属、建卷、跑利冲、等所内审核」时画面早就结束了。现在它按每行自带的 ms
 * 推进，所以有三个性质必须钉住：
 * 1. 没走完不许露后面的行，也不许提前盖章；
 * 2. 暂停要真的停住（讲慢了能按住）；
 * 3. 跳过要能一步推到终态（讲快了不用等）。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { setDemoPace } from '../demo-mode'
import { OaSiteMock, type OaLogLine } from './OaSiteMock'

/** 300 + 200 + 100 = 600ms 全程，方便用短时间断言 */
const LOG: OaLogLine[] = [
  { stage: '登录', message: '使用主办律师本人凭证登录 OA', ms: 300, ok: true },
  { stage: '建卷', message: '创建项目：03 民商事 / 0301 一审', ms: 200, ok: true },
  { stage: '完成', message: '会话结束 · 案号已回写系统', ms: 100, ok: true },
]

const STAGES = [{ label: '案件阶段', value: '0301 一审' }]

function renderMock(over: Partial<React.ComponentProps<typeof OaSiteMock>> = {}) {
  return render(
    <OaSiteMock site="某律所OA" stages={STAGES} log={LOG} caseNumber="OA-2026-0418" running done={false} {...over} />,
  )
}

beforeEach(() => {
  vi.useFakeTimers()
  // 下面的时间断言都是「正常档」的等价断言；显式钉住，避免 jsdom 端口/存储差异改变默认档位
  setDemoPace('normal')
})

afterEach(() => {
  vi.useRealTimers()
})

describe('OaSiteMock：12 步按真实耗时播完再盖章', () => {
  it('按每行 ms 逐行露出，走完才出现「立项审核通过」盖章条', () => {
    renderMock()
    const stepCount = () => screen.getByText(/\d\/3 步/).textContent ?? ''

    expect(stepCount()).toContain('0/3')
    expect(screen.queryByText(/立项审核通过/)).toBeNull()

    act(() => {
      vi.advanceTimersByTime(320)
    })
    expect(stepCount()).toContain('1/3')
    expect(screen.getByText('使用主办律师本人凭证登录 OA')).toBeTruthy()
    expect(screen.queryByText('创建项目：03 民商事 / 0301 一审')).toBeNull()

    act(() => {
      vi.advanceTimersByTime(200)
    })
    expect(stepCount()).toContain('2/3')

    // 差最后一行时仍不许盖章
    act(() => {
      vi.advanceTimersByTime(60)
    })
    expect(screen.queryByText(/立项审核通过/)).toBeNull()

    act(() => {
      vi.advanceTimersByTime(40)
    })
    expect(stepCount()).toContain('3/3')
    expect(screen.getByText(/立项审核通过/)).toBeTruthy()
    expect(screen.getByText('OA-2026-0418')).toBeTruthy()
  })

  it('暂停真的停住，继续后接着走完', () => {
    renderMock()
    act(() => {
      vi.advanceTimersByTime(320)
    })
    fireEvent.click(screen.getByRole('button', { name: '暂停' }))

    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(screen.getByText(/1\/3 步/)).toBeTruthy()
    expect(screen.queryByText(/立项审核通过/)).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '继续' }))
    act(() => {
      vi.advanceTimersByTime(1_000)
    })
    expect(screen.getByText(/3\/3 步/)).toBeTruthy()
    expect(screen.getByText(/立项审核通过/)).toBeTruthy()
  })

  it('慢放档：时长整体 ×2，推进粒度仍是 100ms（帧率不掉一半）', () => {
    setDemoPace('slow')
    renderMock()
    const stepCount = () => screen.getByText(/\d\/3 步/).textContent ?? ''

    // 第一行边界 300×2 = 600ms；差 100ms 时仍一行不出
    act(() => {
      vi.advanceTimersByTime(500)
    })
    expect(stepCount()).toContain('0/3')
    act(() => {
      vi.advanceTimersByTime(100)
    })
    expect(stepCount()).toContain('1/3')

    // 两个行边界之间的 200ms 在慢放下变 400ms，但仍是 100ms 一跳地走到
    act(() => {
      vi.advanceTimersByTime(400)
    })
    expect(stepCount()).toContain('2/3')

    // 全程 600×2 = 1200ms：盖章条出现，屏幕上的全程秒数同源变 1.2s
    act(() => {
      vi.advanceTimersByTime(200)
    })
    expect(stepCount()).toContain('3/3')
    expect(screen.getByText('全程 1.2s')).toBeTruthy()
    expect(screen.getByText(/立项审核通过/)).toBeTruthy()
  })

  it('「跳过」一步推到终态，且显示的是算出来的全程秒数', () => {
    renderMock()
    fireEvent.click(screen.getByRole('button', { name: '跳过' }))
    expect(screen.getByText(/3\/3 步/)).toBeTruthy()
    expect(screen.getByText(/立项审核通过/)).toBeTruthy()
    // 全程 = 300+200+100，写死成别处某个数字就会在这里红
    expect(screen.getByText('全程 0.6s')).toBeTruthy()
  })

  it('没点「派 BOT」之前不自己开演（不剧透）', () => {
    renderMock({ running: false, done: false })
    act(() => {
      vi.advanceTimersByTime(5_000)
    })
    expect(screen.getByText(/0\/3 步/)).toBeTruthy()
    expect(screen.getByText(/待命中/)).toBeTruthy()
  })
})
