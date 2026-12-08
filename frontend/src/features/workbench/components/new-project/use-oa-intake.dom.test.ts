// @vitest-environment jsdom
/**
 * 「项目名称 / OA 案号 共用一个输入框」的时序（`useOaIntake`）。
 *
 * 律师只做一件事：把案号打进项目名称那一格。所以这一层钉的是**他自己不用管的那些动作
 * 确实发生了**，以及几个会把这条链路弄坏的点：
 * 1. 输入是案号形状 → 停手 700ms 自动查（回车立刻查），回填把内容换成案名；
 * 2. 普通项目名不查（误判比漏判贵：会拿一个不存在的案子去敲 OA）；
 * 3. 同一个案号只自动查一次——否则一次失败会变成「防抖 → 查 → 失败 → 再渲染 → 再查」，
 *    OA 那边是串行队列，转两圈就排满；
 * 4. 多命中默认挑一份（立案日期最新），但必须留着备选让人换；
 * 5. OA 登录态失效要冒出「扫码」这个动作，VPN 没连这类不冒（弹了也没有下一步）。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

import type { OaPreviewPayload } from '../../api/oa-link'
import type { OaIntakeApply } from './oa-intake'
import { useOaIntake } from './use-oa-intake'

const CASE_NO = '2026CZG0106'  // privacy-allow：虚构测试夹具（假案号/假案名）
const NAME = '甲商贸诉乙实业买卖合同纠纷' // privacy-allow 虚构案名

function preview(overrides: Partial<OaPreviewPayload> = {}): OaPreviewPayload {
  return {
    guid: 'g-1',
    detail_url: 'https://ims.example/project/projectView.aspx?keyid=g-1',
    case_number: CASE_NO,
    name: NAME,
    case_type: 'civil',
    start_date: '2026-01-05',
    case_stage: '一审',
    representation_stages: ['first_trial'],
    client_side: '原告',
    responsible_lawyer: '张三',
    fee_mode: 'FIXED',
    fixed_amount: '20000.00',
    fee_currency: 'CNY',
    custom_terms: '',
    clients: [{ name: '甲商贸', client_id: 61, client_name: '甲商贸', created: false }],
    opponents: [],
    co_parties: [],
    third_parties: [],
    auto_create_allowed: true,
    ...overrides,
  }
}

let lookupOa: Mock<(caseNo: string) => Promise<string[]>>
let previewOa: Mock<(guid: string) => Promise<OaPreviewPayload>>
let onApply: Mock<(apply: OaIntakeApply) => void>

function setup(initial = '') {
  return renderHook(({ value }: { value: string }) => useOaIntake({ value, lookupOa, previewOa, onApply }), {
    initialProps: { value: initial },
  })
}

/** 推进假时钟并让 promise 链跑完（自动查走的是一段防抖） */
async function flush(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

/** 模拟「律师把案号打进项目名称那一格」 */
async function typeName(rendered: ReturnType<typeof setup>, value: string) {
  act(() => rendered.rerender({ value }))
}

beforeEach(() => {
  vi.useFakeTimers()
  lookupOa = vi.fn<(caseNo: string) => Promise<string[]>>().mockResolvedValue(['g-1'])
  previewOa = vi
    .fn<(guid: string) => Promise<OaPreviewPayload>>()
    .mockImplementation((guid: string) => Promise.resolve(preview({ guid })))
  onApply = vi.fn<(apply: OaIntakeApply) => void>()
})

afterEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('useOaIntake：一个输入框，两种输入', () => {
  it('输入是案号形状 → 停手 700ms 自己查 ID、拉详情、回填（不用点任何按钮）', async () => {
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    expect(lookupOa).not.toHaveBeenCalled() // 还没停够

    await flush(700)

    expect(lookupOa).toHaveBeenCalledWith(CASE_NO)
    expect(previewOa).toHaveBeenCalledWith('g-1')
    const apply = onApply.mock.calls[0]?.[0] as OaIntakeApply
    expect(apply.name).toBe(NAME)
    expect(apply.parties).toEqual([{ name: '甲商贸', role: 'PRINCIPAL', clientId: 61 }])
    expect(rendered.result.current.applied?.guid).toBe('g-1')
    expect(rendered.result.current.busy).toBe(false)
  })

  it('普通项目名不查 OA（误判比漏判贵）', async () => {
    const rendered = setup()
    await typeName(rendered, NAME)
    await flush(3000)

    expect(lookupOa).not.toHaveBeenCalled()
    expect(rendered.result.current.caseNo).toBeNull()
  })

  it('案号形状太短（没有四位数字）也不查', async () => {
    const rendered = setup()
    await typeName(rendered, 'JTN1')
    await flush(3000)
    expect(lookupOa).not.toHaveBeenCalled()
  })

  it('同一个案号只自动查一次（再等多久都不重查）', async () => {
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)
    await flush(5000)

    expect(lookupOa).toHaveBeenCalledTimes(1)
  })

  it('查的过程中再按回车不会并发第二串（OA 那边是串行队列）', async () => {
    let release: (guids: string[]) => void = () => {}
    lookupOa.mockImplementation(
      () =>
        new Promise<string[]>((resolve) => {
          release = resolve
        }),
    )
    const rendered = setup()
    await typeName(rendered, CASE_NO)

    act(() => rendered.result.current.submitNow())
    await flush(0)
    act(() => rendered.result.current.submitNow())
    await flush(0)
    expect(lookupOa).toHaveBeenCalledTimes(1)
    expect(rendered.result.current.busy).toBe(true)

    await act(async () => {
      release(['g-1'])
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(rendered.result.current.busy).toBe(false)
  })
})

describe('useOaIntake：多份卷', () => {
  it('默认取立案日期最新的那份，备选留着让人换', async () => {
    lookupOa.mockResolvedValue(['g-old', 'g-new'])
    previewOa.mockImplementation((guid: string) =>
      Promise.resolve(
        guid === 'g-new'
          ? preview({ guid, name: '新卷', start_date: '2026-02-01' })
          : preview({ guid, name: '旧卷', start_date: '2024-03-01' }),
      ),
    )
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.applied?.name).toBe('新卷')
    expect(rendered.result.current.total).toBe(2)
    expect(rendered.result.current.alternatives.map((row) => row.guid)).toEqual(['g-old'])

    act(() => rendered.result.current.choose('g-old'))
    expect(rendered.result.current.applied?.name).toBe('旧卷')
  })

  it('内容完全重复的卷合并，不摆一个「两份一模一样」的选择', async () => {
    lookupOa.mockResolvedValue(['g-1', 'g-2'])
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.total).toBe(2)
    expect(rendered.result.current.duplicates).toBe(1)
    expect(rendered.result.current.alternatives).toEqual([])
  })

  it('候选详情全都读不出来 → 说清楚「没返回可用的详情」，不静默留一个空表单', async () => {
    previewOa.mockRejectedValue(new Error('未读到 OA 案件详情：律所ID 无效'))
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.error).toBe('未读到 OA 案件详情：律所ID 无效')
    expect(onApply).not.toHaveBeenCalled()
  })
})

