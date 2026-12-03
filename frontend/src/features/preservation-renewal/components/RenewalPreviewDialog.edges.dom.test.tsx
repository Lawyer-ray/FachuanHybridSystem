// @vitest-environment jsdom
/**
 * 核对弹窗的**开合与空态**补测（与 `RenewalPreviewDialog.dom.test.tsx` 互补）。
 *
 * 为什么这些断言值得存在：这个弹窗是「识别结果 → 可寄出的文书」之间唯一的人工关口，
 * 而下面几件事全都发生在**没有草稿 / 弹窗关着 / 超时未填**的时刻：
 * - 草稿为空时不渲染任何东西（历史里点「打开」失败时不能弹出半张空表单）；
 * - 被申请人一个都没认出来时要直说「点『+ 添加』手填」，否则律师会以为文书里
 *   本来就没有被申请人（那是最容易被漏填的一栏）；
 * - X 与「关闭」都要真的把 onClose 叫起来，否则弹窗关不掉、只能刷页面；
 * - 关掉弹窗后**晚到**的档案比对结果不许贴到另一份草稿上：那行红字会指着一个
 *   已经完全不同的当事人说「与系统档案不一致」，律师会照着错的地址写回档案。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ fetchPartyDiff: vi.fn(), syncParties: vi.fn() }))
vi.mock('../api', () => apiMock)
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

import type { PartyDiff, RenewalDraft } from '../types'

import { RenewalPreviewDialog } from './RenewalPreviewDialog'

function draft(overrides: Partial<RenewalDraft> = {}): RenewalDraft {
  return {
    court_name: '示例人民法院',
    execution_number: '（20XX）示例执恢1号',
    ruling_number: '',
    ruling_date: '2026-03-25',
    applicant: {
      name: '示例申请人',
      client_type: 'natural',
      id_number: '11010119850511121X',
      address: '示例省示例市示例区示例路1号',
      credit_code: '',
      legal_rep: '',
      phone: '138****0001',
    },
    respondents: [],
    measures: [
      {
        debtor: '李四',
        asset_type: 'bank_deposit',
        institution: '示例银行',
        account_tail: '0001',
        asset_detail: '',
        freeze_start: '2025-12-29',
        term_months: 12,
        freeze_end: '2026-12-29',
        derivation: 'text',
      },
    ],
    facts_paragraph: '示例正文。',
    missing: [],
    warnings: [],
    degraded: false,
    ...overrides,
  }
}

const respondentDiff: PartyDiff = {
  role: 'respondent',
  index: 0,
  client_id: 42,
  client_name: '李四',
  matched_by: 'id_number',
  fields: [{ field: 'address', label: '地址', current: '旧地址', incoming: '新地址' }],
}

function setup(value: RenewalDraft | null, overrides: Partial<Parameters<typeof RenewalPreviewDialog>[0]> = {}) {
  const onChange = vi.fn()
  const onSubmit = vi.fn()
  const onClose = vi.fn()
  const utils = render(
    <RenewalPreviewDialog
      draft={value}
      open
      rendering={false}
      error={null}
      onClose={onClose}
      onChange={onChange}
      onSubmit={onSubmit}
      {...overrides}
    />,
  )
  return { ...utils, onChange, onSubmit, onClose }
}

beforeEach(() => {
  apiMock.fetchPartyDiff.mockReset().mockResolvedValue([])
  apiMock.syncParties.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('RenewalPreviewDialog：没有草稿', () => {
  it('草稿为 null 时什么都不渲染（历史记录打不开时不许弹半张空表单）', () => {
    const { container } = setup(null)

    expect(container.innerHTML).toBe('')
    // 没有草稿就不该去查档案比对（省一次无意义请求）
    expect(apiMock.fetchPartyDiff).not.toHaveBeenCalled()
  })
})

describe('RenewalPreviewDialog：空态与关合', () => {
  it('没有认出任一被申请人时提示手填', () => {
    setup(draft({ respondents: [] }))

    expect(screen.getByText('文书里没认出来，点「+ 添加」手填。')).toBeTruthy()
  })

  it('被申请人已存在时不再显示空态提示', () => {
    setup(
      draft({
        respondents: [
          {
            name: '李四',
            client_type: 'natural',
            id_number: '11010119820202123X',
            address: '示例路3号',
            credit_code: '',
            legal_rep: '',
            phone: '',
          },
        ],
      }),
    )

    expect(screen.queryByText('文书里没认出来，点「+ 添加」手填。')).toBeNull()
    expect(screen.getByText('被申请人 1')).toBeTruthy()
  })

  it('裁定日期为空时日期框留空（不渲染成字符串 null）', () => {
    setup(draft({ ruling_date: null }))

    // 空日期同时是缺项，栏名会带「（缺）」后缀，所以按正则找
    const dateInput = screen.getByLabelText(/裁定日期/) as HTMLInputElement
    expect(dateInput.value).toBe('')
  })

  it('填了裁定日期就交回字符串，清空就交回 null', () => {
    const { onChange } = setup(draft({ ruling_date: null }))
    const dateInput = screen.getByLabelText(/裁定日期/) as HTMLInputElement

    fireEvent.change(dateInput, { target: { value: '2026-04-01' } })
    expect(onChange.mock.calls.at(-1)?.[0]).toMatchObject({ ruling_date: '2026-04-01' })

    fireEvent.change(dateInput, { target: { value: '' } })
    expect(onChange.mock.calls.at(-1)?.[0]).toMatchObject({ ruling_date: null })
  })

  it('点 X 真的调用 onClose（否则弹窗关不掉只能刷页面）', () => {
    const { onClose } = setup(draft())

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('生成失败的原因显示在内容区（不是只弹一条转瞬即逝的 toast）', () => {
    setup(draft(), { error: '模板渲染失败，请重试' })

    expect(screen.getByText('模板渲染失败，请重试')).toBeTruthy()
  })
})

describe('RenewalPreviewDialog：晚到的档案比对', () => {
  it('弹窗关着时不发比对请求，也不显示上一次的红字', () => {
    setup(draft(), { open: false })

    // 关着的弹窗不该去查档案（每次开合都打一次接口是白烧）
    expect(apiMock.fetchPartyDiff).not.toHaveBeenCalled()
    expect(screen.queryByText(/与系统档案不一致/)).toBeNull()
  })

  it('关掉后晚到的比对结果不许贴到重开的弹窗上', async () => {
    vi.useFakeTimers()
    let releaseStale!: (items: PartyDiff[]) => void
    apiMock.fetchPartyDiff
      .mockImplementationOnce(() => new Promise<PartyDiff[]>((resolve) => {
        releaseStale = resolve
      }))
      // 重开后的那一次永远不回：这样「晚到的旧结果有没有贴上来」可判定
      .mockImplementationOnce(() => new Promise<PartyDiff[]>(() => {}))

    const value = draft({
      respondents: [
        {
          name: '李四',
          client_type: 'natural',
          id_number: '11010119820202123X',
          address: '新地址',
          credit_code: '',
          legal_rep: '',
          phone: '',
        },
      ],
    })
    const { rerender, onClose } = setup(value)
    act(() => {
      vi.advanceTimersByTime(300)
    })
    expect(apiMock.fetchPartyDiff).toHaveBeenCalledTimes(1)

    // 关窗（effect 清理把这一次标记为已作废），再把旧结果放出来
    rerender(
      <RenewalPreviewDialog
        draft={value}
        open={false}
        rendering={false}
        error={null}
        onClose={onClose}
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )
    await act(async () => {
      releaseStale([respondentDiff])
    })

    // 重开：这一次的比对一直没回，屏幕上不能冒出旧草稿的红字
    rerender(
      <RenewalPreviewDialog
        draft={value}
        open
        rendering={false}
        error={null}
        onClose={onClose}
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )
    vi.useRealTimers()
    expect(screen.getByText('续封申请书 · 核对要素')).toBeTruthy()
    expect(screen.queryByText(/与系统档案不一致/)).toBeNull()
  })

  it('前一份草稿的比对超时失败，不许把后一份草稿的红字清掉', async () => {
    vi.useFakeTimers()
    let rejectStale!: (err: Error) => void
    apiMock.fetchPartyDiff
      .mockImplementationOnce(() => new Promise<PartyDiff[]>((_resolve, reject) => {
        rejectStale = reject
      }))
      .mockImplementationOnce(async () => [respondentDiff])

    const respondent = {
      name: '李四',
      client_type: 'natural' as const,
      id_number: '11010119820202123X',
      address: '新地址',
      credit_code: '',
      legal_rep: '',
      phone: '',
    }
    const { rerender, onClose } = setup(draft({ court_name: '第一份法院', respondents: [respondent] }))
    act(() => {
      vi.advanceTimersByTime(300)
    })

    rerender(
      <RenewalPreviewDialog
        draft={draft({ court_name: '第二份法院', respondents: [respondent] })}
        open
        rendering={false}
        error={null}
        onClose={onClose}
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )
    act(() => {
      vi.advanceTimersByTime(300)
    })
    await act(async () => {
      // 第二份草稿的比对结果先到：红字出现
      await Promise.resolve()
    })
    vi.useRealTimers()
    expect(screen.getByText(/与系统档案不一致 · 地址/)).toBeTruthy()

    await act(async () => {
      // 第一份草稿的比对此时才失败：它的 catch 不许把第二份的红字清掉
      rejectStale(new Error('network'))
    })

    expect(screen.getByDisplayValue('第二份法院')).toBeTruthy()
    expect(screen.getByText(/与系统档案不一致 · 地址/)).toBeTruthy()
  })

  it('草稿关掉时清空上一次的红字（重开看到的是当下这份的差异）', async () => {
    const value = draft({
      respondents: [
        {
          name: '李四',
          client_type: 'natural',
          id_number: '11010119820202123X',
          address: '新地址',
          credit_code: '',
          legal_rep: '',
          phone: '',
        },
      ],
    })
    apiMock.fetchPartyDiff.mockResolvedValue([respondentDiff])
    vi.useFakeTimers()
    const { rerender, onClose } = setup(value)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300)
    })

    expect(screen.getByText(/与系统档案不一致/)).toBeTruthy()

    rerender(
      <RenewalPreviewDialog
        draft={value}
        open={false}
        rendering={false}
        error={null}
        onClose={onClose}
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )
    rerender(
      <RenewalPreviewDialog
        draft={value}
        open
        rendering={false}
        error={null}
        onClose={onClose}
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )
    vi.useRealTimers()
    // 重开后的比对还没回：旧红字必须已经被清掉
    expect(screen.queryByText(/与系统档案不一致/)).toBeNull()
  })
})
