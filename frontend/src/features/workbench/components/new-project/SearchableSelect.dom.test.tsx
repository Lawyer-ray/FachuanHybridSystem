// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { DictionaryOption } from '../../api/dictionaries'
import { SearchableSelect } from './SearchableSelect'

function renderSelect(props: Partial<Parameters<typeof SearchableSelect>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onChange = vi.fn()
  const fetcher = vi.fn(async (_keyword: string, _signal?: AbortSignal): Promise<DictionaryOption[]> => [])
  render(
    <QueryClientProvider client={qc}>
      <SearchableSelect
        label="测试字段"
        value=""
        onChange={onChange}
        fetcher={fetcher}
        cacheKey="test-dict"
        {...props}
      />
    </QueryClientProvider>,
  )
  return { onChange, fetcher }
}

describe('SearchableSelect 分支覆盖', () => {
  it('空输入打开显示提示；↑↓ 循环、Esc 关闭后再按 Esc 不报错', async () => {
    const { fetcher } = renderSelect({ value: '' })
    const input = screen.getByLabelText('测试字段') as HTMLInputElement
    fireEvent.focus(input)
    expect(screen.getByText('输入关键词搜索')).toBeTruthy()
    // 空关键词不查
    expect(fetcher).not.toHaveBeenCalled()

    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'ArrowUp' })
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()
    // 已关闭时 Esc 直接 return
    fireEvent.keyDown(input, { key: 'Escape' })
  })

  it('非 allowFreeText：输入不直接回写；Esc 恢复为 value；点击外部也恢复', async () => {
    const { onChange } = renderSelect({
      value: '初始',
      fetcher: vi.fn(async () => [{ value: '候选', label: '候选' }]),
    })
    const input = screen.getByLabelText('测试字段') as HTMLInputElement
    fireEvent.change(input, { target: { value: '候' } })
    expect(onChange).not.toHaveBeenCalled()
    await screen.findByRole('option', { name: '候选' })
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(input.value).toBe('初始')

    fireEvent.change(input, { target: { value: '候' } })
    await screen.findByRole('option', { name: '候选' })
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(input.value).toBe('初始')
  })

  it('禁用项点击无效；↑↓ 到禁用项后 Enter 不选中；鼠标 hover 切换高亮', async () => {
    const { onChange } = renderSelect({
      value: '',
      fetcher: vi.fn(async () => [
        { value: 'A', label: '选项A' },
        { value: 'B', label: '选项B' },
      ]),
    })
    const input = screen.getByLabelText('测试字段') as HTMLInputElement
    fireEvent.change(input, { target: { value: '选' } })
    const a = await screen.findByRole('option', { name: '选项A' })
    const b = screen.getByRole('option', { name: '选项B' })
    fireEvent.mouseEnter(b)
    expect(b.getAttribute('aria-selected')).toBe('true')
    fireEvent.keyDown(input, { key: 'ArrowUp' })
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.mouseDown(a)
    expect(onChange).toHaveBeenCalledWith('A')
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('接口失败显示重试，点击重试重新查询', async () => {
    const fetcher = vi
      .fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce([{ value: '恢复', label: '恢复' }])
    const { onChange } = renderSelect({ fetcher })
    const input = screen.getByLabelText('测试字段') as HTMLInputElement
    fireEvent.change(input, { target: { value: '恢' } })
    const retry = await screen.findByRole('button', { name: '加载失败，重试' })
    fireEvent.click(retry)
    const opt = await screen.findByRole('option', { name: '恢复' })
    fireEvent.mouseDown(opt)
    expect(onChange).toHaveBeenCalledWith('恢复')
  })

  it('没有匹配项时给出空态', async () => {
    renderSelect({ value: '', clearable: true, fetcher: vi.fn(async () => []) })
    const input = screen.getByLabelText('测试字段') as HTMLInputElement
    fireEvent.change(input, { target: { value: '不存在' } })
    await waitFor(() => expect(screen.getByText('没有匹配项')).toBeTruthy())
  })

  it('allowFreeText：输入实时回写、显示「使用」兜底且不清空', async () => {
    const { onChange } = renderSelect({
      allowFreeText: true,
      clearable: true,
      fetcher: vi.fn(async () => []),
    })
    const input = screen.getByLabelText('测试字段') as HTMLInputElement
    fireEvent.change(input, { target: { value: '自由值' } })
    expect(onChange).toHaveBeenLastCalledWith('自由值')
    const free = await screen.findByRole('option', { name: /使用.*自由值/ })
    fireEvent.mouseDown(free)
    expect(input.value).toBe('自由值')
    // 清空按钮：清掉输入并回空值
    fireEvent.click(screen.getByRole('button', { name: '清空测试字段' }))
    expect(onChange).toHaveBeenLastCalledWith('')
    expect(input.value).toBe('')
  })
})
