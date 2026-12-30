// @vitest-environment jsdom
/**
 * 多当事人可编辑预览面板（`PartyIntakePanel`）：渲染、我方/对方切换、纳入勾选、
 * 字段编辑、已有档案灰显、空态与取消。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { PartyIntakeRow } from './use-party-intake'
import { PartyIntakePanel } from './PartyIntakePanel'

const META = { filename: '判决书.png', model: '测试模型', warnings: [], hint: '' }

const rows: PartyIntakeRow[] = [
  {
    id: 'row-0',
    name: '某甲公司',
    rawStatus: '原告',
    legalStatus: 'plaintiff',
    agents: [{ name: '代理甲', role: '委托诉讼代理人', firm: '某律所', isLawyer: true }],
    side: 'PRINCIPAL',
    sideManual: false,
    included: true,
    entityType: 'legal',
    idNumber: '',
    address: '',
    legalRepresentative: '',
    archiveKind: 'existing',
    provider: '',
    clientId: 11,
    clientLabel: '某甲公司',
  },
  {
    id: 'row-1',
    name: '某乙公司',
    rawStatus: '被告',
    legalStatus: 'defendant',
    agents: [],
    side: 'OPPOSING',
    sideManual: false,
    included: true,
    entityType: 'legal',
    idNumber: 'TESTCODE0001',
    address: '测试地址 1 号',
    legalRepresentative: '测试代表人',
    archiveKind: 'enriched',
    provider: '企查查',
    clientId: null,
    clientLabel: '',
  },
  {
    id: 'row-2',
    name: '测试自然人',
    rawStatus: '被告',
    legalStatus: 'defendant',
    agents: [],
    side: 'PRINCIPAL',
    sideManual: false,
    included: true,
    entityType: 'natural',
    idNumber: '',
    address: '',
    legalRepresentative: '',
    archiveKind: 'natural',
    provider: '',
    clientId: null,
    clientLabel: '',
  },
]

function setup(over: Partial<Parameters<typeof PartyIntakePanel>[0]> = {}) {
  const props: Parameters<typeof PartyIntakePanel>[0] = {
    rows,
    meta: META,
    enriching: false,
    selectedCount: 3,
    onToggle: vi.fn(),
    onSide: vi.fn(),
    onChange: vi.fn(),
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    ...over,
  }
  return { ...render(<PartyIntakePanel {...props} />), props }
}

describe('PartyIntakePanel', () => {
  it('渲染三方与各自档案徽标', () => {
    setup()
    expect(screen.getByText('识别到 3 个当事人，由你确认是否加入及我方/对方')).toBeTruthy()
    expect(screen.getByText('已有档案 · 直接复用（不重复新建）')).toBeTruthy()
    expect(screen.getByText('已自动补全 · 来源 企查查')).toBeTruthy()
    // 「自然人」既是徽标也是主体类型下拉的选项，这里只确认徽标渲染了
    expect(screen.getAllByText('自然人').length).toBeGreaterThan(0)
    // 原文地位与代理人只读提示
    expect(screen.getByText(/原文地位：原告/)).toBeTruthy()
    expect(screen.getByText(/代理甲/)).toBeTruthy()
  })

  it('切换我方/对方与取消勾选都回调到上层', () => {
    const { props } = setup()
    fireEvent.click(screen.getByLabelText('某乙公司 选我方'))
    expect(props.onSide).toHaveBeenCalledWith('row-1', 'PRINCIPAL')
    fireEvent.click(screen.getByLabelText('纳入 测试自然人'))
    expect(props.onToggle).toHaveBeenCalledWith('row-2', false)
  })

  it('已有档案行字段灰显；自然人隐藏法定代表人字段', () => {
    setup()
    expect((screen.getByLabelText('某甲公司 证件号') as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByLabelText('某乙公司 住所地') as HTMLInputElement).disabled).toBe(false)
    expect(screen.queryByLabelText('测试自然人 法定代表人')).toBeNull()
    fireEvent.change(screen.getByLabelText('某乙公司 法定代表人'), { target: { value: '新代表人' } })
  })

  it('确认按钮回调与取消回调', () => {
    const { props } = setup()
    fireEvent.click(screen.getByRole('button', { name: /确认加入当事人（3）/ }))
    expect(props.onConfirm).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(props.onCancel).toHaveBeenCalledTimes(1)
  })

  it('空态：显示提示并可取消', () => {
    const onCancel = vi.fn()
    render(
      <PartyIntakePanel
        rows={[]}
        meta={META}
        enriching={false}
        selectedCount={0}
        onToggle={vi.fn()}
        onSide={vi.fn()}
        onChange={vi.fn()}
        onConfirm={vi.fn()}
        onCancel={onCancel}
      />,
    )
    expect(screen.getByText(/未从这份文书里识别出当事人/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onCancel).toHaveBeenCalledTimes(1)
  })
})
