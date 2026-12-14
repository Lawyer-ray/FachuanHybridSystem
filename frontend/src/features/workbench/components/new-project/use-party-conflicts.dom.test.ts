// @vitest-environment jsdom
/**
 * 新建项目对话框的利冲预查（`usePartyConflicts`）：四条硬口径。
 *
 * 1. **按立场分别查，一人一次**：委托人 / 受益人都算我方，只有对方当事人单列（后端
 *    `conflict/verdict.py` 同一口径）。两侧混成一批，后端只能回一个口径，结论必错一半；
 *    同侧的几个人合成一批更糟——后端按批只给一个合并结论，一个人命中冲突会让同侧
 *    其他人一起变红（「明明是我自己的案件怎么会有利冲」就是这么来的）。
 * 2. **缓存键是「立场 + 名字」**：结论是相对立场的。把「乙实业」从对方改成委托人之后，
 *    上一次查出的「冲突」不能继续贴在同一枚 chip 上——那是另一个问题的答案。所以对外
 *    只给当前立场下的结论，换身份 = 一次新查询。
 * 3. **600ms 防抖 + 同一（立场, 名字）只查一次**：项目名是一个字一个字打的，每敲一下都
 *    会重算当事人；没有这一层，打一行字要给 OA 打十几串串行查询。
 * 4. **没查成 ≠ 没冲突**：失败照原样记成「没查成」，绝不落成绿色结论；只有「登录态失效」
 *    这一种降级有明确下一步（扫码），且只自动提示一次，否则就是「弹窗→重查→弹窗」死循环。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ConflictSide } from '../../api/conflict'
import type { ConflictResultLike } from '../ConflictPanel'
import { CONFLICT_DEBOUNCE_MS, usePartyConflicts, type ConflictParty } from './use-party-conflicts'

type CheckConflicts = (names: string[], side: ConflictSide) => Promise<ConflictResultLike>

const BLOCK: ConflictResultLike = {
  verdict: 'block',
  advice: '命中在办案件，先别立项',
  total: 1,
  hits: [],
  degraded_reason: null,
}

const NONE: ConflictResultLike = { verdict: 'none', advice: '', total: 0, hits: [], degraded_reason: null }

const LOGIN_EXPIRED: ConflictResultLike = {
  verdict: 'unknown',
  advice: '',
  total: 0,
  hits: [],
  degraded_reason: 'JTN_OA_COOKIE_MISSING: OA 登录态已失效',
}

const TIMEOUT: ConflictResultLike = {
  verdict: 'unknown',
  advice: '',
  total: 0,
  hits: [],
  degraded_reason: '利冲接口调用失败：Timeout',
}

const party = (name: string, role: ConflictParty['role'] = 'PRINCIPAL'): ConflictParty => ({ name, role })

/** 推进防抖窗口，并把窗口里发出去的 promise 一起冲干净 */
const flush = async (ms: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

type Props = {
  parties: ConflictParty[]
  onCheckConflicts?: CheckConflicts
  debounceMs?: number
}

function setup(initialProps: Props) {
  return renderHook((props: Props) => usePartyConflicts(props), { initialProps })
}

let check: ReturnType<typeof vi.fn<CheckConflicts>>

beforeEach(() => {
  vi.useFakeTimers()
  check = vi.fn<CheckConflicts>().mockResolvedValue(NONE)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('usePartyConflicts 按立场与按名查询', () => {
  it('两侧各查一次：一次请求里不混另一侧的名字', async () => {
    setup({
      parties: [party('甲商贸'), party('乙实业', 'OPPOSING')],
      onCheckConflicts: check,
      debounceMs: 50,
    })

    await flush(50)

    expect(check).toHaveBeenCalledTimes(2)
    const calls = check.mock.calls as unknown as [string[], string][]
    const bySide = new Map(calls.map(([names, side]) => [side, names]))
    expect(bySide.get('PRINCIPAL')).toEqual(['甲商贸'])
    expect(bySide.get('OPPOSING')).toEqual(['乙实业'])
  })

  it('受益人算我方一侧（按我方立场查），不被当成独立立场', async () => {
    setup({
      parties: [party('甲商贸'), party('某丙', 'BENEFICIARY')],
      onCheckConflicts: check,
      debounceMs: 50,
    })

    await flush(50)

    const calls = check.mock.calls as unknown as [string[], string][]
    expect(calls.map(([names, side]) => [names, side])).toEqual([
      [['甲商贸'], 'PRINCIPAL'],
      [['某丙'], 'PRINCIPAL'],
    ])
  })

  it('同侧两个人各查一次：一个人的冲突不染到另一个人身上', async () => {
    check.mockImplementation((names) => Promise.resolve(names[0] === '甲商贸' ? BLOCK : NONE))
    const { result } = setup({
      parties: [party('甲商贸'), party('某丙')],
      onCheckConflicts: check,
      debounceMs: 50,
    })

    await flush(50)

    expect(check).toHaveBeenCalledTimes(2)
    expect(result.current.conflicts['甲商贸']?.result?.verdict).toBe('block')
    expect(result.current.conflicts['某丙']?.result?.verdict).toBe('none')
  })

  it('单字名字不查（在 OA 里只会命中一堆无关案件）', async () => {
    setup({ parties: [party('李'), party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)

    expect(check).toHaveBeenCalledTimes(1)
    expect(check).toHaveBeenCalledWith(['甲商贸'], 'PRINCIPAL')
  })

  it('还没停手就先不发请求（默认 600ms 窗口内改名字，只查最终那一版）', async () => {
    const { rerender } = setup({ parties: [party('甲商')], onCheckConflicts: check })

    await flush(400)
    expect(check).not.toHaveBeenCalled()

    // 又敲了一个字：窗口重新计时
    rerender({ parties: [party('甲商贸')], onCheckConflicts: check })
    await flush(400)
    expect(check).not.toHaveBeenCalled()

    await flush(200)
    expect(CONFLICT_DEBOUNCE_MS).toBe(600)
    expect(check).toHaveBeenCalledTimes(1)
    expect(check).toHaveBeenCalledWith(['甲商贸'], 'PRINCIPAL')
  })

  it('同一个（立场, 名字）只发一次：名册重建（新数组、同名）不重查', async () => {
    const { rerender } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)
    expect(check).toHaveBeenCalledTimes(1)

    rerender({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })
    await flush(600)

    expect(check).toHaveBeenCalledTimes(1)
  })

  it('没接 onCheckConflicts 就完全不查（不出现没查过的「无冲突」）', async () => {
    const { result } = setup({ parties: [party('甲商贸')], debounceMs: 50 })

    await flush(600)

    expect(check).not.toHaveBeenCalled()
    expect(result.current.conflicts).toEqual({})
    expect(result.current.oaLogin).toBeNull()
  })
})

describe('usePartyConflicts 换身份要按新立场重查', () => {
  it('改身份后旧立场的结论不再对外给出，并按新立场再查一次', async () => {
    check.mockResolvedValue(BLOCK)
    const { result, rerender } = setup({ parties: [party('乙实业', 'OPPOSING')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)
    expect(result.current.conflicts['乙实业']?.result?.verdict).toBe('block')

    // 「乙实业」从对方改成委托人：上一次的结论是另一个问题的答案，不许就近复用
    rerender({ parties: [party('乙实业', 'PRINCIPAL')], onCheckConflicts: check, debounceMs: 50 })
    expect(result.current.conflicts['乙实业']).toBeUndefined()

    await flush(50)
    const calls = check.mock.calls as unknown as [string[], string][]
    expect(calls.some(([names, side]) => side === 'PRINCIPAL' && names.includes('乙实业'))).toBe(true)
    expect(result.current.conflicts['乙实业']?.result?.verdict).toBe('block')
  })

  it('查询中就给「查询中」态（律师知道这枚徽标正在查，不是没查）', async () => {
    let resolve: (v: ConflictResultLike) => void = () => {}
    check.mockReturnValue(new Promise((r) => (resolve = r)))
    const { result } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)
    expect(result.current.conflicts['甲商贸']?.loading).toBe(true)

    await act(async () => {
      resolve(NONE)
    })
    expect(result.current.conflicts['甲商贸']).toMatchObject({ loading: false, error: null })
  })
})

describe('usePartyConflicts 没查成与 OA 登录态', () => {
  it('查询抛错：记成「没查成」的原因，不返回任何「无冲突」结论', async () => {
    check.mockRejectedValue(new Error('该律师尚未登录律所 OA'))
    const { result } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)

    expect(result.current.conflicts['甲商贸']).toEqual({
      loading: false,
      result: null,
      error: '该律师尚未登录律所 OA',
    })
  })

  it('登录态失效：自动弹扫码窗；关掉后同一登录态不再反复弹', async () => {
    check.mockResolvedValue(LOGIN_EXPIRED)
    const { result, rerender } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)
    expect(result.current.oaLogin).toEqual({ name: '甲商贸', side: 'PRINCIPAL' })

    act(() => result.current.dismissOaLogin())
    expect(result.current.oaLogin).toBeNull()

    // 又来一个当事人，还是同一个失效登录态：再弹一次就是死循环
    rerender({ parties: [party('甲商贸'), party('乙实业')], onCheckConflicts: check, debounceMs: 50 })
    await flush(50)

    expect(check).toHaveBeenCalledTimes(2)
    expect(result.current.oaLogin).toBeNull()
  })

  it('登录态失效以外的降级（超时）不弹扫码窗，只留「没查成」', async () => {
    check.mockResolvedValue(TIMEOUT)
    const { result } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)

    expect(result.current.oaLogin).toBeNull()
    expect(result.current.conflicts['甲商贸']?.result?.verdict).toBe('unknown')
  })

  it('扫码成功后重查刚才那一条：关窗并立刻重发（不经过防抖，人已经在等）', async () => {
    check.mockResolvedValue(LOGIN_EXPIRED)
    const { result } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    await flush(50)
    expect(check).toHaveBeenCalledTimes(1)

    act(() => result.current.retryAfterOaLogin())

    expect(result.current.oaLogin).toBeNull()
    expect(check).toHaveBeenCalledTimes(2)
    expect(check).toHaveBeenLastCalledWith(['甲商贸'], 'PRINCIPAL')
  })

  it('没有待重查的批次时 retryAfterOaLogin 什么都不做', () => {
    const { result } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })

    act(() => result.current.retryAfterOaLogin())

    expect(check).not.toHaveBeenCalled()
    expect(result.current.oaLogin).toBeNull()
  })
})

describe('usePartyConflicts 手动重查', () => {
  it('retry 立刻重查这一个名字，立场由传进来的身份决定', async () => {
    const { result } = setup({ parties: [party('甲商贸')], onCheckConflicts: check, debounceMs: 50 })
    await flush(50)
    expect(check).toHaveBeenCalledTimes(1)

    act(() => result.current.retry('  甲商贸  ', 'OPPOSING'))

    expect(check).toHaveBeenCalledTimes(2)
    expect(check).toHaveBeenLastCalledWith(['甲商贸'], 'OPPOSING')
  })

  it('没接 onCheckConflicts 时 retry 是空操作（不抛错、不动结论）', () => {
    const { result } = setup({ parties: [party('甲商贸')], debounceMs: 50 })

    expect(() => act(() => result.current.retry('甲商贸', 'PRINCIPAL'))).not.toThrow()
    expect(result.current.conflicts).toEqual({})
  })
})
