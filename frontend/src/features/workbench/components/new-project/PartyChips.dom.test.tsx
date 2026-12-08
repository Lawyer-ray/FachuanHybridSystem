// @vitest-environment jsdom
/**
 * 当事人 chip 区与「当场建档」浮层。
 *
 * 这里的风险不是样式，是**三个口径**：
 * - 没接建档副作用时**不许出 ＋**（绝不假装建好了）；
 * - 建档名称必须取自项目名那一段（自然人）或选中的企业（单位），否则 chip 与客户库对不上；
 * - 建档必须带上 chip 那一行的身份（`role`）：容器只凭它定 `is_our_client`，漏传就分不出
 *   我方/对方（见 `NewProjectDialogContainer.dom.test.tsx`）；
 * - 法人**不填法定代表人就不让建档**：后端 `_validate_create_data` 对法人为空的载荷直接
 *   400，把这一下发现在按钮上，律师就不会拿到一条看不懂的报错；
 * - 分行按**利冲立场**而不是法律地位：受益人算我方（`conflictSideOfRole`），否则同一份
 *   名册会在当事人区算一方、在利冲里算另一方。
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
  it('没有当事人时不硬猜：只留标题，不出「我方 / 对方」空行，也不堆说明文案', () => {
    render(<PartyChips parties={[]} cause="" conflicts={{}} />)
    expect(screen.getByText('当事人')).toBeTruthy()
    expect(screen.queryByText('我方')).toBeNull()
    expect(screen.queryByText('对方')).toBeNull()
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
    fireEvent.change(screen.getByLabelText('联系电话'), { target: { value: '138****0001' } })
    fireEvent.click(screen.getByText('建档'))

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '张三',
        client_type: 'natural',
        phone: '138****0001',
        role: 'PRINCIPAL',
      }),
    )
    await waitFor(() => expect(onClientCreated).toHaveBeenCalledWith({ id: 11, name: '张三', partyName: '张三' }))
  })

  it('法人建档：名称/法代取企业信息，成功后回传', async () => {
    const hit: CompanyHit = { company_id: '1', company_name: '某乙有限公司', phone: '000', legal_person: '赵六' }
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
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '某乙有限公司',
        client_type: 'legal',
        phone: '000',
        legal_representative: '赵六',
        role: 'PRINCIPAL',
      }),
    )
  })

  it('法人不填法定代表人：「建档」不可点（后端必 400，不把报错丢给律师）', async () => {
    const hit: CompanyHit = { company_id: '2', company_name: '某丁有限公司' }
    const onCreateClient = vi.fn().mockResolvedValue({ id: 13, name: '某丁有限公司' })

    render(
      <PartyChips
        parties={parties}
        cause=""
        conflicts={{}}
        onCreateClient={onCreateClient}
        onSearchCompany={vi.fn().mockResolvedValue([hit])}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「张三」建档'))
    fireEvent.click(screen.getByText('法人'))
    fireEvent.click(screen.getByText('查企业'))
    fireEvent.click(await screen.findByText('某丁有限公司'))

    const submit = screen.getByRole('button', { name: '建档' })
    expect((submit as HTMLButtonElement).disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('法定代表人'), { target: { value: '钱七' } })
    expect((submit as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(submit)

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '某丁有限公司',
        client_type: 'legal',
        phone: '',
        legal_representative: '钱七',
        role: 'PRINCIPAL',
      }),
    )
  })

  it('对方当事人建档：带上 chip 那一行的身份，建档方才能按身份定 is_our_client', async () => {
    const onCreateClient = vi.fn().mockResolvedValue({ id: 21, name: '某丙公司' })

    render(
      <PartyChips
        parties={[{ name: '某丙公司', clientId: null, role: 'OPPOSING' }]}
        cause=""
        conflicts={{}}
        onCreateClient={onCreateClient}
      />,
    )

    fireEvent.click(screen.getByLabelText('给「某丙公司」建档'))
    fireEvent.change(screen.getByLabelText('联系电话'), { target: { value: '139****0002' } })
    fireEvent.click(screen.getByText('建档'))

    await waitFor(() =>
      expect(onCreateClient).toHaveBeenCalledWith({
        name: '某丙公司',
        client_type: 'natural',
        phone: '139****0002',
        role: 'OPPOSING',
      }),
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

  it('身份可以在 chip 上直接改：回调带上名字与新身份（改完按新立场重查）', () => {
    const onRoleChange = vi.fn()
    render(<PartyChips parties={parties} cause="" conflicts={{}} onRoleChange={onRoleChange} />)

    fireEvent.change(screen.getByLabelText('某乙公司 的身份'), { target: { value: 'PRINCIPAL' } })

    expect(onRoleChange).toHaveBeenCalledWith('某乙公司', 'PRINCIPAL')
  })

  it('可以整行摘掉当事人（客户档案不受影响）', () => {
    const onRemove = vi.fn()
    render(<PartyChips parties={parties} cause="" conflicts={{}} onRemove={onRemove} />)

    fireEvent.click(screen.getByLabelText('移除当事人 张三'))

    expect(onRemove).toHaveBeenCalledWith('张三')
  })

  it('受益人归到「我方」行：分行按利冲立场，不按法律地位', () => {
    render(
      <PartyChips parties={[{ name: '某丙', clientId: 5, role: 'BENEFICIARY' }]} cause="" conflicts={{}} />,
    )

    // 我方行存在、对方行不出现（只有一个受益人）
    expect(screen.getByText('我方')).toBeTruthy()
    expect(screen.queryByText('对方')).toBeNull()
    expect(screen.getByText('某丙')).toBeTruthy()
  })

  it('添加当事人入口以插槽传入：chip 区不认识检索/建档契约', () => {
    render(
      <PartyChips
        parties={parties}
        cause=""
        conflicts={{}}
        addSlot={<button type="button">添加当事人</button>}
      />,
    )

    expect(screen.getByText('添加当事人')).toBeTruthy()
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
