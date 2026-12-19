// @vitest-environment jsdom
/**
 * OA 扫码面板的 `idle` 分支：后端 GET 落到一个「根本没有登录会话」的进程时
 * 回的是 `state: 'idle'`（`OaLoginManager` 单例初值），它不等于「正在加载」。
 *
 * 为什么值得单测：面板只区分 running / success / failed，idle 会掉进占位区的
 * 兜底分支 → 永久转圈且没有任何出口，律师只能刷新整页。这里把「idle 也必须给
 * 『重新打开登录窗口』」钉死。
 */
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const idleStatus = vi.hoisted(() => ({
  state: 'idle' as const,
  message: '',
  updated_at: 0,
  qr_png: null as string | null,
}))

vi.mock('@/lib/oa-login', () => ({
  startOaLogin: vi.fn(async () => idleStatus),
  getOaLoginStatus: vi.fn(async () => idleStatus),
  qrDataUrl: (s: { qr_png?: string | null } | null) =>
    s?.qr_png ? `data:image/png;base64,${s.qr_png}` : null,
}))

import { OaLoginPanel } from './OaLoginPanel'

describe('OaLoginPanel', () => {
  it('state=idle（该进程没有登录会话）时给「重新打开登录窗口」，不能永久转圈', async () => {
    const { container } = render(<OaLoginPanel open onSuccess={() => {}} />)

    // 出口必须在场：这是面板内唯一的「重来」入口
    await screen.findByRole('button', { name: '重新打开登录窗口' })
    // 不再假装「正在识别」：占位区不能是转圈的 Loader2
    expect(container.querySelector('.animate-spin')).toBeNull()
    expect(screen.getByText(/没拿到 OA 登录会话/)).toBeTruthy()
  })
})
