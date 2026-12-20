// @vitest-environment jsdom
/**
 * 复审台页头「版本链」按钮的交互测试（jsdom）。
 *
 * 页头四颗按钮里，返回项目 / 模式切换 / 保存定稿都有动作，版本链曾是一颗只摆
 * 样式、点了零反馈的装饰按钮；这里钉住它真能开合版本链面板，且面板内容跟着
 * 演示的 `version` / `docClosed` 走。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

// 编辑器画布在 jsdom 下无意义：占据中栏位置即可，本测试只看页头按钮与右栏面板
vi.mock('@/components/shared/onlyoffice/OfficeView', () => ({
  OfficeView: () => <div data-testid="office-view" />,
}))

import { ReviewView } from './ReviewView'

function renderView(over: { version?: number; docClosed?: boolean } = {}) {
  return render(
    <ReviewView
      aiState="done"
      revisions={[]}
      busyId={null}
      onDecide={vi.fn()}
      onLocate={vi.fn()}
      fileUrl="/demo.docx"
      fileName="合同（演示样例）.docx"
      fallback={false}
      docClosed={over.docClosed ?? false}
      onEditorReady={vi.fn()}
      onPluginMessage={vi.fn()}
      verify={{ status: 'idle' }}
      onVerify={vi.fn()}
      onLawyerEdit={vi.fn()}
      lawyerEdited={false}
      onFinalize={vi.fn()}
      onBack={vi.fn()}
      messages={[]}
      input=""
      onInput={vi.fn()}
      onSend={vi.fn()}
      streaming={false}
      version={over.version ?? 1}
      evidence={null}
    />,
  )
}

describe('ReviewView 版本链面板', () => {
  it('点「版本链」展开面板，点「收起」收起，aria-expanded 同步', () => {
    renderView()
    const toggle = screen.getByRole('button', { name: /版本链/ })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('button', { name: '收起' })).toBeNull()

    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: '收起' })).toBeTruthy()
    expect(screen.getByText('V1 客户来稿')).toBeTruthy()
    expect(toggle.getAttribute('aria-expanded')).toBe('true')

    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    expect(screen.queryByRole('button', { name: '收起' })).toBeNull()
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
  })

  it('定稿后（version=2）面板列出 V2 律师修订版，未定稿时只列 V1', () => {
    renderView({ version: 2, docClosed: true })
    fireEvent.click(screen.getByRole('button', { name: /版本链/ }))
    expect(screen.getByText(/V2 律师修订版（已定稿）/)).toBeTruthy()
  })

  it('未定稿时面板不假装有 V2', () => {
    renderView()
    fireEvent.click(screen.getByRole('button', { name: /版本链/ }))
    expect(screen.getByRole('button', { name: '收起' })).toBeTruthy()
    expect(screen.queryByText(/V2 律师修订版/)).toBeNull()
  })
})
