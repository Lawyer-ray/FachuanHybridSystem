// @vitest-environment jsdom
/**
 * 非诉「待确认来件 / 待确认推进建议」两层队列的 DOM 测试：
 *
 * 1. `NonLitIntakeSlot`（自包含插槽）：空 → 整块不渲染；有 pending 卡 → 渲染标题/
 *    来源/摘要；点确认 → pending 卡消失、toast 提示、role="status" 公告、已收起区出现；
 *    点忽略 → 卡消失并进已收起；确认状态落 localStorage 且再挂载不回来（幂等防双击）。
 * 2. `NonlitIntakePanel`（纯展示 + 回调）：按钮 aria-label 带标题、已收起默认折叠可展开。
 * 3. `NonlitProposalCards`：步骤 `<ol>` 渲染；inactiveReason 时显示原因并禁用「应用」；
 *    点应用调用 onApply；错误态 role="alert" + 重试。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const toastMock = vi.hoisted(() => ({ success: vi.fn(), info: vi.fn(), error: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))

import { INTAKE_STORAGE_KEY, PROPOSAL_STORAGE_KEY, type PendingIntake, type ProgressProposal } from './nonlit-intake'
import { NonLitIntakeSlot, NonLitProposalSlot } from './NonLitIntakeSlot'
import { NonlitIntakePanel } from './NonlitIntakePanel'
import { NonlitProposalCards } from './NonlitProposalCards'

function seedIntakes(items: PendingIntake[]) {
  localStorage.setItem(INTAKE_STORAGE_KEY, JSON.stringify({ schemaVersion: 1, items }))
}

function seedProposals(items: ProgressProposal[]) {
  localStorage.setItem(PROPOSAL_STORAGE_KEY, JSON.stringify({ schemaVersion: 1, items }))
}

function intake(over: Partial<PendingIntake> = {}): PendingIntake {
  return {
    id: 'i1',
    title: '示例甲公司 回复函',
    source: '客户邮件',
    receivedAt: '2026-03-02',
    summary: '对第 5 条付款节点提出修改',
    status: 'pending',
    ...over,
  }
}

function proposal(over: Partial<ProgressProposal> = {}): ProgressProposal {
  return {
    id: 'p1',
    title: '补充税务清算阶段',
    steps: [
      { label: '新增阶段', detail: '税务清算' },
      { label: '挂交付物', detail: '清税证明' },
    ],
    status: 'pending',
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
})

describe('NonLitIntakeSlot（自包含插槽）', () => {
  it('本地无数据 → 整块返回 null（不渲染空卡）', () => {
    const { container } = render(<NonLitIntakeSlot />)
    expect(container.textContent).toBe('')
  })

  it('有 pending 来件 → 渲染标题 / 来源 / 日期 / 摘要与两枚带标题的可访问按钮', () => {
    seedIntakes([intake()])
    render(<NonLitIntakeSlot />)
    expect(screen.getByText('待确认来件')).toBeTruthy()
    expect(screen.getByText('示例甲公司 回复函')).toBeTruthy()
    expect(screen.getByText(/客户邮件 · 2026-03-02/)).toBeTruthy()
    expect(screen.getByText('对第 5 条付款节点提出修改')).toBeTruthy()
    expect(screen.getByRole('button', { name: '确认入台账：示例甲公司 回复函' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '忽略：示例甲公司 回复函' })).toBeTruthy()
  })

  it('点确认 → 卡从待确认区消失、toast 提示、role=status 公告、已收起出现并写回 localStorage', () => {
    seedIntakes([intake()])
    render(<NonLitIntakeSlot />)
    fireEvent.click(screen.getByRole('button', { name: '确认入台账：示例甲公司 回复函' }))
    expect(toastMock.success).toHaveBeenCalledWith('已确认入台账')
    expect(screen.queryByText('对第 5 条付款节点提出修改')).toBeNull()
    expect(screen.getByRole('status').textContent).toContain('已确认入台账：示例甲公司 回复函')
    expect(screen.getByText('已收起（1）')).toBeTruthy()
    const saved = JSON.parse(localStorage.getItem(INTAKE_STORAGE_KEY) ?? '') as {
      items: PendingIntake[]
    }
    expect(saved.items[0]).toMatchObject({ status: 'confirmed' })
  })

  it('确认后重新挂载：已确认的来件不再出现在待确认区（幂等状态已持久化）', () => {
    seedIntakes([intake()])
    const first = render(<NonLitIntakeSlot />)
    fireEvent.click(screen.getByRole('button', { name: '确认入台账：示例甲公司 回复函' }))
    first.unmount()
    render(<NonLitIntakeSlot />)
    expect(screen.queryByRole('button', { name: '确认入台账：示例甲公司 回复函' })).toBeNull()
    expect(screen.getByText('已收起（1）')).toBeTruthy()
  })

  it('点忽略 → 卡消失并进已收起，不弹确认 toast', () => {
    seedIntakes([intake()])
    render(<NonLitIntakeSlot />)
    fireEvent.click(screen.getByRole('button', { name: '忽略：示例甲公司 回复函' }))
    expect(screen.queryByText('对第 5 条付款节点提出修改')).toBeNull()
    expect(screen.getByRole('status').textContent).toContain('已忽略：示例甲公司 回复函')
    expect(screen.getByText('已收起（1）')).toBeTruthy()
    expect(toastMock.success).not.toHaveBeenCalled()
  })

  it('多条来件：按 receivedAt 降序渲染，确认第一条后焦点交接给下一条的确认按钮', () => {
    seedIntakes([
      intake({ id: 'old', title: '旧来件', receivedAt: '2026-01-01' }),
      intake({ id: 'new', title: '新来件', receivedAt: '2026-03-10' }),
    ])
    render(<NonLitIntakeSlot />)
    const buttons = screen.getAllByRole('button', { name: /^确认入台账：/ })
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      '确认入台账：新来件',
      '确认入台账：旧来件',
    ])
    fireEvent.click(buttons[0]!)
    expect(document.activeElement).toBe(screen.getByRole('button', { name: '确认入台账：旧来件' }))
  })
})

describe('NonlitIntakePanel（纯面板）', () => {
  it('空数组 → 返回 null', () => {
    const { container } = render(<NonlitIntakePanel intakes={[]} onConfirm={vi.fn()} onDismiss={vi.fn()} />)
    expect(container.textContent).toBe('')
  })

  it('「已收起（N）」默认折叠，点 summary 后可展开看到已确认/已忽略状态', () => {
    render(
      <NonlitIntakePanel
        intakes={[
          intake({ id: 'c1', title: '确认过的来件', status: 'confirmed' }),
          intake({ id: 'd1', title: '忽略过的来件', status: 'dismissed' }),
        ]}
        onConfirm={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )
    const details = screen.getByText('已收起（2）').closest('details')
    expect(details?.open).toBe(false)
    fireEvent.click(screen.getByText('已收起（2）'))
    expect(details?.open).toBe(true)
    expect(screen.getByText('确认过的来件')).toBeTruthy()
    expect(screen.getByText('已确认入台账')).toBeTruthy()
    expect(screen.getByText('忽略过的来件')).toBeTruthy()
    expect(screen.getByText('已忽略')).toBeTruthy()
  })

  it('回调参数：确认传 (id, target)、忽略传 id', () => {
    const onConfirm = vi.fn()
    const onDismiss = vi.fn()
    render(
      <NonlitIntakePanel
        intakes={[intake({ confirmedTarget: '台账 #3' }), intake({ id: 'i2', title: '另一封来函' })]}
        onConfirm={onConfirm}
        onDismiss={onDismiss}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: '确认入台账：示例甲公司 回复函' }))
    expect(onConfirm).toHaveBeenCalledWith('i1', '台账 #3')
    fireEvent.click(screen.getByRole('button', { name: '忽略：另一封来函' }))
    expect(onDismiss).toHaveBeenCalledWith('i2')
  })

  it('全部已处理（无 pending）时给一句说明，而不是空白卡', () => {
    render(
      <NonlitIntakePanel
        intakes={[intake({ status: 'confirmed' })]}
        onConfirm={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )
    expect(screen.getByText(/待确认的来件都已处理/)).toBeTruthy()
  })

  it('传 onOpenLedger 时在节头渲染「打开台账」并触发回调', () => {
    const onOpenLedger = vi.fn()
    render(
      <NonlitIntakePanel
        intakes={[intake()]}
        onConfirm={vi.fn()}
        onDismiss={vi.fn()}
        onOpenLedger={onOpenLedger}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: '打开台账' }))
    expect(onOpenLedger).toHaveBeenCalled()
  })
})

describe('NonlitProposalCards', () => {
  it('无建议且无错误 → 返回 null', () => {
    const { container } = render(
      <NonlitProposalCards proposals={[]} onApply={vi.fn()} onDismiss={vi.fn()} />,
    )
    expect(container.textContent).toBe('')
  })

  it('步骤按 <ol> 逐条渲染（label + detail）', () => {
    render(<NonlitProposalCards proposals={[proposal()]} onApply={vi.fn()} onDismiss={vi.fn()} />)
    const list = screen.getByText('补充税务清算阶段').closest('li')?.querySelector('ol')
    expect(list).toBeTruthy()
    const items = list?.querySelectorAll('li') ?? []
    expect(items).toHaveLength(2)
    expect(items[0]?.textContent).toContain('新增阶段')
    expect(items[0]?.textContent).toContain('税务清算')
    expect(items[1]?.textContent).toContain('挂交付物')
    expect(items[1]?.textContent).toContain('清税证明')
  })

  it('inactiveReason 非空 → 显示「已失效：…」并禁用「应用」', () => {
    render(
      <NonlitProposalCards
        proposals={[proposal({ inactiveReason: '合同阶段已变更' })]}
        onApply={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )
    expect(screen.getByText('已失效：合同阶段已变更')).toBeTruthy()
    expect((screen.getByRole('button', { name: '应用：补充税务清算阶段' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('点应用调用 onApply(id)，点忽略调用 onDismiss(id)', () => {
    const onApply = vi.fn()
    const onDismiss = vi.fn()
    render(<NonlitProposalCards proposals={[proposal()]} onApply={onApply} onDismiss={onDismiss} />)
    fireEvent.click(screen.getByRole('button', { name: '应用：补充税务清算阶段' }))
    expect(onApply).toHaveBeenCalledWith('p1')
    fireEvent.click(screen.getByRole('button', { name: '忽略：补充税务清算阶段' }))
    expect(onDismiss).toHaveBeenCalledWith('p1')
  })

  it('已应用 / 已忽略的不再出现在待确认区', () => {
    render(
      <NonlitProposalCards
        proposals={[proposal({ status: 'applied' }), proposal({ id: 'p2', title: '另一条建议', status: 'dismissed' })]}
        onApply={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )
    expect(screen.queryByText('补充税务清算阶段')).toBeNull()
    expect(screen.queryByText('另一条建议')).toBeNull()
  })

  it('错误态：role="alert" + 文案 + 点重试调用 onRetry（即使没有建议也渲染）', () => {
    const onRetry = vi.fn()
    render(
      <NonlitProposalCards proposals={[]} onApply={vi.fn()} onDismiss={vi.fn()} onRetry={onRetry} errorText="建议加载失败" />,
    )
    expect(screen.getByRole('alert').textContent).toContain('建议加载失败')
    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(onRetry).toHaveBeenCalled()
  })
})

describe('NonLitProposalSlot（自包含插槽）', () => {
  it('点应用 → toast 提示、建议移出待确认区并写回 localStorage', () => {
    seedProposals([proposal()])
    render(<NonLitProposalSlot />)
    fireEvent.click(screen.getByRole('button', { name: '应用：补充税务清算阶段' }))
    expect(toastMock.success).toHaveBeenCalledWith('已应用推进建议')
    expect(screen.queryByText('补充税务清算阶段')).toBeNull()
    const saved = JSON.parse(localStorage.getItem(PROPOSAL_STORAGE_KEY) ?? '') as { items: ProgressProposal[] }
    expect(saved.items[0]?.status).toBe('applied')
  })
})
