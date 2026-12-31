// @vitest-environment jsdom
/**
 * 子项目表单：律师多选 combobox + 法院 / 案由可搜索下拉。
 *
 * 钉住 owner 的两条要求：
 * 1. 指派律师只有一个控件：已选 chip 内嵌在搜索框容器里，输入即搜、选中即加、× / Backspace 删；
 * 2. 法院与案由从词库搜（可自由输入兜底），清空 = 跟随项目。
 * 全部用假数据，不发真实请求。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { LawyerQuery } from '../../api/contract'

const api = vi.hoisted(() => ({
  fetchCourts: vi.fn(),
  fetchCauses: vi.fn(),
}))

vi.mock('../../api/dictionaries', () => ({
  fetchCourts: api.fetchCourts,
  fetchCauses: api.fetchCauses,
}))

import { SubProjectList, type SubProjectPayload } from './SubProjectList'

const LAWYERS = [
  { id: 1, real_name: '律师甲', phone: null, license_no: null, law_firm_name: null },
  { id: 2, real_name: '律师乙', phone: null, license_no: null, law_firm_name: null },
  { id: 3, real_name: '律师丙', phone: null, license_no: null, law_firm_name: null },
]

const COURT = '测试市中级人民法院'
const CAUSE = '测试合同纠纷'

function makeSource() {
  return vi.fn(async ({ ids, search }: LawyerQuery) => {
    if (ids) return LAWYERS.filter((l) => ids.includes(l.id))
    const kw = (search ?? '').trim()
    if (!kw) return LAWYERS
    return LAWYERS.filter((l) => (l.real_name ?? '').includes(kw) || String(l.id) === kw)
  })
}

function renderList(opts: { source?: ReturnType<typeof makeSource>; caseType?: string } = {}) {
  const onChange = vi.fn()
  const source = opts.source ?? makeSource()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SubProjectList caseType={opts.caseType ?? 'civil'} lawyers={source} onChange={onChange} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByLabelText('子项目'))
  fireEvent.change(screen.getByLabelText('子项目 1 名称'), { target: { value: '诉甲公司' } })
  return { onChange, source }
}

function lastPayload(onChange: ReturnType<typeof vi.fn>): SubProjectPayload {
  const calls = onChange.mock.calls
  return (calls[calls.length - 1]?.[0] ?? {}) as SubProjectPayload
}

beforeEach(() => {
  vi.clearAllMocks()
  api.fetchCourts.mockImplementation(async (keyword: string) =>
    keyword.includes('中院') || keyword.includes('人民法院')
      ? [{ value: COURT, label: COURT }]
      : [],
  )
  api.fetchCauses.mockImplementation(async (keyword: string) =>
    CAUSE.includes(keyword) || keyword.includes('合同')
      ? [
          { value: CAUSE, label: CAUSE, hint: 'civil' },
          { value: '测试合同纠纷', label: '测试合同纠纷', hint: 'code-2' },
        ]
      : [],
  )
})

describe('指派律师：单一 combobox（搜索 + 已选 chip 同一个容器）', () => {
  it('输入搜索、Enter 选中后 chip 出现在输入框容器内，可 × 删除，空输入 Backspace 删最后一个', async () => {
    const { onChange } = renderList()
    const input = screen.getByLabelText('子项目 1 指派律师') as HTMLInputElement
    expect(input.getAttribute('role')).toBe('combobox')
    // 没有独立的「+ 指派律师」下拉了
    expect(screen.queryByRole('combobox', { name: '指派律师' })).toBeNull()

    fireEvent.change(input, { target: { value: '律师甲' } })
    const option = await screen.findByRole('option', { name: /律师甲.*#1/ })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.lawyerIds).toEqual([1]))
    // chip 在同一个容器（combobox 所在容器）里，不是另一个区域
    const container = input.parentElement as HTMLElement
    expect(within(container).getByText('律师甲')).toBeTruthy()
    expect(within(container).getByText('#1')).toBeTruthy()
    expect(input.value).toBe('')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(option.isConnected).toBe(false)

    // 再选一个：律师乙
    fireEvent.change(input, { target: { value: '律师乙' } })
    await screen.findByRole('option', { name: /律师乙.*#2/ })
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.lawyerIds).toEqual([1, 2]))
    expect(within(container).getByText('律师乙')).toBeTruthy()

    // × 删除律师甲
    fireEvent.click(screen.getByRole('button', { name: '移除 律师甲' }))
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.lawyerIds).toEqual([2]))

    // 空输入 Backspace 删除最后一个 chip
    fireEvent.keyDown(input, { key: 'Backspace' })
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.lawyerIds).toEqual([]))
    expect(within(container).queryByText('律师乙')).toBeNull()
  })

  it('↑↓ 切换候选、已选候选禁用、Esc 与点击外部关闭、Enter 不冒泡触发外层表单', async () => {
    const source = makeSource()
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault())
    const onChange = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <form onSubmit={onSubmit}>
          <SubProjectList caseType="civil" lawyers={source} onChange={onChange} />
        </form>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByLabelText('子项目'))
    fireEvent.change(screen.getByLabelText('子项目 1 名称'), { target: { value: '诉甲公司' } })
    const input = screen.getByLabelText('子项目 1 指派律师')
    fireEvent.change(input, { target: { value: '律师' } })
    await screen.findByRole('option', { name: /律师甲.*#1/ })

    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.lawyerIds).toEqual([2]))
    expect(onSubmit).not.toHaveBeenCalled()

    // 已选候选标「已选」且禁用
    fireEvent.change(input, { target: { value: '律师' } })
    const picked = await screen.findByRole('option', { name: /律师乙.*已选/ })
    expect(picked.getAttribute('aria-disabled')).toBe('true')

    // Esc 关闭
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()

    // 重新聚焦再点外部关闭
    fireEvent.focus(input)
    expect(screen.getByRole('listbox')).toBeTruthy()
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('listbox')).toBeNull()
  })
})

describe('法院 / 案由可搜索下拉', () => {
  it('法院：输入关键词（含「中院」简称）防抖后出候选，选中回填全称，清空 = 跟随项目', async () => {
    const { onChange } = renderList()
    const court = screen.getByLabelText('子项目 1 法院') as HTMLInputElement
    expect(court.getAttribute('role')).toBe('combobox')

    fireEvent.change(court, { target: { value: '测试中院' } })
    const option = await screen.findByRole('option', { name: COURT })
    expect(api.fetchCourts).toHaveBeenCalledWith('测试中院', expect.any(AbortSignal))
    fireEvent.mouseDown(option)

    expect(court.value).toBe(COURT)
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.court).toBe(COURT))

    fireEvent.click(screen.getByRole('button', { name: '清空子项目 1 法院' }))
    expect(court.value).toBe('')
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.court).toBe(''))
  })

  it('法院：未收录的仲裁委可以自由输入（「使用 xxx」兜底）', async () => {
    const { onChange } = renderList()
    const court = screen.getByLabelText('子项目 1 法院') as HTMLInputElement
    fireEvent.change(court, { target: { value: '某仲裁委员会' } })
    const free = await screen.findByRole('option', { name: /使用.*某仲裁委员会/ })
    fireEvent.mouseDown(free)
    expect(court.value).toBe('某仲裁委员会')
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.court).toBe('某仲裁委员会'))
  })

  it('案由：模糊过滤并选中，重名条目显示区分信息，清空 = 跟随项目', async () => {
    const { onChange } = renderList()
    const cause = screen.getByLabelText('子项目 1 案由') as HTMLInputElement

    fireEvent.change(cause, { target: { value: '合同' } })
    const options = await screen.findAllByRole('option', { name: /测试合同纠纷/ })
    expect(options.length).toBeGreaterThanOrEqual(2)
    expect(options.some((o) => (o.textContent ?? '').includes('code-2'))).toBe(true)
    fireEvent.mouseDown(options[0] as HTMLElement)

    expect(cause.value).toBe(CAUSE)
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.cause).toBe(CAUSE))

    fireEvent.click(screen.getByRole('button', { name: '清空子项目 1 案由' }))
    expect(cause.value).toBe('')
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.cause).toBe(''))
  })

  it('案由：词库没有的也能用「使用 xxx」自由输入', async () => {
    const { onChange } = renderList()
    const cause = screen.getByLabelText('子项目 1 案由') as HTMLInputElement
    fireEvent.change(cause, { target: { value: '自定义案由' } })
    const free = await screen.findByRole('option', { name: /使用.*自定义案由/ })
    fireEvent.mouseDown(free)
    expect(cause.value).toBe('自定义案由')
    await waitFor(() => expect(lastPayload(onChange).subProjects?.[0]?.cause).toBe('自定义案由'))
  })
})
