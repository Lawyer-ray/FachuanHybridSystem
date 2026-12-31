// @vitest-environment jsdom
/**
 * 当事人名册（`usePartyRoster`）的三条不许互相打架的规矩。
 *
 * 名册是「项目名认出来的」与「律师手动加的」共用的一张表，翻车点全在两者争同一行上：
 * 1. **改身份 / 删掉之后，项目名再怎么抖都不许把手改的结果冲掉**——项目名是一个字一个字
 *    打的，每敲一下都会重算一次解析；没有这层保护，律师刚把「乙实业」从对方改成委托人，
 *    下一个字符就会把它改回去。删掉的同理，所以删除要记进 `dismissed`。
 * 2. **改名后认不出的自动行必须消失**：把「甲诉乙」改成「甲诉丙」还留着乙，等于凭空多
 *    一个当事人——比少一个更难解释。只有 `auto` 行跟着项目名走，手动行不动。
 * 3. **同名只挂一行**：律师从客户库点了一个项目名里已经认出来的名字时，要补的是那一行的
 *    `clientId` / 身份，不是再挂一条同名 chip（否则利冲会对同一个名字查两遍、提交时也会
 *    带上两条同样的当事人）。
 */
import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { PartySlot } from './use-party-roster'
import { usePartyRoster } from './use-party-roster'

const slot = (name: string, role: PartySlot['role'] = 'PRINCIPAL'): PartySlot => ({ name, role })

/** 项目名每敲一个字都会给出一份**新数组**（解析结果），名册必须能接住这种抖动 */
const slots = (...names: string[]) => names.map((name) => slot(name))

const names = (parties: ReadonlyArray<{ name: string }>) => parties.map((p) => p.name)

describe('usePartyRoster 解析出来的当事人', () => {
  it('项目名里认出来的当事人自动进表：auto 行，还没有客户 id', () => {
    const { result } = renderHook(() => usePartyRoster([slot('甲商贸'), slot('乙实业', 'OPPOSING')]))

    expect(result.current.parties).toEqual([
      { name: '甲商贸', clientId: null, role: 'PRINCIPAL', auto: true, roleManual: false },
      { name: '乙实业', clientId: null, role: 'OPPOSING', auto: true, roleManual: false },
    ])
  })

  it('律师删掉的名字，项目名再解析出同名也不许自己爬回来', () => {
    const { result, rerender } = renderHook(({ parsed }) => usePartyRoster(parsed), {
      initialProps: { parsed: slots('甲商贸', '乙实业') },
    })

    act(() => result.current.removeParty('乙实业'))
    expect(names(result.current.parties)).toEqual(['甲商贸'])

    // 项目名改一个字再改回来：解析结果里又有「乙实业」，但删除是律师亲手做的，要记住
    rerender({ parsed: slots('甲商贸', '乙实业', '丙物流') })

    expect(names(result.current.parties)).toEqual(['甲商贸', '丙物流'])
  })

  it('改名后认不出的自动行消失，手动加的行留着', () => {
    const { result, rerender } = renderHook(({ parsed }) => usePartyRoster(parsed), {
      initialProps: { parsed: slots('甲商贸', '乙实业') },
    })

    act(() => result.current.addParty({ name: '丁建设有限公司', clientId: 42, role: 'OPPOSING' }))  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    expect(names(result.current.parties)).toEqual(['甲商贸', '乙实业', '丁建设有限公司'])  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）

    // 「甲诉乙」改成「甲诉丙」：乙不该再出现在名册里，手动加的丁不受影响
    rerender({ parsed: slots('甲商贸', '丙物流') })

    expect(names(result.current.parties)).toEqual(['甲商贸', '丁建设有限公司', '丙物流'])  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
  })
})

describe('usePartyRoster 手动增改', () => {
  it('同名已在表里：补 clientId，但保留律师手动选过的身份', () => {
    const { result } = renderHook(() => usePartyRoster([slot('甲商贸')]))

    act(() => result.current.changeRole('甲商贸', 'BENEFICIARY'))
    act(() => result.current.addParty({ name: '甲商贸', clientId: 7, role: 'OPPOSING' }))

    expect(result.current.parties).toHaveLength(1)
    expect(result.current.parties[0]).toMatchObject({
      name: '甲商贸',
      clientId: 7,
      role: 'BENEFICIARY',
      roleManual: true,
    })
  })

  it('同名手动行只补 clientId，不覆盖原身份', () => {
    const { result } = renderHook(() => usePartyRoster([]))

    act(() => result.current.addParty({ name: '甲商贸', clientId: 7, role: 'PRINCIPAL' }))
    act(() => result.current.addParty({ name: '甲商贸', clientId: null, role: 'BENEFICIARY' }))

    expect(result.current.parties).toHaveLength(1)
    expect(result.current.parties[0]).toMatchObject({ clientId: 7, role: 'PRINCIPAL' })
  })

  it('空白名字不新增任何行（客户库命中行偶尔给空名，别在名册里留一个空格 chip）', () => {
    const { result } = renderHook(() => usePartyRoster([]))

    act(() => result.current.addParty({ name: '   ', clientId: 3, role: 'PRINCIPAL' }))

    expect(result.current.parties).toEqual([])
  })

  it('删过的名字由律师亲手再加回来：解封，且不会因为项目名同名而重复', () => {
    const { result, rerender } = renderHook(({ parsed }) => usePartyRoster(parsed), {
      initialProps: { parsed: slots('甲商贸', '乙实业') },
    })

    act(() => result.current.removeParty('乙实业'))
    act(() => result.current.addParty({ name: '乙实业', clientId: 11, role: 'PRINCIPAL' }))
    rerender({ parsed: slots('甲商贸', '乙实业') })

    expect(names(result.current.parties)).toEqual(['甲商贸', '乙实业'])
    expect(result.current.parties.find((p) => p.name === '乙实业')).toMatchObject({
      clientId: 11,
      role: 'PRINCIPAL',
      auto: false,
    })
  })

  it('改身份只动那一个当事人（同一批里的其它人不受影响）', () => {
    const { result } = renderHook(() => usePartyRoster([slot('甲商贸'), slot('乙实业', 'OPPOSING')]))

    act(() => result.current.changeRole('乙实业', 'BENEFICIARY'))

    expect(result.current.parties.map((p) => [p.name, p.role])).toEqual([
      ['甲商贸', 'PRINCIPAL'],
      ['乙实业', 'BENEFICIARY'],
    ])
  })

  it('移除只摘掉那一个当事人', () => {
    const { result } = renderHook(() => usePartyRoster([slot('甲商贸'), slot('乙实业', 'OPPOSING')]))

    act(() => result.current.removeParty('甲商贸'))

    expect(names(result.current.parties)).toEqual(['乙实业'])
  })
})
