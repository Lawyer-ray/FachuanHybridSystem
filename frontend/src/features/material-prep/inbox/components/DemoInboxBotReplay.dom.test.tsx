// @vitest-environment jsdom
/**
 * 第 8 步「邮箱 BOT 入箱」动效条契约测试。
 *
 * ## 为什么钉这四条
 *
 * 这个组件的全部风险都在「什么时候有 DOM、什么时候没有」：
 * 1. 不带演示参数还渲染 → 正常办案路径上凭空多出一条条子（它挂在跨案件的待核对入口上，
 *    影响所有人）；
 * 2. 演完不交棒 → 红色「回传件待核对」弹窗永远不出现，第 8 步整站空转；
 * 3. 点「跳过」不交棒 → 同上，只是由观众手动触发；
 * 4. 定时器不收 → 弹窗被关掉几秒后又被残余定时器弹一次，现场观感是「它自己乱跳」。
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoInboxBotReplay } from './DemoInboxBotReplay'

function setSearch(search: string) {
  window.history.replaceState(null, '', search === '' ? '/' : `/${search}`)
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  setSearch('')
})

describe('DemoInboxBotReplay', () => {
  it('不带 ?demoOpenVerify=1 时零渲染（正常办案路径不受影响）', () => {
    const onFinished = vi.fn()
    render(<DemoInboxBotReplay pending suspended={false} onFinished={onFinished} />)
    expect(screen.queryByLabelText('邮箱 BOT 入箱演练进度')).toBeNull()
    act(() => {
      vi.advanceTimersByTime(6000)
    })
    expect(onFinished).not.toHaveBeenCalled()
  })

  it('带参数时逐帧推进，4 帧走完才交棒给真实弹窗', () => {
    setSearch('?demoOpenVerify=1')
    const onFinished = vi.fn()
    render(<DemoInboxBotReplay pending suspended={false} onFinished={onFinished} />)

    expect(screen.getByLabelText('邮箱 BOT 入箱演练进度')).toBeTruthy()
    expect(screen.getByText('收到回传邮件')).toBeTruthy()

    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(screen.getByText('识别为本案回传件 · 整包下载')).toBeTruthy()

    // 差 1ms 时还不该交棒：交棒早了观众看不到第 4 帧的「6 处缺陷」
    act(() => {
      vi.advanceTimersByTime(2999)
    })
    expect(onFinished).not.toHaveBeenCalled()

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(onFinished).toHaveBeenCalledTimes(1)
    expect(screen.queryByLabelText('邮箱 BOT 入箱演练进度')).toBeNull()
  })

  it('点「跳过」立即收束并交棒，且只交棒一次', () => {
    setSearch('?demoOpenVerify=1')
    const onFinished = vi.fn()
    render(<DemoInboxBotReplay pending suspended={false} onFinished={onFinished} />)

    fireEvent.click(screen.getByLabelText('跳过入箱演练'))
    expect(onFinished).toHaveBeenCalledTimes(1)
    expect(screen.queryByLabelText('邮箱 BOT 入箱演练进度')).toBeNull()

    // 残余定时器不许再交棒第二次
    act(() => {
      vi.advanceTimersByTime(6000)
    })
    expect(onFinished).toHaveBeenCalledTimes(1)
  })

  it('没有待裁决回传件时不演（避免空开一个假弹窗）', () => {
    setSearch('?demoOpenVerify=1')
    const onFinished = vi.fn()
    render(<DemoInboxBotReplay pending={false} suspended={false} onFinished={onFinished} />)
    act(() => {
      vi.advanceTimersByTime(6000)
    })
    expect(screen.queryByLabelText('邮箱 BOT 入箱演练进度')).toBeNull()
    expect(onFinished).not.toHaveBeenCalled()
  })
})
