// @vitest-environment jsdom
/**
 * OA 扫码窗单测：二维码必须真的出现在界面上。
 *
 * 为什么值得单测：后端已经改成**无头浏览器 + 截帧**，如果前端不把 `qr_png` 渲染出来，
 * 律师就彻底没有扫码入口了（桌面窗口已经不存在）。这里把「截帧 → data URL → img」
 * 这一段钉死，避免以后有人顺手把 img 删掉。
 */
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const status = vi.hoisted(() => ({
  state: 'running' as const,
  message: '请用企业微信扫码登录',
  updated_at: 1,
  qr_png: 'iVBORw0KGgoAAAANSUhEUg==',
}))

vi.mock('@/lib/oa-login', () => ({
  startOaLogin: vi.fn(async (): Promise<OaLoginStatus> => status),
  getOaLoginStatus: vi.fn(async () => status),
  qrDataUrl: (s: { qr_png?: string | null } | null) =>
    s?.qr_png ? `data:image/png;base64,${s.qr_png}` : null,
}))

import { startOaLogin, type OaLoginStatus } from '@/lib/oa-login'
import { OaLoginDialog } from './OaLoginDialog'

// 每个用例都从「running + 已出码」起步：上一个用例改过的 mock 不能漏下来
beforeEach(() => {
  vi.mocked(startOaLogin).mockResolvedValue(status)
})

describe('OaLoginDialog', () => {
  it('running 且带 qr_png 时渲染二维码图片（而不是让律师去桌面找窗口）', async () => {
    render(<OaLoginDialog open onClose={() => {}} onSuccess={() => {}} />)
    const img = await screen.findByAltText('律所 OA 登录二维码')
    expect(img.getAttribute('src')).toBe(`data:image/png;base64,${status.qr_png}`)
  })

  it('等待扫码时不再复述「请用企业微信扫码登录」，也没有「先不管」按钮', async () => {
    render(<OaLoginDialog open onClose={() => {}} onSuccess={() => {}} />)
    await screen.findByAltText('律所 OA 登录二维码')

    expect(screen.queryByText('请用企业微信扫码登录')).toBeNull()
    expect(screen.queryByRole('button', { name: '先不管' })).toBeNull()
  })

  // 扫码的三次跃迁（正在打开 → 码已就绪 → 成功）此前只靠颜色 + 图标表达，读屏全程静默
  it('码已就绪时挂出 role="status" 播报区（读屏听得到，不只看得见）', async () => {
    render(<OaLoginDialog open onClose={() => {}} onSuccess={() => {}} />)
    await screen.findByAltText('律所 OA 登录二维码')

    const live = screen.getByRole('status')
    expect(live.getAttribute('aria-live')).toBe('polite')
    expect(live.textContent).toContain('二维码已就绪')
  })

  it('还没截到二维码时播报「正在打开」，不是一片静默', async () => {
    vi.mocked(startOaLogin).mockResolvedValue({ ...status, qr_png: null })
    render(<OaLoginDialog open onClose={() => {}} onSuccess={() => {}} />)

    const live = await screen.findByRole('status')
    expect(live.textContent).toContain('正在打开 OA 登录窗口')
  })

  it('登录成功后结果条自己是播报区（成功文案进无障碍树并被播报）', async () => {
    vi.mocked(startOaLogin).mockResolvedValue({
      state: 'success',
      message: '已完成扫码登录',
      updated_at: 2,
      qr_png: null,
    })
    render(<OaLoginDialog open onClose={() => {}} onSuccess={() => {}} />)
    // 等成功文案上屏：此刻 running 态的播报区已卸，只剩结果条自己
    await screen.findByText('已完成扫码登录')

    const live = screen.getByRole('status')
    expect(live.getAttribute('aria-live')).toBe('polite')
    expect(live.textContent).toContain('已完成扫码登录')
  })
})
