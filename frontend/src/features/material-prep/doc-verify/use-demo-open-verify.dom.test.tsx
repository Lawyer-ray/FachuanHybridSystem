// @vitest-environment jsdom
/**
 * `?demoOpenVerify=1` → 自动打开「回传件待核对」弹窗（jsdom + MemoryRouter）。
 *
 * 这条链路的入口在后端：`seed_demo_match.py` 把首页机器人卡汇报的第一项写成
 * `/material-prep?demoOpenVerify=1`，前端如果没人认这个参数，点进去就只是落在收件箱，
 * 红标还得律师自己找。本文件锁四件事：
 *
 * 1. **演示栈 + 有货**才弹，弹完把参数用 **replace** 从 URL 摘掉（刷新不会又弹）；
 * 2. **非演示栈**完全不动：不弹、参数原样留在 URL 上（正常办案路径一格不变）；
 * 3. **0 份不弹也不摘**：取数未落或确实没有待裁决件时，摘早了数据晚到就再也不会弹；
 * 4. 摘参数只摘这一个键，`stage` 等其它参数原样保留。
 *
 * 入口组件自身的点击 / 置灰行为由 `PendingEntry.dom.test.tsx` 锁，这里只锁参数消费。
 */
import { type ReactNode } from 'react'
import { renderHook } from '@testing-library/react'
import { MemoryRouter, useLocation, useNavigationType } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

/** `isDemoStack()` 按端口 / sessionStorage 判演示栈；测试里直接拨开关。 */
const demoModeMock = vi.hoisted(() => ({ isDemoStack: vi.fn(() => true) }))
vi.mock('@/features/demo', () => ({ isDemoStack: demoModeMock.isDemoStack }))

import { DEMO_OPEN_VERIFY_PARAM, useDemoOpenVerify } from './use-demo-open-verify'

/** 记录当前 URL search 与最近一次导航类型（`REPLACE` = 没新增历史记录） */
const routeRef: { search: string; navType: string } = { search: '', navType: '' }
function RouteProbe() {
  const loc = useLocation()
  routeRef.search = loc.search
  routeRef.navType = useNavigationType()
  return null
}

function setup(initialEntry: string, pendingCount: number) {
  const setOpen = vi.fn()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <MemoryRouter initialEntries={[initialEntry]}>
      <RouteProbe />
      {children}
    </MemoryRouter>
  )
  const utils = renderHook(
    (props: { pendingCount: number }) => useDemoOpenVerify(props.pendingCount, setOpen),
    { wrapper, initialProps: { pendingCount } },
  )
  return { ...utils, setOpen }
}

beforeEach(() => {
  vi.clearAllMocks()
  demoModeMock.isDemoStack.mockReturnValue(true)
  routeRef.search = ''
  routeRef.navType = ''
})

describe('useDemoOpenVerify：参数名与后端汇报行同源', () => {
  it('就是 seed_demo_match.py 里那个 demoOpenVerify', () => {
    // 改这里等于改后端写死的汇报行链接，两边必须一起动
    expect(DEMO_OPEN_VERIFY_PARAM).toBe('demoOpenVerify')
  })
})

describe('useDemoOpenVerify：演示栈 + 有货', () => {
  it('弹窗打开，参数用 replace 摘掉（不新增历史记录）', () => {
    const { setOpen } = setup('/material-prep?demoOpenVerify=1', 1)

    expect(setOpen).toHaveBeenCalledWith(true)
    expect(routeRef.search).toBe('')
    // REPLACE 而不是 PUSH：地址栏里不该多出一条「弹过窗」的历史
    expect(routeRef.navType).toBe('REPLACE')
  })

  it('摘掉之后再刷新式重算（pendingCount 变化）不会又弹', () => {
    const { setOpen, rerender } = setup('/material-prep?demoOpenVerify=1', 1)
    expect(setOpen).toHaveBeenCalledTimes(1)

    rerender({ pendingCount: 3 })
    expect(setOpen).toHaveBeenCalledTimes(1)
  })

  it('只摘这一个键：stage 等其它参数原样保留', () => {
    setup('/material-prep?stage=todo&demoOpenVerify=1', 2)

    expect(routeRef.search).toBe('?stage=todo')
  })
})

describe('useDemoOpenVerify：非演示栈', () => {
  it('参数在也不弹，且参数原样留着（正常办案路径一格不动）', () => {
    demoModeMock.isDemoStack.mockReturnValue(false)
    const { setOpen } = setup('/material-prep?demoOpenVerify=1', 2)

    expect(setOpen).not.toHaveBeenCalled()
    expect(routeRef.search).toBe('?demoOpenVerify=1')
  })
})

describe('useDemoOpenVerify：0 份', () => {
  it('不弹也不摘参数；数据晚到（0 → 1）时才弹并摘掉', () => {
    const { setOpen, rerender } = setup('/material-prep?demoOpenVerify=1', 0)

    // 取数未落 / 确实没有待裁决件：不能弹空清单，也不能把参数提前吃掉
    expect(setOpen).not.toHaveBeenCalled()
    expect(routeRef.search).toBe('?demoOpenVerify=1')

    rerender({ pendingCount: 1 })
    expect(setOpen).toHaveBeenCalledWith(true)
    expect(routeRef.search).toBe('')
  })
})

describe('useDemoOpenVerify：没有参数', () => {
  it('完全不动作（不弹、URL 不动）', () => {
    const { setOpen } = setup('/material-prep?stage=todo', 2)

    expect(setOpen).not.toHaveBeenCalled()
    expect(routeRef.search).toBe('?stage=todo')
  })
})
