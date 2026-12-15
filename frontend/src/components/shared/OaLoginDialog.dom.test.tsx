// @vitest-environment jsdom
/**
 * OA 扫码窗单测：二维码必须真的出现在界面上。
 *
 * 为什么值得单测：后端已经改成**无头浏览器 + 截帧**，如果前端不把 `qr_png` 渲染出来，
 * 律师就彻底没有扫码入口了（桌面窗口已经不存在）。这里把「截帧 → data URL → img」
 * 这一段钉死，避免以后有人顺手把 img 删掉。
 */
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const status = vi.hoisted(() => ({
  state: 'running' as const,
  message: '请用企业微信扫码登录',
  updated_at: 1,
  qr_png: 'iVBORw0KGgoAAAANSUhEUg==',
}))

vi.mock('@/lib/oa-login', () => ({
  startOaLogin: vi.fn(async () => status),
  getOaLoginStatus: vi.fn(async () => status),
  qrDataUrl: (s: { qr_png?: string | null } | null) =>
    s?.qr_png ? `data:image/png;base64,${s.qr_png}` : null,
}))

import { OaLoginDialog } from './OaLoginDialog'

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
})
