// @vitest-environment jsdom
/**
 * 当事人 chip 上的利冲徽标接线（`PartyChips` + 真实 `ConflictBadge`）。
 *
 * `PartyChips.dom.test.tsx` 把 `ConflictPanel` 换成了替身，只验「有查询态就挂徽标」；
 * 这里换成真组件，钉住徽标与重查之间的那根线：
 * - 徽标上的结论来自本次预查（「冲突 2」带条数），点开是建议 + 命中 + 免责行；
 * - 「没查成」的徽标必须能**直接重查**（否则律师只有「跳过利冲去立项」一条路）；
 * - 重查要带上这个 chip 的**身份**，否则换个立场重查的结论会被贴回旧立场。
 * 顺带钉住「＋」是开合开关：连点两下要收起浮层，不能越点越多。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ConflictLookup } from '../ConflictPanel'
import { PartyChips } from './PartyChips'

const NOT_CHECKED: ConflictLookup = {
  loading: false,
  result: { verdict: 'unknown', advice: '', total: 0, hits: [], degraded_reason: 'OA 登录态已失效' },
  error: null,
}

const BLOCKED: ConflictLookup = {
  loading: false,
  error: null,
  result: {
    verdict: 'block',
    advice: '命中在办案件，先别立项',
    total: 2,
    degraded_reason: null,
    hits: [
      {
        role: '本所客户',
        project_name: '某某借款案',
        project_no: 'OA0007',
        customer_name: '乙实业',
        status: '在办中',
        status_open: true,
        manager_name: '王律师',
        relation: '被告',
        apptype: '诉讼',
        card_no: '',
      },
    ],
  },
}

const PARTIES = [{ name: '乙实业', clientId: 9, role: 'OPPOSING' as const }]

describe('PartyChips 利冲徽标', () => {
  it('「没查成」的徽标点开后能直接重查，并带上这枚 chip 的身份', () => {
    const onRetryConflict = vi.fn()
    render(
      <PartyChips
        parties={PARTIES}
        cause=""
        conflicts={{ 乙实业: NOT_CHECKED }}
        onRetryConflict={onRetryConflict}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '没查成' }))
    expect(screen.getByText(/没查成：OA 登录态已失效/)).toBeTruthy()
    expect(screen.getByText('预查结果，正式结论以 OA 立项申请里的利冲审批为准')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '重查' }))

    expect(onRetryConflict).toHaveBeenCalledWith('乙实业', 'OPPOSING')
  })

  it('有冲突时徽标带条数与建议；没接重查回调就不出「重查」按钮', () => {
    render(<PartyChips parties={PARTIES} cause="" conflicts={{ 乙实业: BLOCKED }} />)

    fireEvent.click(screen.getByRole('button', { name: '冲突 2' }))

    expect(screen.getByText('命中在办案件，先别立项')).toBeTruthy()
    expect(screen.getByText('某某借款案')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '重查' })).toBeNull()
  })
})

describe('PartyChips 建档浮层的开合', () => {
  it('点「＋」打开建档浮层，再点一次收起（不是叠一层）', () => {
    render(
      <PartyChips
        parties={[{ name: '张三', clientId: null, role: 'PRINCIPAL' }]}
        cause=""
        conflicts={{}}
        onCreateClient={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    expect(screen.getByText('给「张三」建档')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    expect(screen.queryByText('给「张三」建档')).toBeNull()
  })
})
