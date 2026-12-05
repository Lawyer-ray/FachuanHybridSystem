// @vitest-environment jsdom
/**
 * 过场卡的闸门（`use-act-card.ts`）——**卡不会自己消失**这条契约的守卫。
 *
 * 为什么单独一份：`ActCard.dom.test.tsx` 的「没人点就一直站着」只守着**组件**那一侧
 * （`ActCard` 自己没定时器）；真正会把卡收掉的是这里的闸门。2026-12-04 就是在这一层
 * 加了 `pacedMs(2400)` 自动散场，组件那份测试照样绿——于是现场变成「点『02 立案』，
 * 卡闪一下就自己跳进真机页面开演」（用户 2026-12-04、2026-12-06 两次实指同一件事）。
 * 所以这条契约必须**在闸门这一侧**也钉住。
 *
 * 另外三条是 `playAct` 赖以正确调度的前提，同样只在这一层成立：
 *
 * | 断言 | 钉的是 |
 * |:--|:--|
 * | 亮卡后 60 秒都没人点 → 卡还在、await 还挂着 | 节奏归主持人，不归定时器 |
 * | `dismiss` 发两次 → 只放行一次 | 放行两次 = 剧本连着往下跑两拍 |
 * | 新卡顶掉旧卡 → 旧的那个 await 先被放掉 | 悬挂 promise 会让上一幕永远停在卡上 |
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ACT_CARDS } from './cards'
import { useActCard } from './use-act-card'

const FIRST = ACT_CARDS[0]!
const SECOND = ACT_CARDS[1]!

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useActCard：幕前过场卡的闸门', () => {
  it('没人点就一直站着：60 秒后卡还在屏上，时长全归主持人', async () => {
    const { result } = renderHook(() => useActCard())

    let resolved = false
    act(() => {
      void result.current.show(FIRST).then(() => {
        resolved = true
      })
    })
    expect(result.current.card?.actId).toBe(FIRST.actId)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })

    expect(result.current.card?.actId, '卡被定时器自己收掉了——节奏就不归主持人了').toBe(FIRST.actId)
    expect(resolved, '自动散场把 playAct 的 await 放行了：这一幕会在没人点的情况下自己开演').toBe(false)
  })

  it('dismiss 幂等：点两下也只放行一次（否则剧本往下跑两拍）', async () => {
    const { result } = renderHook(() => useActCard())

    const onRelease = vi.fn()
    act(() => {
      void result.current.show(FIRST).then(onRelease)
    })

    act(() => {
      result.current.dismiss()
    })
    act(() => {
      result.current.dismiss()
    })

    await act(async () => {
      await Promise.resolve()
    })

    expect(result.current.card).toBeNull()
    expect(onRelease).toHaveBeenCalledTimes(1)
  })

  it('上一张还没散场就被新幕顶掉：旧的 await 先放掉，不留悬挂 promise', async () => {
    const { result } = renderHook(() => useActCard())

    const onFirst = vi.fn()
    act(() => {
      void result.current.show(FIRST).then(onFirst)
    })
    act(() => {
      void result.current.show(SECOND)
    })

    await act(async () => {
      await Promise.resolve()
    })

    expect(onFirst).toHaveBeenCalledTimes(1)
    expect(result.current.card?.actId).toBe(SECOND.actId)
  })
})
