// @vitest-environment jsdom
/**
 * 「法院短信 → 转发服务器 → 逐段解析」动画的四条硬边界。
 *
 * 这段动画只做展示（不发请求、不写库），但它有四处**现场会踩到**的行为，必须钉住：
 * 1. `playing=false` 时不演（弹窗没开就空转是纯浪费）；
 * 2. `prefers-reduced-motion: reduce` 命中就**立刻**交回成功态，不排任何定时器；
 * 3. 点面板任意处 = 跳过动画到终态（现场永远留一条退路），且不会重复回调；
 * 4. 正常播放走完三段后自己 `onSettled()`，并把五段解析逐段点亮。
 *
 * 用假定时器推进，断言的是「什么时候发生什么」，不是像素。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { SmsIngestFlow } from './SmsIngestFlow'

const STAGES = ['拆分', '识别', '归位', '命名', '通知'] as const
const SMS = '【法院】您有一份开庭传票，请查收。'

function renderFlow(over: Partial<Parameters<typeof SmsIngestFlow>[0]> = {}) {
  const onSettled = vi.fn()
  const utils = render(
    <SmsIngestFlow smsText={SMS} stages={[...STAGES]} playing onSettled={onSettled} {...over} />,
  )
  return { onSettled, ...utils }
}

/** 把 matchMedia 换成「命中 reduced-motion」的假实现 */
function stubReducedMotion(match: boolean) {
  const impl = () => ({
    matches: match,
    media: '(prefers-reduced-motion: reduce)',
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })
  vi.stubGlobal('matchMedia', vi.fn(impl))
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('SmsIngestFlow：短信通知链路演示', () => {
  it('不播时不排定时器，直接停在完成态', () => {
    vi.useFakeTimers()
    const { onSettled } = renderFlow({ playing: false })
    expect(screen.getByText('处理完成')).toBeTruthy()
    // 没播就没落字：正文停在占位，服务端读数停在终态
    expect(screen.getByText('正在接收…')).toBeTruthy()
    expect(screen.getByText(`已处理 ${STAGES.length} 段`)).toBeTruthy()
    act(() => vi.advanceTimersByTime(60_000))
    expect(onSettled).not.toHaveBeenCalled()
  })

  it('命中 reduced-motion 就立刻交回成功态，不排队任何动画', () => {
    stubReducedMotion(true)
    const { onSettled } = renderFlow()
    expect(onSettled).toHaveBeenCalledTimes(1)
    expect(screen.getByText('处理完成')).toBeTruthy()
    expect(screen.getByText(`已处理 ${STAGES.length} 段`)).toBeTruthy()
  })

  it('正常播放：手机接收 → 自动转发 → 逐段解析 → 交回成功态', () => {
    stubReducedMotion(false)
    vi.useFakeTimers()
    const { onSettled } = renderFlow()

    // 第一拍：手机在接收，正文还是占位
    expect(screen.getByText('手机收到新短信')).toBeTruthy()
    expect(screen.getByText('正在接收…')).toBeTruthy()
    expect(screen.getByText('等待接收')).toBeTruthy()

    // 洗完正文那一拍
    act(() => vi.advanceTimersByTime(1000))
    expect(screen.getByText(SMS)).toBeTruthy()

    // 进入转发
    act(() => vi.advanceTimersByTime(2000))
    expect(screen.getByText('自动转发到服务器')).toBeTruthy()
    expect(screen.getByText('接收中…')).toBeTruthy()

    // 五段逐段解析：进度文案跟着走
    act(() => vi.advanceTimersByTime(2500))
    expect(screen.getByText('服务器解析与归位')).toBeTruthy()
    expect(screen.getByText(/已接收 · 解析 \d+\/5/)).toBeTruthy()

    // 走完 → 回调一次，进入完成态
    act(() => vi.advanceTimersByTime(10_000))
    expect(onSettled).toHaveBeenCalledTimes(1)
    expect(screen.getByText('处理完成')).toBeTruthy()
    expect(screen.getByText(`已处理 ${STAGES.length} 段`)).toBeTruthy()
  })

  it('点一下面板 = 跳过动画到终态，且只回调一次', () => {
    stubReducedMotion(false)
    vi.useFakeTimers()
    const { onSettled } = renderFlow()

    fireEvent.click(screen.getByLabelText('短信通知链路演示'))
    expect(onSettled).toHaveBeenCalledTimes(1)
    expect(screen.getByText('处理完成')).toBeTruthy()

    // 再点一次不该重复回调（settledRef 守门），计时器也不会把它推回去
    fireEvent.click(screen.getByLabelText('短信通知链路演示'))
    act(() => vi.advanceTimersByTime(60_000))
    expect(onSettled).toHaveBeenCalledTimes(1)
  })
})
