// @vitest-environment jsdom
/**
 * 预览弹窗的表单零件（jsdom）：`PersonFields` / `PartyDiffLine` / `MeasureRow`。
 *
 * 为什么这些断言值得存在（每条都对应一次真机翻车或一条不许破的约定）：
 * - 主体类型判错时律师必须能一键纠正，且纠正后抬头要跟着换栏名：
 *   法人看「统一社会信用代码」+ 法定代表人，自然人看「身份证号码」；
 * - 当事人档案比对的红字里，系统侧为空必须写「空」——渲染成 `系统为「」`
 *   律师会以为系统里存了一个看不见的值；
 * - 改财产类型要**立刻重算到期日**并把来源标成 computed，否则纸上会带着旧日期出门；
 * - 非账户类财产（不动产 / 动产 / 股权）填「财产描述」，账户类才填开户行与尾号，
 *   这两个字段决定了执行法官能不能找到钱；
 * - 手动清空到期日要落成 `null` 并把来源改成 manual，不能被自动重算又填回去。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { Measure, PartyDiff, Person } from '../types'
import { emptyMeasure, emptyPerson } from '../types'

import { Field, MeasureRow, PartyDiffLine, PersonFields } from './renewal-form-parts'

const NO_MISSING = new Set<string>()

function person(overrides: Partial<Person> = {}): Person {
  return { ...emptyPerson('legal'), ...overrides }
}

function measure(overrides: Partial<Measure> = {}): Measure {
  return { ...emptyMeasure(), ...overrides }
}

describe('PersonFields：主体类型决定栏名与额外栏', () => {
  it('法人：显示统一社会信用代码与法定代表人', () => {
    render(<PersonFields person={person({ name: '某某公司' })} prefix="applicant" missing={NO_MISSING} onChange={vi.fn()} />)

    expect(screen.getByText('统一社会信用代码')).toBeTruthy()
    expect(screen.getByText('法定代表人')).toBeTruthy()
    expect(screen.queryByText('身份证号码')).toBeNull()
  })

  it('自然人：显示身份证号码，不显示法定代表人', () => {
    render(
      <PersonFields
        person={person({ client_type: 'natural', name: '李四' })}
        prefix="respondents[0]"
        missing={NO_MISSING}
        onChange={vi.fn()}
      />,
    )

    expect(screen.getByText('身份证号码')).toBeTruthy()
    expect(screen.queryByText('统一社会信用代码')).toBeNull()
    expect(screen.queryByText('法定代表人')).toBeNull()
  })

  it('切主体类型把整个 person 交回去（识别层判错时的一键纠正）', () => {
    const onChange = vi.fn()
    render(
      <PersonFields
        person={person({ client_type: 'natural', name: '某某公司' })}
        prefix="applicant"
        missing={NO_MISSING}
        onChange={onChange}
      />,
    )

    fireEvent.change(screen.getByDisplayValue('自然人'), { target: { value: 'legal' } })

    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ client_type: 'legal', name: '某某公司' }))
  })

  it('缺项按 prefix 定位：被申请人的名字缺了只标在被申请人上', () => {
    render(
      <PersonFields
        person={person({ client_type: 'natural' })}
        prefix="respondents[1]"
        missing={new Set(['respondents[1].name', 'respondents[1].id_number'])}
        onChange={vi.fn()}
      />,
    )

    expect(screen.getByText('名称 / 姓名（缺）')).toBeTruthy()
    expect(screen.getByText('身份证号码（缺）')).toBeTruthy()
    // 地址没缺，不能跟着标红
    expect(screen.getByText('地址')).toBeTruthy()
  })

  it('改联系电话只动电话，不碰其它字段', () => {
    const onChange = vi.fn()
    render(
      <PersonFields
        person={person({ name: '某某公司', phone: '138****0001' })}
        prefix="applicant"
        missing={NO_MISSING}
        onChange={onChange}
      />,
    )

    fireEvent.change(screen.getByDisplayValue('138****0001'), { target: { value: '139****0002' } })

    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ phone: '139****0002', name: '某某公司' }))
  })
})

describe('PartyDiffLine：与系统档案不一致', () => {
  const diff: PartyDiff = {
    role: 'applicant',
    index: -1,
    client_id: 7,
    client_name: '某某公司',
    matched_by: 'name',
    fields: [
      { field: 'address', label: '地址', current: '', incoming: '示例市示例路1号' },
      { field: 'phone', label: '联系电话', current: '138****0001', incoming: '139****0002' },
    ],
  }

  it('系统侧为空写成「空」，不是一对空引号', () => {
    render(<PartyDiffLine diff={diff} syncing={false} onWriteBack={vi.fn()} />)

    expect(screen.getByText('与系统档案不一致 · 地址：系统为「空」')).toBeTruthy()
    expect(screen.getByText('与系统档案不一致 · 联系电话：系统为「138****0001」')).toBeTruthy()
  })

  it('点「写回」把整条差异交上去（调用方才能只送这几个字段）', () => {
    const onWriteBack = vi.fn()
    render(<PartyDiffLine diff={diff} syncing={false} onWriteBack={onWriteBack} />)

    fireEvent.click(screen.getByText('按此处写回当事人档案'))

    expect(onWriteBack).toHaveBeenCalledWith(diff)
  })

  it('写回进行中禁用按钮（重复点会写两次档）', () => {
    render(<PartyDiffLine diff={diff} syncing onWriteBack={vi.fn()} />)

    expect(screen.getByText('按此处写回当事人档案').closest('button')?.disabled).toBe(true)
  })

  it('没有差异时整块不渲染', () => {
    const { container } = render(<PartyDiffLine diff={null} syncing={false} onWriteBack={vi.fn()} />)
    expect(container.innerHTML).toBe('')
  })
})

describe('Field', () => {
  it('缺项后缀「（缺）」只加一次', () => {
    render(
      <Field label="法院" missing>
        <input readOnly />
      </Field>,
    )
    expect(screen.getByText('法院（缺）')).toBeTruthy()
  })
})

describe('MeasureRow：财产类型与到期日', () => {
  it('账户类财产填开户行与账号尾号', () => {
    render(
      <MeasureRow
        index={0}
        measure={measure({ asset_type: 'bank_deposit', institution: '示例银行', account_tail: '0001' })}
        missing={NO_MISSING}
        onChange={vi.fn()}
        onRemove={vi.fn()}
      />,
    )

    expect(screen.getByText('开户行 / 支付机构')).toBeTruthy()
    expect(screen.getByText('账号尾号')).toBeTruthy()
    expect(screen.queryByText('财产描述')).toBeNull()
  })

  it('非账户类财产改填「财产描述」（不动产/股权没有开户行）', () => {
    render(
      <MeasureRow
        index={1}
        measure={measure({ asset_type: 'real_estate', asset_detail: '位于XX区XX路XX号房产' })}
        missing={NO_MISSING}
        onChange={vi.fn()}
        onRemove={vi.fn()}
      />,
    )

    expect(screen.getByText('措施 2')).toBeTruthy()
    expect(screen.getByText('财产描述')).toBeTruthy()
    expect(screen.queryByText('开户行 / 支付机构')).toBeNull()
  })

  it('改财产类型按新期限重算到期日并标 computed', () => {
    const onChange = vi.fn()
    render(
      <MeasureRow
        index={0}
        measure={measure({ asset_type: 'bank_deposit', term_months: 12, freeze_start: '2025-01-16', freeze_end: '2026-01-16' })}
        missing={NO_MISSING}
        onChange={onChange}
        onRemove={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByDisplayValue('银行存款'), { target: { value: 'equity' } })

    const next = onChange.mock.calls.at(-1)?.[0] as Measure
    expect(next.asset_type).toBe('equity')
    expect(next.term_months).toBe(36)
    expect(next.freeze_end).toBe('2028-01-16')
    expect(next.derivation).toBe('computed')
  })

  it('没有起始日时改财产类型：到期日算不出来，来源退回 manual（不能编一个日期）', () => {
    const onChange = vi.fn()
    render(
      <MeasureRow
        index={0}
        measure={measure({ asset_type: 'bank_deposit', freeze_start: null, freeze_end: null })}
        missing={NO_MISSING}
        onChange={onChange}
        onRemove={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByDisplayValue('银行存款'), { target: { value: 'movable' } })

    const next = onChange.mock.calls.at(-1)?.[0] as Measure
    expect(next.freeze_end).toBeNull()
    expect(next.derivation).toBe('manual')
  })

  it('到期日为空时输入框留空（不渲染成字符串 null）', () => {
    render(
      <MeasureRow index={0} measure={measure({ freeze_end: null })} missing={NO_MISSING} onChange={vi.fn()} onRemove={vi.fn()} />,
    )

    expect((screen.getByLabelText('到期日') as HTMLInputElement).value).toBe('')
  })

  it('手动清空到期日：落成 null 并标 manual，不允许被自动重算填回', () => {
    const onChange = vi.fn()
    render(
      <MeasureRow
        index={0}
        measure={measure({ freeze_start: '2025-01-16', freeze_end: '2026-01-16', derivation: 'computed' })}
        missing={NO_MISSING}
        onChange={onChange}
        onRemove={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByDisplayValue('2026-01-16'), { target: { value: '' } })

    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ freeze_end: null, derivation: 'manual' }))
  })

  it('缺到期日时该栏标「（缺）」（这是最容易被漏掉的一项）', () => {
    render(
      <MeasureRow
        index={0}
        measure={measure()}
        missing={new Set(['measures[0].freeze_end', 'measures[0].debtor'])}
        onChange={vi.fn()}
        onRemove={vi.fn()}
      />,
    )

    expect(screen.getByText('到期日（缺）')).toBeTruthy()
    expect(screen.getByText('被执行人（缺）')).toBeTruthy()
  })

  it('「删除」把动作交给父级（措施列表的删减由弹窗负责）', () => {
    const onRemove = vi.fn()
    render(<MeasureRow index={0} measure={measure()} missing={NO_MISSING} onChange={vi.fn()} onRemove={onRemove} />)

    fireEvent.click(screen.getByText('删除'))

    expect(onRemove).toHaveBeenCalledTimes(1)
  })
})
