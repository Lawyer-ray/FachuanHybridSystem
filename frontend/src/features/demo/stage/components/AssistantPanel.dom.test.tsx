// @vitest-environment jsdom
/**
 * 助手面板输入框的可访问名称。
 *
 * placeholder 只是文本类 input 的末位命名来源，一输入内容就消失；输入框必须自带
 * 持久可访问名，与同组发送按钮的 aria-label="发送"、ClientPortal 的 aria-label 同一约定。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { AssistantPanel } from './AssistantPanel'

const noop = () => {}

describe('AssistantPanel', () => {
  it('受控输入框带 aria-label 作为可访问名称，不只靠 placeholder', () => {
    render(<AssistantPanel messages={[]} value="" onChange={noop} onSend={noop} streaming={false} />)

    const input = screen.getByLabelText('给助手下指令')
    expect(input.getAttribute('aria-label')).toBe('给助手下指令')
    expect(input.getAttribute('aria-labelledby')).toBeNull()
  })

  it('输入内容后仍可按可访问名称定位并回传 onChange（placeholder 已不显示）', () => {
    const onChange = vi.fn()
    const { rerender } = render(
      <AssistantPanel messages={[]} value="" onChange={onChange} onSend={noop} streaming={false} />,
    )

    rerender(
      <AssistantPanel
        messages={[]}
        value="按第 8 条改第 4 条"
        onChange={onChange}
        onSend={noop}
        streaming={false}
      />,
    )
    fireEvent.change(screen.getByLabelText('给助手下指令'), { target: { value: '新指令' } })

    expect(onChange).toHaveBeenCalledWith('新指令')
  })
})
