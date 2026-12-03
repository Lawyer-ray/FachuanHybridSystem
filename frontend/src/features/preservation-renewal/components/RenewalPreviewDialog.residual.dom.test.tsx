// @vitest-environment jsdom
/**
 * 核对弹窗底栏的**一句话兜底**：缺项名单是空的、但这份草稿仍然不能提交时，
 * 提示条必须说清「还差什么」，不能只留一个「还差：」。
 *
 * 什么时候会走到：律师把「措施」删光（或后端只识别出当事人、一条措施都没认出）。
 * 这时 `recomputeMissing` 逐字段检查**集合本身**，没有任何一条措施也就没有
 * `measures[i].*` 缺项——集合为空；而 `canSubmit` 要求「至少一条完整措施」，
 * 于是「缺项为空 ≠ 可以提交」，两套判据在这里分叉。底栏的 `|| '法院 / 执行案号 /
 * 一条完整措施'` 就是补这一句的：没有它，界面上是一句被截断的「还差：」。
 *
 * 档案比对接口换桩（真实现会打后端），其余逻辑走真实实现。
 */
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ fetchPartyDiff: vi.fn(), syncParties: vi.fn() }))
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

beforeEach(() => {
  apiMock.fetchPartyDiff.mockReset()
  apiMock.syncParties.mockReset()
  apiMock.fetchPartyDiff.mockResolvedValue([])
  toastMock.success.mockReset()
  toastMock.error.mockReset()
  toastMock.info.mockReset()
})

describe('RenewalPreviewDialog：缺项为空但仍不能提交', () => {
  it('把措施删光：按钮禁用，提示条补上「法院 / 执行案号 / 一条完整措施」（不留一句空的「还差：」）', () => {
    render(
      <RenewalPreviewDialog
        draft={draft({ measures: [] })}
        open
        rendering={false}
        error={null}
        onClose={vi.fn()}
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )

    // 其他字段都齐（缺项集合为空），但没有措施 → canSubmit 仍是 false
    const button = screen.getByText('生成续封申请书').closest('button') as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(screen.getByText(/还差：/).textContent).toBe('还差：法院 / 执行案号 / 一条完整措施')
  })
})