describe('useOaIntake：失败与登录态', () => {
  it('OA 里没有这个案号 → 就地说明，且不锁住手填', async () => {
    lookupOa.mockResolvedValue([])
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.error).toBe(`OA 里没有找到案号「${CASE_NO}」对应的案件`)
    expect(rendered.result.current.oaLogin).toBe(false)
  })

  it('OA 登录态失效 → 弹扫码窗（这是唯一有明确下一步的失败）', async () => {
    lookupOa.mockRejectedValue(new Error('OA 登录态已失效'))
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.error).toBe('OA 登录态已失效')
    expect(rendered.result.current.oaLogin).toBe(true)
  })

  it('VPN 没连这类失败不弹扫码窗（弹了律师也没有下一步）', async () => {
    lookupOa.mockRejectedValue(new Error('连接 OA 系统超时，请检查 VPN 是否已连接后重试'))
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.error).toContain('VPN')
    expect(rendered.result.current.oaLogin).toBe(false)
  })

  it('失败过的案号：按回车会真的再查一次（自动查不重试，手动查要算数）', async () => {
    lookupOa.mockRejectedValueOnce(new Error('OA 登录态已失效'))
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)
    expect(rendered.result.current.error).toBe('OA 登录态已失效')

    act(() => rendered.result.current.submitNow())
    await flush(0)

    expect(lookupOa).toHaveBeenCalledTimes(2)
    expect(rendered.result.current.error).toBeNull()
    expect(rendered.result.current.applied?.guid).toBe('g-1')
  })

  it('扫完码回来重查刚才那个案号', async () => {
    lookupOa.mockRejectedValueOnce(new Error('该律师尚未登录律所 OA，需先扫码登录一次'))
    const rendered = setup()
    await typeName(rendered, CASE_NO)
    await flush(700)
    expect(rendered.result.current.oaLogin).toBe(true)

    act(() => rendered.result.current.retryAfterOaLogin())
    await flush(0)

    expect(rendered.result.current.oaLogin).toBe(false)
    expect(lookupOa).toHaveBeenCalledTimes(2)
    expect(rendered.result.current.applied?.guid).toBe('g-1')
  })
})

describe('useOaIntake：没接后端时', () => {
  it('两个端点缺一个就不可用，填案号只是填名称（不发请求、也不冒充查过）', async () => {
    const rendered = renderHook(({ value }: { value: string }) => useOaIntake({ value, lookupOa, onApply }), {
      initialProps: { value: CASE_NO },
    })
    await flush(3000)

    expect(rendered.result.current.available).toBe(false)
    expect(lookupOa).not.toHaveBeenCalled()
    expect(rendered.result.current.applied).toBeNull()
  })

  it('带出过东西才有 `link`（不许凭空给合同关联一个 OA 卷）', async () => {
    const rendered = setup()
    expect(rendered.result.current.link).toBeNull()

    await typeName(rendered, CASE_NO)
    await flush(700)

    expect(rendered.result.current.link).toEqual({ caseNo: CASE_NO, guid: 'g-1' })
  })
})
