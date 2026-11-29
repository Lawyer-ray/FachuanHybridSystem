// @vitest-environment jsdom
/**
 * 演示页冒烟：断言「点开始 → 真实 DOM 被驱动」这条链路本身没断。
 *
 * 这里不验 DS（那是真机 harness 的事），只验：
 *   · 开始按钮能启动播放器；
 *   · 引擎能按 data-demo 找到目标并推进到「打开合同」；
 *   · 演示数据里的项目名真的渲染出来了。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  createDemoSession: vi.fn(async () => ({
    sid: 'a'.repeat(32),
    file_url: `/api/v1/onlyoffice/demo/${'a'.repeat(32)}/file`,
    file_name: '中泰跨境顾问合同（演示）.docx',
    expires_at: '',
  })),
  fetchDemoEvidence: vi.fn(async () => []),
  verifyForeignLaw: vi.fn(async () => null),
}))

vi.mock('@/components/shared/onlyoffice/OfficeView', () => ({
  OfficeView: ({ onEditorReady }: { onEditorReady?: (h: unknown) => void }) => {
    setTimeout(() => onEditorReady?.({ requestSave: () => true, sendToPlugin: () => undefined }), 0)
    return <div data-testid="oo-mock" />
  },
}))

import { DemoCollabPage } from './DemoCollabPage'

describe('中泰演示页', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('点开始后能推进到打开合同', async () => {
    render(
      <MemoryRouter>
        <DemoCollabPage />
      </MemoryRouter>,
    )
    expect(screen.getAllByText('中泰跨境顾问 · 全流程').length).toBeGreaterThan(0)
    expect(screen.getByText('某精密制造（苏州）有限公司')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '开始演示' }))
    await waitFor(() => expect(screen.getByText(/第 1\/10 幕/)).toBeTruthy(), { timeout: 8000 })
    await waitFor(() => expect(document.querySelector('[data-demo="contract-card"]')).toBeTruthy(), { timeout: 20000 })
  }, 40000)
})
