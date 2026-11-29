// @vitest-environment jsdom
/**
 * 演示页冒烟：断言「点开始 → 真实 DOM 被驱动」这条链路本身没断。
 *
 * 不验 DS（真机 harness 的事），只验：
 *   · 开始按钮能启动播放器；
 *   · 引擎能按 data-demo 找到客户上传区并推进；
 *   · 引导模式不替用户点击，用户点了才继续。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  createDemoSession: vi.fn(async () => ({
    sid: 'a'.repeat(32),
    file_url: `/api/v1/onlyoffice/demo/${'a'.repeat(32)}/file`,
    file_name: '泰国工厂保安服务合同（中英双语）.docx',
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

import { createDemoSession } from '../api'
import { DemoCollabPage } from './DemoCollabPage'

describe('客户来稿演示页', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('点播放后能推进到客户上传区', async () => {
    render(
      <MemoryRouter>
        <DemoCollabPage />
      </MemoryRouter>,
    )
    expect(screen.getAllByText('客户来稿 · AI 初审 · 律师复审').length).toBeGreaterThan(0)
    expect(screen.getAllByText(/常年法律顾问/).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: '播放演示' }))
    fireEvent.click(screen.getByText('2x'))
    await waitFor(() => expect(screen.getByText(/第 1\/10 幕/)).toBeTruthy(), { timeout: 8000 })
    await waitFor(() => expect(document.querySelector('[data-demo="client-upload-area"]')).toBeTruthy(), { timeout: 8000 })
    await waitFor(() => expect(document.querySelector('[data-demo="client-file"]')).toBeTruthy(), { timeout: 12000 })
    // 第 3 幕切律师视角：材料卡必须立刻挂上（懒加载组件不能把它一起 Suspense 掉）
    await waitFor(() => expect(document.querySelector('[data-demo="material-card"]')).toBeTruthy(), { timeout: 30000 })
  }, 60000)

  it('引导模式：不替用户点，用户点了上传区才进入下一步', async () => {
    render(
      <MemoryRouter>
        <DemoCollabPage />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('button', { name: '引导我操作' }))
    await waitFor(() => expect(screen.getByText(/请点击/)).toBeTruthy(), { timeout: 15000 })
    expect(vi.mocked(createDemoSession)).not.toHaveBeenCalled()
    const upload = document.querySelector('[data-demo="client-upload-area"]')
    expect(upload).toBeTruthy()
    fireEvent.click(upload as Element)
    // 下一步是「点击备注框」（引导仍等用户点），点完才进入「请在这里输入」
    await waitFor(
      () => expect(document.querySelector('[data-guide-target="client-remark"][data-guide-kind="click"]')).toBeTruthy(),
      { timeout: 20000 },
    )
    fireEvent.click(document.querySelector('[data-demo="client-remark"]') as Element)
    await waitFor(
      () => expect(document.querySelector('[data-guide-target="client-remark"][data-guide-kind="type"]')).toBeTruthy(),
      { timeout: 15000 },
    )
  }, 40000)
})
