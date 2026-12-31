// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { LawyerQuery } from '../../api/contract'
import { LawyerMultiCombobox } from './LawyerMultiCombobox'
import { useLawyerChoices, type LawyerSource } from './use-lawyer-choices'

function lawyer(id: number, name: string) {
  return { id, real_name: name, phone: null, license_no: null, law_firm_name: null }
}

const LIST = [lawyer(1, '律师甲'), lawyer(2, '律师乙'), lawyer(3, '律师丙')]

/** 把 hook 与组件放在一起，方便直接驱动 choices */
function Harness({
  source,
  selected,
  onChange,
}: {
  source: LawyerSource
  selected: number[]
  onChange: (ids: number[]) => void
}) {
  const choices = useLawyerChoices(source, selected)
  return <LawyerMultiCombobox choices={choices} label="指派律师" selected={selected} onChange={onChange} />
}

function renderHarness(source: LawyerSource, selected: number[] = []) {
  const onChange = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = (sel: number[]) => (
    <QueryClientProvider client={qc}>
      <Harness source={source} selected={sel} onChange={onChange} />
    </QueryClientProvider>
  )
  const { rerender } = render(view(selected))
  return { onChange, rerender: (sel: number[]) => rerender(view(sel)) }
}

describe('LawyerMultiCombobox 分支覆盖', () => {
  it('本地数组源：按姓名/编号过滤，点击容器聚焦，↑↓ 循环，禁用已选候选', async () => {
    const { onChange } = renderHarness(LIST, [1])
    const input = screen.getByLabelText('指派律师') as HTMLInputElement
    // 点击容器聚焦并展开
    fireEvent.click(input.parentElement as HTMLElement)
    fireEvent.focus(input)
    expect(screen.getByRole('listbox')).toBeTruthy()
    // 本地源无关键词时展示全部，已选候选禁用标「已选」
    const picked = await screen.findByRole('option', { name: /律师甲.*已选/ })
    expect(picked.getAttribute('aria-disabled')).toBe('true')
    // 点击已选候选不重复添加
    fireEvent.mouseDown(picked)
    expect(onChange).not.toHaveBeenCalled()

    // 按编号过滤
    fireEvent.change(input, { target: { value: '2' } })
    const opt = await screen.findByRole('option', { name: /律师乙/ })
    expect(screen.queryByRole('option', { name: /律师丙/ })).toBeNull()
    fireEvent.mouseEnter(opt)
    fireEvent.keyDown(input, { key: 'ArrowUp' })
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.mouseDown(opt)
    expect(onChange).toHaveBeenCalledWith([1, 2])
  })

  it('Esc 关闭后再次 Esc 不报错；点击外部关闭', () => {
    renderHarness(LIST)
    const input = screen.getByLabelText('指派律师')
    fireEvent.focus(input)
    expect(screen.getByRole('listbox')).toBeTruthy()
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()
    fireEvent.keyDown(input, { key: 'Escape' })
    fireEvent.focus(input)
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('远端源：加载态、错误重试、分页按钮与空结果提示', async () => {
    const source = vi
      .fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(
        Array.from({ length: 31 }, (_, i) => lawyer((i + 1) * 100, `候选${i + 1}`)),
      )
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <Harness source={source as (q: LawyerQuery) => Promise<ReturnType<typeof lawyer>[]>} selected={[]} onChange={vi.fn()} />
      </QueryClientProvider>,
    )
    const input = screen.getByLabelText('指派律师')
    fireEvent.focus(input)
    // 初始无关键词 → 远端空输入提示（query enabled 但仍会请求一次，返回错误）
    await screen.findByRole('button', { name: '名单加载失败，重试' })
    fireEvent.click(screen.getByRole('button', { name: '名单加载失败，重试' }))
    // 重试拿到 31 条 → 下一页按钮出现，点下一页
    const next = await screen.findByRole('button', { name: '下一页' })
    fireEvent.click(next)
    expect(source).toHaveBeenCalledWith(expect.objectContaining({ beforeId: 3000, limit: 31 }))
    // 上一页按钮此时出现
    expect(screen.getByRole('button', { name: '上一页' })).toBeTruthy()
  })

  it('远端源无匹配 → 空态；已选 chip 名字用缓存防闪烁', async () => {
    const source = vi.fn(async ({ search }: LawyerQuery) =>
      search === '无此人' ? [] : [lawyer(5, '律师戊')],
    )
    const { rerender } = renderHarness(source as (q: LawyerQuery) => Promise<ReturnType<typeof lawyer>[]>, [5])
    const input = screen.getByLabelText('指派律师') as HTMLInputElement
    expect(await screen.findByText('律师戊')).toBeTruthy()
    fireEvent.focus(input)
    await screen.findByRole('option', { name: /律师戊.*已选/ })
    fireEvent.change(input, { target: { value: '无此人' } })
    await screen.findByText('没有匹配的律师')
    // 输入防抖窗口里已选 chip 名字仍在（缓存）
    expect(screen.getByText('律师戊')).toBeTruthy()
    // 新增一个选择后回传
    rerender([5])
    expect(screen.getByText('#5')).toBeTruthy()
  })
})
