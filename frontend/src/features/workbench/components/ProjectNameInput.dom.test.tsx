// @vitest-environment jsdom
/**
 * 项目名输入框：边打边给候选，并且**只替换光标所在那一段**。
 *
 * 三条交互规则是这一版的全部价值，也是最容易回退的地方：
 * ① 选当事人后缺「诉」要自动补上（`甲` → `甲诉`），否则名字不成立；
 * ② 键盘 ↑↓/Enter/Esc 必须能用（律师写名字用键盘，鼠标点下拉很慢）；
 * ③ 下方「系统怎么理解这个名字」的标签只认词库里有的案由，认不出就显示「未识别」，
 *    不能猜一个出来（截错比不截更糟）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  listCauseDictionary: vi.fn(),
  searchClientSuggestions: vi.fn(),
  searchCauseSuggestions: vi.fn(),
}))

vi.mock('../api/project-name', () => ({
  listCauseDictionary: h.listCauseDictionary,
  searchClientSuggestions: h.searchClientSuggestions,
  searchCauseSuggestions: h.searchCauseSuggestions,
}))

import { ProjectNameInput } from './ProjectNameInput'

/**
 * 受控输入 + 模拟"光标停在末尾"：
 * 直接把 selectionRange 设到末尾再 focus（组件 onFocus 会读 selectionStart 并打开下拉），
 * 比 fireEvent.change 更贴近真实——change 之后 React 会把 value 复位成 prop 值。
 */
function renderInput(initial = '', { focus = true }: { focus?: boolean } = {}) {
  const onChange = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={qc}>
      <ProjectNameInput id="name" value={initial} onChange={onChange} placeholder="例：甲诉乙" />
    </QueryClientProvider>,
  )
  const input = screen.getByPlaceholderText('例：甲诉乙') as HTMLInputElement
  if (initial && focus) {
    input.setSelectionRange(initial.length, initial.length)
    fireEvent.focus(input)
  }
  return { ...utils, input, onChange }
}

beforeEach(() => {
  vi.clearAllMocks()
  h.listCauseDictionary.mockResolvedValue(['买卖合同纠纷', '民间借贷纠纷'])
  h.searchClientSuggestions.mockResolvedValue([{ label: '某市百货有限公司', hint: '委托人' }])
  h.searchCauseSuggestions.mockResolvedValue([{ label: '买卖合同纠纷', hint: '案由' }])
})

describe('候选下拉', () => {
  it('聚焦后按当前片段查当事人与案由，并分两组显示', async () => {
    renderInput('某市百')
    await waitFor(() => expect(screen.getByText('当事人')).toBeTruthy())
    // 「案由」既是分组标题也是解析 chip 的标签，这里只认分组标题（<p>）
    expect(screen.getByText('案由', { selector: 'p' })).toBeTruthy()
    expect(h.searchClientSuggestions).toHaveBeenCalledWith('某市百')
    expect(h.searchCauseSuggestions).toHaveBeenCalledWith('某市百')
  })

  it('查不到时明确说「没有匹配」，不是空白下拉', async () => {
    h.searchClientSuggestions.mockResolvedValue([])
    h.searchCauseSuggestions.mockResolvedValue([])
    renderInput('zzz')
    await waitFor(() => expect(screen.getByText('没有匹配的当事人或案由')).toBeTruthy())
  })

  it('点候选只替换当前片段，并在缺「诉」时自动补上', async () => {
    const { onChange } = renderInput('某市百')
    const option = await screen.findByText('某市百货有限公司')
    fireEvent.mouseDown(option)
    expect(onChange).toHaveBeenCalledWith('某市百货有限公司诉')
    // 选中后收起下拉
    expect(screen.queryByText('当事人')).toBeNull()
  })

  it('已有前文的当事人时只替换光标所在片段，不冲掉前面写好的', async () => {
    const { onChange } = renderInput('甲公司诉某市百')
    const option = await screen.findByText('某市百货有限公司')
    fireEvent.mouseDown(option)
    expect(onChange).toHaveBeenCalledWith('甲公司诉某市百货有限公司')
  })
})

describe('键盘操作', () => {
  it('↓/↑ 移动高亮、Enter 插入、Esc 关闭', async () => {
    const { input, onChange } = renderInput('某市百')
    await screen.findByText('当事人')

    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'ArrowUp' })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onChange).toHaveBeenCalled()

    onChange.mockClear()
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByText('当事人')).toBeNull()
    expect(onChange).not.toHaveBeenCalled()
  })

  it('没有候选时按键不干扰输入', () => {
    const onChange = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <ProjectNameInput id="name" value="" onChange={onChange} placeholder="例：甲诉乙" />
      </QueryClientProvider>,
    )
    fireEvent.keyDown(screen.getByPlaceholderText('例：甲诉乙'), { key: 'Enter' })
    expect(onChange).not.toHaveBeenCalled()
  })
})

describe('解析标签：只认词库里的案由', () => {
  it('认出原告/被告/案由后显示三个标签', async () => {
    renderInput('某市百货有限公司诉乙某买卖合同纠纷', { focus: false })
    // 案由要等词库拉回来才认得出来（词库是异步的），所以直接等那条 chip
    await waitFor(() => expect(screen.getByText('买卖合同纠纷')).toBeTruthy())
    expect(screen.getByText('原告')).toBeTruthy()
    expect(screen.getByText('被告')).toBeTruthy()
  })

  it('案由不在词库里时显示「未识别」，不硬切', async () => {
    renderInput('甲公司诉乙公司某奇怪纠纷', { focus: false })
    await waitFor(() => expect(screen.getByText('未识别')).toBeTruthy())
  })

  it('什么都没写时不渲染标签区', () => {
    renderInput('')
    expect(screen.queryByText('原告')).toBeNull()
    expect(screen.queryByText('案由')).toBeNull()
  })
})
