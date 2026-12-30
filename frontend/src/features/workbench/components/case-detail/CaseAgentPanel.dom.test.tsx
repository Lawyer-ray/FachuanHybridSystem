// @vitest-environment jsdom
/**
 * CaseAgentPanel（案件详情页右侧「案件 Agent」面板）渲染单测（jsdom）。
 *
 * 纯前端本地状态：空态引导与 4 个示例 chip、点 chip 只填输入框不发消息、
 * 发送后消息入列且输入框清空、Enter 发送 / Shift+Enter 换行、空白不发送、
 * 有消息后不再显示空态引导、Esc 触发宿主收起。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { CaseAgentPanel } from './CaseAgentPanel'

function textarea() {
  return screen.getByRole('textbox', { name: '向案件 Agent 提问' }) as HTMLTextAreaElement
}

describe('CaseAgentPanel · 空态', () => {
  it('无消息时显示引导「向案件 Agent 提问」与 4 个示例 chip', () => {
    render(<CaseAgentPanel />)
    expect(screen.getByText('向案件 Agent 提问')).toBeTruthy()
    const group = screen.getByRole('group', { name: '示例问题' })
    const labels = Array.from(group.querySelectorAll('button')).map((b) => b.textContent)
    expect(labels).toEqual(['本案争议焦点', '举证清单', '时限提醒', '下一步建议'])
    expect(screen.getByPlaceholderText('在当前会话里继续提问…')).toBeTruthy()
  })

  it('点 chip 只把文字填进输入框，不自动发送（空态引导仍在、消息列表未出现）', () => {
    render(<CaseAgentPanel />)
    fireEvent.click(screen.getByRole('button', { name: '举证清单' }))
    expect(textarea().value).toBe('举证清单')
    expect(screen.queryByRole('log')).toBeNull()
    expect(screen.getByText('向案件 Agent 提问')).toBeTruthy()
  })
})

describe('CaseAgentPanel · 发送', () => {
  it('点发送按钮：消息进列表、输入框清空、空态引导消失、消息带 role=user 气泡', () => {
    render(<CaseAgentPanel />)
    const input = textarea()
    fireEvent.change(input, { target: { value: '下一步该怎么推进？' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    const log = screen.getByRole('log', { name: '案件 Agent 对话' })
    expect(log.textContent).toContain('下一步该怎么推进？')
    expect(log.querySelector('[data-role="user"]')?.textContent).toContain('下一步该怎么推进？')
    expect(input.value).toBe('')
    expect(screen.queryByText('向案件 Agent 提问')).toBeNull()
  })

  it('Enter 发送；Shift+Enter 不发送（保留输入内容）', () => {
    render(<CaseAgentPanel />)
    const input = textarea()
    fireEvent.change(input, { target: { value: '先列举证清单' } })
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
    expect(screen.queryByRole('log')).toBeNull()
    expect(input.value).toBe('先列举证清单')

    fireEvent.keyDown(input, { key: 'Enter' })
    const log = screen.getByRole('log')
    expect(log.textContent).toContain('先列举证清单')
    expect(input.value).toBe('')
  })

  it('纯空白 / 只有换行不发送，发送按钮保持 disabled', () => {
    render(<CaseAgentPanel />)
    const input = textarea()
    const send = screen.getByRole('button', { name: '发送' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    fireEvent.change(input, { target: { value: '   ' } })
    expect(send.disabled).toBe(true)
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(screen.queryByRole('log')).toBeNull()
    expect(input.value).toBe('   ')
  })

  it('输入法选词中的 Enter（isComposing / keyCode 229）不发送', () => {
    render(<CaseAgentPanel />)
    const input = textarea()
    fireEvent.change(input, { target: { value: 'zhengju' } })
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
    expect(screen.queryByRole('log')).toBeNull()
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 })
    expect(screen.queryByRole('log')).toBeNull()
  })

  it('多条消息按顺序累积显示', () => {
    render(<CaseAgentPanel />)
    const input = textarea()
    fireEvent.change(input, { target: { value: '第一条' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    fireEvent.change(input, { target: { value: '第二条' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    const items = screen.getByRole('log').querySelectorAll('[data-role="user"]')
    expect(items).toHaveLength(2)
    expect(items[0]!.textContent).toBe('第一条')
    expect(items[1]!.textContent).toBe('第二条')
    expect(input.value).toBe('')
  })

  it('面板内按 Escape 调 onCollapse 收起；输入法组合中的 Escape 不触发', () => {
    const onCollapse = vi.fn()
    render(<CaseAgentPanel onCollapse={onCollapse} />)
    const input = textarea()
    fireEvent.keyDown(input, { key: 'Escape', isComposing: true })
    expect(onCollapse).not.toHaveBeenCalled()
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(onCollapse).toHaveBeenCalledTimes(1)
  })
})
