// @vitest-environment jsdom
/**
 * 新建项目对话框里「当事人」整块的编排（`useNewProjectParties`）。
 *
 * 这里钉的是四件容易悄悄做错、且做错就会留下脏数据的事：
 *
 * 1. **只有「完全同名」的客户档案才自动绑定**：「张伟」≠「张伟建材」。近似同名就自动挂上
 *    id，提交时会把当事人挂到别人的客户档案上——那是两个不同的人。
 * 2. **建档回来的 id 要记在 chip 那个名字下面**，不是客户档案的全称：从 chip 上给法人建档时
 *    落的是营业执照全称（「某乙有限公司」），而项目名里认出来的是简称（「某乙公司」）。
 *    拿客户名当键，chip 会一直停在「未建档」，律师只能再点一次「＋」。
 * 3. **建档入参要按字段有无拼装**：法人缺 `legal_representative` 后端直接 400
 *    （`MISSING_LEGAL_REPRESENTATIVE`），而把空串硬塞进去会让「可空」字段变成「已填」。
 * 4. **建档失败只就地显示原因**，不抛给气泡外面的同步回调（`PartyPicker` 的回调是同步签名），
 *    也不把已经加进来的当事人弄丢。
 *
 * 客户库回查接口 mock 掉（`searchClientSuggestions`），利冲与建档都是注入的 props。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ searchClientSuggestions: vi.fn() }))

vi.mock('../../api/project-name', () => ({ searchClientSuggestions: api.searchClientSuggestions }))

import type { ClientPrefill, PartyClientHit } from '../../api'
import type { ConflictSide } from '../../api/conflict'
import type { ConflictResultLike } from '../ConflictPanel'
import type { CreateClientInput } from './PartyChips'
import { parseProjectName } from '../../project-name-parse'
import { useNewProjectParties } from './use-new-project-parties'
import type { PartySlot } from './use-party-roster'

const NONE: ConflictResultLike = { verdict: 'none', advice: '', total: 0, hits: [], degraded_reason: null }

const slot = (name: string, role: PartySlot['role'] = 'PRINCIPAL'): PartySlot => ({ name, role })

const prefill = (over: Partial<ClientPrefill> = {}): ClientPrefill => ({
  client_type: 'legal',
  name: '',
  id_number: '',
  legal_representative: '',
  address: '',
  phone: '',
  ...over,
})

interface Params {
  parsedSlots: PartySlot[]
  onCheckConflicts?: (names: string[], side: ConflictSide) => Promise<ConflictResultLike>
  onSearchPartyClients?: (keyword: string) => Promise<PartyClientHit[]>
  onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
}

function setup(initialProps: Params) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  return renderHook((props: Params) => useNewProjectParties(props), { initialProps, wrapper })
}

beforeEach(() => {
  vi.clearAllMocks()
  api.searchClientSuggestions.mockResolvedValue([])
})

afterEach(() => {
  vi.useRealTimers()
})

describe('客户库回查：只有完全同名才自动绑定', () => {
  it('事故回归：按甲公司/乙公司档案提示定身份，不按「诉」左右位置定', async () => {
    api.searchClientSuggestions.mockImplementation(async (name: string) =>
      name === '甲公司'
        ? [{ kind: 'client', id: 101, label: '甲公司', hint: '对方' }]
        : [{ kind: 'client', id: 102, label: '乙公司', hint: '我方' }],
    )
    const projectName = ['甲公司', '诉', '乙公司', '买卖合同纠纷一案'].join('')
    const parsed = parseProjectName(projectName, ['买卖合同纠纷'])
    const { result } = setup({ parsedSlots: [...parsed.claimants, ...parsed.defendants].map((name) => ({ name })) })

    await waitFor(() => expect(result.current.parties.map((party) => party.role)).toEqual(['OPPOSING', 'PRINCIPAL']))
    expect(result.current.parties.map((party) => party.clientId)).toEqual([101, 102])

    act(() => result.current.changeRole('甲公司', 'BENEFICIARY'))
    expect(result.current.parties.map((party) => ({ name: party.name, role: party.role }))).toEqual([
      { name: '甲公司', role: 'BENEFICIARY' },
      { name: '乙公司', role: 'PRINCIPAL' },
    ])
  })

  it('回查命中完全同名的档案 → 自动补上 clientId（提交时能挂上已有客户）', async () => {
    api.searchClientSuggestions.mockResolvedValue([{ kind: 'client', id: 5, label: '甲商贸', hint: '我方' }])
    const { result } = setup({ parsedSlots: [slot('甲商贸')] })  // privacy-allow：虚构占位公司名（甲/乙）

    await waitFor(() => expect(result.current.parties[0]?.clientId).toBe(5))
    expect(result.current.parties[0]).toMatchObject({ name: '甲商贸', role: 'PRINCIPAL' })
  })

  it('只是相似的名字（「甲商贸」vs「甲商贸有限公司」）不自动绑定', async () => {  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    api.searchClientSuggestions.mockResolvedValue([
      { kind: 'client', id: 5, label: '甲商贸有限公司', hint: '我方' },  // privacy-allow：虚构占位公司名（甲/乙）
    ])
    const { result } = setup({ parsedSlots: [slot('甲商贸')] })  // privacy-allow：虚构占位公司名（甲/乙）

    await waitFor(() => expect(api.searchClientSuggestions).toHaveBeenCalledWith('甲商贸'))
    expect(result.current.parties[0]?.clientId).toBeNull()
  })

  it('客户库命中行没有 id 时也不自动绑定（不写一个 undefined 进名册）', async () => {
    api.searchClientSuggestions.mockResolvedValue([{ kind: 'client', label: '甲商贸', hint: '我方' }])
    const { result } = setup({ parsedSlots: [slot('甲商贸')] })  // privacy-allow：虚构占位公司名（甲/乙）

    await waitFor(() => expect(api.searchClientSuggestions).toHaveBeenCalled())
    expect(result.current.parties[0]?.clientId).toBeNull()
  })
})

describe('建档回来的 id 记在 chip 那个名字下面', () => {
  it('给了 partyName：按 chip 名记（法人档案落的是营业执照全称，与简称不同）', async () => {
    const { result } = setup({ parsedSlots: [slot('某乙公司')] })

    act(() => result.current.markClientCreated({ name: '某乙有限公司', id: 88, partyName: '某乙公司' }))

    expect(result.current.parties[0]).toMatchObject({ name: '某乙公司', clientId: 88 })
  })

  it('没给 partyName：退回用客户名记（自然人建档时两者本来就相同）', async () => {
    const { result } = setup({ parsedSlots: [slot('张某某')] })

    act(() => result.current.markClientCreated({ name: '张某某', id: 9 }))

    expect(result.current.parties[0]?.clientId).toBe(9)
  })
})

describe('三种添加方式落到同一张名册', () => {
  it('客户库点选默认身份直接取档案 is_our_client，手动指定仍可覆盖', () => {
    const { result } = setup({ parsedSlots: [] })

    act(() => result.current.addExisting({ id: 31, name: '甲公司', is_our_client: true }))
    act(() => result.current.addExisting({ id: 32, name: '乙公司', is_our_client: false }))

    expect(result.current.parties.map((party) => ({ name: party.name, role: party.role }))).toEqual([
      { name: '甲公司', role: 'PRINCIPAL' },
      { name: '乙公司', role: 'OPPOSING' },
    ])
  })

  it('客户库点选：直接把命中行的 id 与身份挂进名册，并按该立场预查利冲', async () => {
    vi.useFakeTimers()
    const check = vi.fn().mockResolvedValue(NONE)
    const { result } = setup({ parsedSlots: [], onCheckConflicts: check })

    act(() => result.current.addExisting({ id: 31, name: '某丙建设有限公司' }, 'OPPOSING'))

    expect(result.current.parties).toEqual([{ name: '某丙建设有限公司', clientId: 31, role: 'OPPOSING' }])

    await act(async () => {
      await vi.advanceTimersByTimeAsync(600)
    })
    expect(check).toHaveBeenCalledWith(['某丙建设有限公司'], 'OPPOSING')
  })

  it('查企业命中库里已有档案（existing_client）：直接挂 id，不再建一条重复客户', async () => {
    const onCreateClient = vi.fn()
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addFromCompany({
        prefill: prefill({ name: '某乙有限公司' }),
        existingClientId: 12,
        companyName: '某乙有限公司',
        role: 'PRINCIPAL',
      })
    })

    expect(onCreateClient).not.toHaveBeenCalled()
    expect(result.current.parties).toEqual([
      { name: '某乙有限公司', clientId: 12, role: 'PRINCIPAL' },
    ])
  })

  it('查企业但没接建档：什么都不发生（不假装建好了）', async () => {
    const { result } = setup({ parsedSlots: [] })

    await act(async () => {
      await result.current.addFromCompany({
        prefill: prefill({ name: '某乙有限公司' }),
        existingClientId: null,
        companyName: '某乙有限公司',
        role: 'PRINCIPAL',
      })
    })

    expect(result.current.parties).toEqual([])
    expect(result.current.error).toBeNull()
  })

  it('查企业建档（工商档案里只有名称）：名称退回关键词、电话落空串、空字段不进载荷', async () => {
    const onCreateClient = vi.fn().mockResolvedValue({ id: 77, name: '某乙有限公司' })
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addFromCompany({
        // 工商档案里查不到电话时后端给 null，不是空串
        prefill: { ...prefill(), phone: null as unknown as string },
        existingClientId: null,
        companyName: '某乙有限公司',
        role: 'OPPOSING',
      })
    })

    expect(onCreateClient).toHaveBeenCalledWith({
      name: '某乙有限公司',
      client_type: 'legal',
      phone: '',
      role: 'OPPOSING',
    })
    expect(result.current.parties).toEqual([
      { name: '某乙有限公司', clientId: 77, role: 'OPPOSING' },
    ])
  })

  it('查企业建档（工商档案齐全）：法定代表人 / 信用代码 / 地址原样透传（法人缺法代后端必 400）', async () => {
    const onCreateClient = vi.fn().mockResolvedValue({ id: 78, name: '某乙有限公司' })
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addFromCompany({
        prefill: prefill({
          name: '某乙有限公司',
          legal_representative: '赵某某',
          id_number: '91440101MA5AAAAAAA',
          address: '广州市天河区某某路 8 号',
          phone: '020-00000000',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
        }),
        existingClientId: null,
        companyName: '某乙有限公司',
        role: 'PRINCIPAL',
      })
    })

    expect(onCreateClient).toHaveBeenCalledWith({
      name: '某乙有限公司',
      client_type: 'legal',
      phone: '020-00000000',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
      legal_representative: '赵某某',
      id_number: '91440101MA5AAAAAAA',
      address: '广州市天河区某某路 8 号',
      role: 'PRINCIPAL',
    })
  })

  it('查企业建档失败：就地给出原因，名册里不留半截当事人', async () => {
    const onCreateClient = vi.fn().mockRejectedValue(new Error('统一社会信用代码已存在'))
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addFromCompany({
        prefill: prefill({ name: '某乙有限公司' }),
        existingClientId: null,
        companyName: '某乙有限公司',
        role: 'PRINCIPAL',
      })
    })

    expect(result.current.error).toBe('统一社会信用代码已存在')
    expect(result.current.parties).toEqual([])
  })

  it('新增当事人弹窗（非法人组织）：负责人及其身份证号一并透传', async () => {
    const onCreateClient = vi.fn().mockResolvedValue({ id: 55, name: '某丁合伙' })
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addManual({
        name: '某丁合伙',
        clientType: 'non_legal_org',
        legalRepresentative: '钱某某',
        legalRepresentativeIdNumber: '440101199001010000',
        idNumber: '91440101MA5BBBBBBB',
        phone: '13800000000',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
        address: '广州市越秀区某某路 3 号',
        role: 'BENEFICIARY',
      })
    })

    expect(onCreateClient).toHaveBeenCalledWith({
      name: '某丁合伙',
      client_type: 'non_legal_org',
      phone: '13800000000',  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
      legal_representative: '钱某某',
      legal_representative_id_number: '440101199001010000',
      id_number: '91440101MA5BBBBBBB',
      address: '广州市越秀区某某路 3 号',
      role: 'BENEFICIARY',
    })
    expect(result.current.parties).toEqual([{ name: '某丁合伙', clientId: 55, role: 'BENEFICIARY' }])
  })

  it('新增当事人（自然人，只填了名字）：可选字段一个都不进载荷', async () => {
    const onCreateClient = vi.fn().mockResolvedValue({ id: 56, name: '张某某' })
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addManual({ name: '张某某', clientType: 'natural', role: 'PRINCIPAL' })
    })

    expect(onCreateClient).toHaveBeenCalledWith({
      name: '张某某',
      client_type: 'natural',
      phone: '',
      role: 'PRINCIPAL',
    })
    expect(result.current.parties).toEqual([{ name: '张某某', clientId: 56, role: 'PRINCIPAL' }])
  })

  it('建档失败后就地显示原因；下一次建档成功把提示清掉', async () => {
    const onCreateClient = vi
      .fn()
      .mockRejectedValueOnce(new Error('法人客户必须填写法定代表人'))
      .mockResolvedValueOnce({ id: 60, name: '张某某' })
    const { result } = setup({ parsedSlots: [], onCreateClient })

    await act(async () => {
      await result.current.addManual({ name: '某乙有限公司', clientType: 'legal', role: 'PRINCIPAL' })
    })
    expect(result.current.error).toBe('法人客户必须填写法定代表人')

    await act(async () => {
      await result.current.addManual({ name: '张某某', clientType: 'natural', role: 'PRINCIPAL' })
    })
    expect(result.current.error).toBeNull()
    expect(result.current.parties).toEqual([{ name: '张某某', clientId: 60, role: 'PRINCIPAL' }])
  })

  it('没接建档时新增当事人是空操作（不抛错、不加行）', async () => {
    const { result } = setup({ parsedSlots: [] })

    await act(async () => {
      await result.current.addManual({ name: '张某某', clientType: 'natural', role: 'PRINCIPAL' })
    })

    expect(result.current.parties).toEqual([])
  })

  it('添加入口只在检索与建档都接上时才开（少一条就会点了无路可走）', () => {
    const onlySearch = setup({
      parsedSlots: [],
      onSearchPartyClients: vi.fn().mockResolvedValue([]),
    })
    expect(onlySearch.result.current.canAdd).toBe(false)
    onlySearch.unmount()

    const searchClients = vi.fn().mockResolvedValue([])
    const both = setup({
      parsedSlots: [],
      onSearchPartyClients: searchClients,
      onCreateClient: vi.fn().mockResolvedValue({ id: 1, name: '甲' }),
    })
    expect(both.result.current.canAdd).toBe(true)
    // 检索函数原样透出给 `PartyPicker`（弹窗注入自己的那份，测试不必 mock 整个 barrel）
    expect(both.result.current.searchPartyClients).toBe(searchClients)
  })
})
