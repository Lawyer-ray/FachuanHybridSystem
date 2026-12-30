// @vitest-environment jsdom
/**
 * NavbarToolsDialog 单测（jsdom）：未选工具不渲染；选中后在 Dialog 里按需加载对应工具卡，
 * 并用读屏标题（sr-only DialogTitle）给弹窗命名。
 */
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/features/tools', () => ({
  CourtSmsCard: () => <div>court-sms-card</div>,
  DocToolCard: () => <div>doc-tool-card</div>,
  DocParseCard: () => <div>doc-parse-card</div>,
  RenewalCard: () => <div>renewal-card</div>,
}))

import { NavbarToolsDialog } from './navbar-tools-dialog'

afterEach(() => {
  vi.clearAllMocks()
})

describe('NavbarToolsDialog', () => {
  it('tool 为 null 时不渲染任何内容', () => {
    const { container } = render(<NavbarToolsDialog tool={null} onClose={vi.fn()} />)
    expect(container.innerHTML).toBe('')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each([
    ['courtSms', '收法院短信', 'court-sms-card'],
    ['docTool', '文书转换', 'doc-tool-card'],
    ['docParse', '文档解析', 'doc-parse-card'],
    ['renewal', '续封申请书', 'renewal-card'],
  ] as const)('打开 %s：弹窗内渲染对应工具卡，可访问名为「%s」', async (tool, title, cardText) => {
    render(<NavbarToolsDialog tool={tool} onClose={vi.fn()} />)
    // lazy 工具卡挂载后，弹窗才以工具名出现
    expect(await screen.findByRole('dialog', { name: title })).toBeTruthy()
    await waitFor(() => expect(screen.getByText(cardText)).toBeTruthy())
  })
})
