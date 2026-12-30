// @vitest-environment jsdom
/**
 * 小工具页 · 企业信息查询块测试（jsdom）。
 *
 * 面板本体（`CompanyLookupPanel`）有独立测试；这里只 mock 面板验证壳的接线：
 * 空关键词不展开、查询后才渲染面板（context=library）、选中结果给只读提示、
 * 面板「收起」后回到初始说明。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const panelProps = vi.hoisted(() => ({
  last: null as null | { keyword: string; context?: string },
  onPick: null as null | ((input: { prefill: unknown; existingClientId: number | null; companyName: string }) => void),
  onBack: null as null | (() => void),
}))

vi.mock('@/components/shared/CompanyLookupPanel', () => ({
  CompanyLookupPanel: (p: {
    keyword: string
    context?: string
    onPick: (input: { prefill: unknown; existingClientId: number | null; companyName: string }) => void
    onBack: () => void
  }) => {
    panelProps.last = { keyword: p.keyword, context: p.context }
    panelProps.onPick = p.onPick
    panelProps.onBack = p.onBack
    return <div>COMPANY_PANEL:{p.keyword}</div>
  },
}))

import { CompanyLookupBlock } from './CompanyLookupBlock'

describe('CompanyLookupBlock', () => {
  it('初始只有说明文案；空关键词提交不展开面板', () => {
    render(<CompanyLookupBlock />)
    expect(screen.getByText(/候选需人工点选/)).toBeTruthy()
    expect(screen.queryByText(/COMPANY_PANEL/)).toBeNull()
    const submit = screen.getByRole('button', { name: '查询' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    fireEvent.click(submit)
    expect(screen.queryByText(/COMPANY_PANEL/)).toBeNull()
  })

  it('输入关键词点查询 → 以 context=library 渲染面板；选中给只读提示；收起后归还', () => {
    render(<CompanyLookupBlock />)
    const input = screen.getByLabelText('企业名称关键词')
    fireEvent.change(input, { target: { value: '  某乙贸易  ' } })
    fireEvent.click(screen.getByRole('button', { name: '查询' }))

    expect(screen.getByText('COMPANY_PANEL:某乙贸易')).toBeTruthy()
    expect(panelProps.last).toEqual({ keyword: '某乙贸易', context: 'library' })
    expect(screen.queryByText(/候选需人工点选/)).toBeNull()

    act(() => {
      panelProps.onPick?.({
        prefill: { name: '某乙贸易有限公司' },
        existingClientId: null,
        companyName: '某乙贸易有限公司',
      })
    })
    expect(screen.getByText(/已取到「某乙贸易有限公司」的工商信息/)).toBeTruthy()

    act(() => {
      panelProps.onBack?.()
    })
    expect(screen.queryByText(/COMPANY_PANEL/)).toBeNull()
    expect(screen.getByText(/候选需人工点选/)).toBeTruthy()
  })

  it('表单 submit（回车）同样触发查询', () => {
    const { container } = render(<CompanyLookupBlock />)
    fireEvent.change(screen.getByLabelText('企业名称关键词'), { target: { value: '某丙公司' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)
    expect(screen.getByText('COMPANY_PANEL:某丙公司')).toBeTruthy()
  })
})
