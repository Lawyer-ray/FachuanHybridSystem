// @vitest-environment jsdom
/**
 * 项目（合同）详情页右栏「当事人」节的按需 OA 利冲复核测试。
 *
 * 契约：
 * - 开页不自动调用 `checkConflicts`（存量项目已在立项时过审批）；
 * - 点「利冲复核」按我方（PRINCIPAL）/ 对方（OPPOSING）分侧查 OA 并带 `contract_id`；
 * - 命中冲突时在当事人行渲染徽标，并自动在下方展开 `ConflictSidePanel` 详情。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const conflictApi = vi.hoisted(() => ({
  checkConflicts: vi.fn(),
}))
vi.mock('../../api/conflict', () => conflictApi)

import type { WorkbenchDeal } from '../../types'
import { RailParties } from './RailArchive'

function makeDeal(): WorkbenchDeal {
  return {
    id: 480,
    client: '示例买卖合同项目',
    ctype: '诉讼',
    lit: true,
    status: 'active',
    statusLabel: '在办',
    filingNo: '',
    from: '2026-12-31',
    amount: '',
    no: '',
    oaUrl: '',
    oaGuid: '',
    stages: ['一审'],
    partiesAll: [
      { name: '甲方公司', role: '委托人', ours: true, clientId: 10 },
      { name: '乙方公司', role: '对方当事人', ours: false, clientId: 20 },
    ],
    parties: {
      client: '甲方公司',
      other: '乙方公司',
    },
    team: [],
    primaryPhone: '',
    supps: [],
    customTerms: '',
    totalReceived: 0,
    totalInvoiced: 0,
    unpaidAmount: null,
    feeMode: '',
  } as unknown as WorkbenchDeal
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('RailParties 项目级按需利冲复核', () => {
  it('开页不自动查询；点「利冲复核」分侧调用合同 OA 利冲接口并展示徽标与详情', async () => {
    conflictApi.checkConflicts
      .mockResolvedValueOnce({
        verdict: 'none',
        advice: '没命中任何相关案件，可以接。',
        total: 0,
        hits: [],
        degraded_reason: null,
      })
      .mockResolvedValueOnce({
        verdict: 'block',
        advice: '命中在办案件，先别立项，走 OA 利冲审批确认能不能接。',
        total: 1,
        hits: [
          {
            role: '本所客户',
            project_name: '乙方公司常年法律顾问',
            project_no: '2026-001',
            customer_name: '乙方公司',
            status: '在办中',
            status_open: true,
            manager_name: '某律师',
            relation: '委托方',
            apptype: '常法',
            card_no: '',
          },
        ],
        degraded_reason: null,
      })

    render(
      <MemoryRouter>
        <RailParties deal={makeDeal()} />
      </MemoryRouter>,
    )

    expect(conflictApi.checkConflicts).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: /利冲复核/ }))

    await waitFor(() => expect(conflictApi.checkConflicts).toHaveBeenCalledTimes(2))
    expect(conflictApi.checkConflicts).toHaveBeenCalledWith({
      names: ['甲方公司'],
      side: 'PRINCIPAL',
      contract_id: 480,
    })
    expect(conflictApi.checkConflicts).toHaveBeenCalledWith({
      names: ['乙方公司'],
      side: 'OPPOSING',
      contract_id: 480,
    })

    expect(await screen.findByRole('button', { name: '冲突 1' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '无冲突' })).toBeTruthy()
    // 命中冲突的当事人详情自动展开
    expect(screen.getByText('乙方公司常年法律顾问')).toBeTruthy()
  })
})
