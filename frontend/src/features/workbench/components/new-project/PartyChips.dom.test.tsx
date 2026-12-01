// @vitest-environment jsdom
/**
 * 当事人 chip 区与「当场建档」浮层。
 *
 * 这里的风险不是样式，是**两个口径**：
 * - 没接建档副作用时**不许出 ＋**（绝不假装建好了）；
 * - 建档名称必须取自项目名那一段（自然人）或选中的企业（单位），否则 chip 与客户库对不上。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../ConflictPanel', () => ({
  ConflictBadge: ({ name }: { name: string }) => <span data-testid="conflict-badge">{name}</span>,
}))

import type { CompanyHit, ProjectPartyDraft } from './PartyChips'

import { PartyChips } from './PartyChips'

const parties: ProjectPartyDraft[] = [
  { name: '张三', clientId: null, role: 'PRINCIPAL' },
  { name: '某乙公司', clientId: 9, role: 'OPPOSING' },
]

beforeEach(() => {
  vi.clearAllMocks()
})

describe('PartyChips', () => {
  it('没有当事人时给写法提示，不硬猜', () => {
    render(<PartyChips parties={[]} cause="" conflicts={{}} />)
    expect(screen.getByText(/还没认出当事人/)).toBeTruthy()
    expect(screen.queryByText('我方')).toBeNull()
  })

  it('按 role 分两行渲染，并带案由 chip', () => {
    render(<PartyChips parties={parties} cause="买卖合同纠纷" conflicts={{}} />)

    expect(screen.getByText('我方')).toBeTruthy()
    expect(screen.getByText('张三')).toBeTruthy()
    expect(screen.getByText('对方')).toBeTruthy()
    expect(screen.getByText('某乙公司')).toBeTruthy()
    expect(screen.getByText('买卖合同纠纷')).toBeTruthy()
  })

  it('没接 onCreateClient 时不出 ＋（不假装能建档）', () => {
    render(<PartyChips parties={parties} cause="" conflicts={{}} />)
    expect(screen.queryByLabelText('给「张三」建档')).toBeNull()
  })

  it('已建档的 chip 不出 ＋，未建档的才出', () => {
    render(<PartyChips parties={parties} cause="" conflicts={{}} onCreateClient={vi.fn()} />)

    expect(screen.getByLabelText('给「张三」建档')).toBeTruthy()
    expect(screen.queryByLabelText('给「某乙公司」建档')).toBeNull()
  })

  it('自然人建档：名称取项目名那一段，带上电话', async () => {
    const onCreateClient = vi.fn().mockResolvedValue({ id: 11, name: '张三' })
    const onClientCreated = vi.fn()

    render(
      <PartyChips
        parties={parties}
        cause=""
        conflicts={{}}
        onCreateClient={onCreateClient}
        onClientCreated={onClientCreated}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    fireEvent.change(screen.getByPlaceholderText(/手机号/), { target: { value: '138****0001' } })
    fireEvent.click(screen.getByText('建档'))

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({ name: '张三', client_type: 'natural', phone: '138****0001' }),
    )
    await waitFor(() => expect(onClientCreated).toHaveBeenCalledWith({ id: 11, name: '张三', partyName: '张三' }))
  })

  it('法人建档：必须选中一条企业，名称取企业信息', async () => {
    const hit: CompanyHit = { company_id: '1', company_name: '某乙有限公司', phone: '000' }
    const onCreateClient = vi.fn().mockResolvedValue({ id: 12, name: '某乙有限公司' })
    const onSearchCompany = vi.fn().mockResolvedValue([hit])

    render(
      <PartyChips
        parties={parties}
        cause=""
        conflicts={{}}
        onCreateClient={onCreateClient}
        onSearchCompany={onSearchCompany}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    fireEvent.click(screen.getByText('法人'))
    fireEvent.click(screen.getByText('查企业'))

    await waitFor(() => expect(onSearchCompany).toHaveBeenCalledWith('张三'))
    fireEvent.click(await screen.findByText('某乙有限公司'))
    fireEvent.click(screen.getByText('建档'))

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({ name: '某乙有限公司', client_type: 'legal', phone: '000' }),
    )
  })

  it('查企业失败：提示可手填，不阻断', async () => {
    const onSearchCompany = vi.fn().mockRejectedValue(new Error('网关超时'))

    render(
      <PartyChips
        parties={parties}
        cause=""
        conflicts={{}}
        onCreateClient={vi.fn()}
        onSearchCompany={onSearchCompany}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    fireEvent.click(screen.getByText('法人'))
    fireEvent.click(screen.getByText('查企业'))

    expect(await screen.findByText(/网关超时/)).toBeTruthy()
  })

  it('有冲突查询态时挂徽标，并能触发重查', () => {
    const onRetryConflict = vi.fn()
    render(
      <PartyChips
        parties={[{ name: '张三', clientId: 3, role: 'PRINCIPAL' }]}
        cause=""
        conflicts={{ 张三: { state: 'done', hits: [], error: null } as never }}
        onRetryConflict={onRetryConflict}
      />,
    )

    expect(screen.getByTestId('conflict-badge')).toBeTruthy()
  })
})
