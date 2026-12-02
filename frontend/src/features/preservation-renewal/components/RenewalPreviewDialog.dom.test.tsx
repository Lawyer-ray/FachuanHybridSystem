// @vitest-environment jsdom
/**
 * 核对弹窗测试（jsdom）。
 *
 * 这个弹窗是「识别结果 → 可寄出的文书」之间**唯一的人工关口**，所以锁死五件事：
 * - 缺项要标红、并说清楚还差什么（否则律师不知道能不能盖章）
 * - `degraded`（AI 未参与）必须有黄条，不能让人以为字段是模型给的
 * - 生成按钮只在 `canSubmit` 时可用
 * - 当事人与系统档案不一致时给红字，且「写回」只送该当事人的差异字段
 * - 法院联系人是后端枚举值（clerk/judge/…），界面必须渲成中文；没关联案件要说清楚
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  fetchPartyDiff: vi.fn(),
  syncParties: vi.fn(),
}))

vi.mock('../api', () => apiMock)

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))

import type { RenewalDraft } from '../types'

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
    respondents: [
      {
        name: '李四',
        client_type: 'natural',
        id_number: '11010119820202123X',
        address: '示例省示例市示例区示例路3号',
        credit_code: '',
        legal_rep: '',
        phone: '',
      },
    ],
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

function setup(value: RenewalDraft, overrides: Partial<Parameters<typeof RenewalPreviewDialog>[0]> = {}) {
  const onChange = vi.fn()
  const onSubmit = vi.fn()
  const ui = render(
    <RenewalPreviewDialog
      draft={value}
      open
      rendering={false}
      error={null}
      onClose={vi.fn()}
      onChange={onChange}
      onSubmit={onSubmit}
      {...overrides}
    />,
  )
  return { ui, onChange, onSubmit }
}

beforeEach(() => {
  apiMock.fetchPartyDiff.mockReset()
  apiMock.syncParties.mockReset()
  apiMock.fetchPartyDiff.mockResolvedValue([])
  toastMock.success.mockReset()
  toastMock.error.mockReset()
  toastMock.info.mockReset()
})

describe('RenewalPreviewDialog', () => {
  it('渲染案件、当事人与措施，且生成按钮可用', async () => {
    const { onSubmit } = setup(draft())

    expect(screen.getByText('续封申请书 · 核对要素')).toBeTruthy()
    expect(screen.getByDisplayValue('（20XX）示例执恢1号')).toBeTruthy()

    fireEvent.click(screen.getByText('生成续封申请书'))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
  })

  it('缺法院/案号时按钮禁用并列出还差什么', () => {
    setup(draft({ court_name: '', execution_number: '' }))

    const button = screen.getByText('生成续封申请书').closest('button')
    expect(button?.disabled).toBe(true)
    expect(screen.getByText(/还差/)).toBeTruthy()
  })

  it('degraded 时给出「AI 未参与」黄条', () => {
    setup(draft({ degraded: true }))
    expect(screen.getByText(/AI 未参与/)).toBeTruthy()
  })

  it('warnings 原样展示', () => {
    setup(draft({ warnings: ['有 1 条措施的到期日不在未来 45 天内', '已按明写的止点计算'] }))
    expect(screen.getByText(/不在未来 45 天内/)).toBeTruthy()
    expect(screen.getByText(/已按明写的止点计算/)).toBeTruthy()
  })

  it('法院联系人：后端给的是枚举值，界面必须渲成中文岗位名', () => {
    // 夹具刻意用**枚举值**（后端 `CourtContact.role` 的真实取值）：以前夹具写「书记员」，
    // 前端原样渲染也看着对，`clerk` 被直接铺到界面上的 bug 一直抓不到
    setup(
      draft({
        court_contacts: [
          { role: 'judge', name: '示例法官', phone: '0000-0000000', address: '示例省示例市示例路9号' },
          { role: 'clerk', name: '示例书记员', phone: '0000-0000001', address: '' },
        ],
      }),
    )

    expect(screen.getByText('法官')).toBeTruthy()
    expect(screen.getByText('书记员')).toBeTruthy()
    expect(screen.queryByText('judge')).toBeNull()
    expect(screen.queryByText('clerk')).toBeNull()
    expect(screen.getByText('示例法官')).toBeTruthy()
    expect(screen.getByText(/0000-0000000/)).toBeTruthy() // privacy-allow 虚构座机
    expect(screen.getByText(/示例省示例市示例路9号/)).toBeTruthy()
    expect(screen.getByText(/0000-0000001/)).toBeTruthy() // privacy-allow 虚构座机
    // 只读：联系人不是本弹窗能改的东西（改了也回不到案件档案）
    expect(screen.queryByDisplayValue('示例法官')).toBeNull()
    expect(screen.queryByText('尚未从案件联系人同步')).toBeNull()
  })

  it('法院联系人：后端带了 role_label 就用后端的（各院叫法不一，前端不抢着翻）', () => {
    setup(
      draft({
        court_contacts: [
          { role: 'execution_officer', role_label: '执行局内勤', name: '示例执行员', phone: '', address: '' },
        ],
      }),
    )

    expect(screen.getByText('执行局内勤')).toBeTruthy()
    expect(screen.queryByText('执行员')).toBeNull()
  })

  it('法院联系人：本地映射没覆盖的枚举值原样透出（不猜、不吞）', () => {
    setup(
      draft({
        court_contacts: [{ role: 'other', name: '示例联系', phone: '', address: '' }],
      }),
    )

    expect(screen.getByText('other')).toBeTruthy()
  })

  it('法院联系人：关联了案件但档案没录联系人时提示尚未同步，而不是给一张空表格', () => {
    setup(draft(), { caseLinked: true })

    expect(screen.getByText('尚未从案件联系人同步')).toBeTruthy()
    expect(screen.queryByTestId('court-contacts')).toBeNull()
  })

  it('法院联系人：没关联案件时要说清楚「联系人得手工确认」', () => {
    setup(draft())

    expect(screen.getByText('尚未关联案件，联系人需手工确认')).toBeTruthy()
    expect(screen.queryByTestId('court-contacts')).toBeNull()
  })

  it('改资产类型会把到期日按期限重算并标记 computed', () => {
    const value = draft()
    const { onChange } = setup(value)

    fireEvent.change(screen.getByDisplayValue('银行存款'), { target: { value: 'real_estate' } })

    const next = onChange.mock.calls.at(-1)?.[0] as RenewalDraft
    expect(next.measures[0]!.asset_type).toBe('real_estate')
    expect(next.measures[0]!.term_months).toBe(36)
    expect(next.measures[0]!.derivation).toBe('computed')
    // 2025-12-29 + 36 个月
    expect(next.measures[0]!.freeze_end).toBe('2028-12-29')
  })

  it('手动改到期日改成 manual，不再被自动重算覆盖', () => {
    const { onChange } = setup(draft())

    const endInput = screen.getAllByDisplayValue('2026-12-29')[0]!
    fireEvent.change(endInput, { target: { value: '2027-01-15' } })

    const next = onChange.mock.calls.at(-1)?.[0] as RenewalDraft
    expect(next.measures[0]!.freeze_end).toBe('2027-01-15')
    expect(next.measures[0]!.derivation).toBe('manual')
  })

  it('当事人与档案不一致时给红字，「写回」只送差异字段', async () => {
    apiMock.fetchPartyDiff.mockResolvedValue([
      {
        role: 'respondent',
        index: 0,
        client_id: 42,
        client_name: '李四',
        matched_by: 'id_number',
        fields: [{ field: 'address', label: '地址', current: '旧地址', incoming: '示例省示例市示例区示例路3号' }],
      },
    ])
    apiMock.syncParties.mockResolvedValue(1)

    setup(draft())

    expect(await screen.findByText(/与系统档案不一致 · 地址/)).toBeTruthy()
    fireEvent.click(screen.getByText('按此处写回当事人档案'))

    await waitFor(() =>
      expect(apiMock.syncParties).toHaveBeenCalledWith([
        { client_id: 42, fields: { address: '示例省示例市示例区示例路3号' } },
      ]),
    )
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    // 写回成功后那一条差异要消失，不然律师以为没生效
    await waitFor(() => expect(screen.queryByText(/与系统档案不一致/)).toBeNull())
  })

  it('写回返回 0 条时提示「已是最新」而不是成功', async () => {
    apiMock.fetchPartyDiff.mockResolvedValue([
      {
        role: 'applicant',
        index: -1,
        client_id: 7,
        client_name: '示例申请人',
        matched_by: 'name',
        fields: [{ field: 'phone', label: '联系电话', current: '旧号', incoming: '138****0001' }],
      },
    ])
    apiMock.syncParties.mockResolvedValue(0)

    setup(draft())

    fireEvent.click(await screen.findByText('按此处写回当事人档案'))
    await waitFor(() => expect(toastMock.info).toHaveBeenCalled())
  })

  it('写回失败只提示、不改界面', async () => {
    apiMock.fetchPartyDiff.mockResolvedValue([
      {
        role: 'applicant',
        index: -1,
        client_id: 7,
        client_name: '示例申请人',
        matched_by: 'name',
        fields: [{ field: 'phone', label: '联系电话', current: '旧号', incoming: '138****0001' }],
      },
    ])
    apiMock.syncParties.mockRejectedValue(new Error('boom'))

    setup(draft())

    fireEvent.click(await screen.findByText('按此处写回当事人档案'))
    await waitFor(() => expect(toastMock.error).toHaveBeenCalled())
    expect(screen.getByText(/与系统档案不一致/)).toBeTruthy()
  })

  it('比对请求失败时静默：不弹错、不挡生成', async () => {
    apiMock.fetchPartyDiff.mockRejectedValue(new Error('network'))

    setup(draft())

    await waitFor(() => expect(apiMock.fetchPartyDiff).toHaveBeenCalled())
    expect(screen.queryByText(/与系统档案不一致/)).toBeNull()
    expect(toastMock.error).not.toHaveBeenCalled()
  })

  it('可增删被申请人与措施', () => {
    const { onChange } = setup(draft())

    fireEvent.click(screen.getAllByText('+ 添加')[0]!)
    expect((onChange.mock.calls.at(-1)?.[0] as RenewalDraft).respondents).toHaveLength(2)

    // 第一个「删除」属于被申请人卡（措施卡在它下面）
    fireEvent.click(screen.getAllByText('删除')[0]!)
    expect((onChange.mock.calls.at(-1)?.[0] as RenewalDraft).respondents).toHaveLength(1)
  })

  it('generating 中禁用生成按钮', () => {
    setup(draft(), { rendering: true })
    expect(screen.getByText('生成中…').closest('button')?.disabled).toBe(true)
  })
})
