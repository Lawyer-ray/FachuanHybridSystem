// @vitest-environment jsdom
/**
 * `/login` 闸门（jsdom）。
 *
 * 这是「已经登录过的人进 /login 不该被要求重输密码」的唯一入口，钉四条事实：
 * 1. 没有可用凭证 → 直接渲染登录表单（**不**为一次必然失败的请求闪一下恢复态）；
 * 2. 有可用凭证且恢复成功 → 跳进系统，登录表单一次都不渲染；
 * 3. 有可用凭证但恢复失败（凭证失效）→ 回登录表单；
 * 4. 恢复中的中间态要有一个可见且可播报的提示，不能白屏；
 * 5. 恢复链路抛错（rejected Promise）→ 同样回登录表单，不能把人钉在恢复态上。
 *
 * 「登录后回原页」的 `state.from` 由 `app/router.dom.test.tsx` 的拒绝分支用例钉住。
 *
 *
 * mock 边界：@/lib/token（凭证存在性）、./session-restore（恢复动作）、
 * ./LoginPage（表单换成桩，避免拉进整片登录页依赖）。
 */
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { flags, restoreMock, discardMock } = vi.hoisted(() => ({
  flags: { hasUsableSession: true },
  restoreMock: vi.fn(),
  discardMock: vi.fn(),
}))

vi.mock('@/lib/token', () => ({ hasUsableSession: () => flags.hasUsableSession }))
vi.mock('./session-restore', () => ({
  restoreSessionOnce: () => restoreMock(),
  discardUnusableSession: () => discardMock(),
}))
vi.mock('./LoginPage', () => ({ LoginPage: () => <div data-testid="login-form">登录表单</div> }))
vi.mock('./login.css', () => ({}))

import { LoginRoute } from './LoginRoute'

/** 带原地址 state（或换人登录的 query）的 /login */
function renderLogin(state?: { from: string }, search = '') {
  return render(
    <MemoryRouter initialEntries={[{ pathname: '/login', search, state }]}>
      <Routes>
        <Route path="/login" element={<LoginRoute />} />
        <Route path="/" element={<div data-testid="home">首页</div>} />
        <Route path="/projects/:id" element={<div data-testid="project">项目详情</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  flags.hasUsableSession = true
})

describe('LoginRoute：没有可用凭证', () => {
  it('直接出登录表单，且不发恢复请求', () => {
    flags.hasUsableSession = false
    renderLogin()
    expect(screen.getByTestId('login-form')).toBeTruthy()
    expect(restoreMock).not.toHaveBeenCalled()
  })

  it('落到匿名态时清掉「已经进不去系统」的残留凭证', async () => {
    flags.hasUsableSession = false
    renderLogin()
    await waitFor(() => expect(discardMock).toHaveBeenCalledTimes(1))
  })

  it('?switch=1（同一台电脑换人登录）：有凭证也直接出表单，且不自动恢复', () => {
    flags.hasUsableSession = true
    renderLogin(undefined, '?switch=1')
    expect(screen.getByTestId('login-form')).toBeTruthy()
    expect(restoreMock).not.toHaveBeenCalled()
  })
})

describe('LoginRoute：有可用凭证', () => {
  it('恢复成功 → 直接进系统，表单不渲染', async () => {
    restoreMock.mockResolvedValue('restored')
    renderLogin()

    await waitFor(() => expect(screen.getByTestId('home')).toBeTruthy())
    expect(screen.queryByTestId('login-form')).toBeNull()
  })

  it('恢复成功 → 回到被守卫拦下的原地址（而不是一律首页）', async () => {
    restoreMock.mockResolvedValue('restored')
    renderLogin({ from: '/projects/42' })

    await waitFor(() => expect(screen.getByTestId('project')).toBeTruthy())
    expect(screen.queryByTestId('home')).toBeNull()
  })

  it('恢复失败（凭证已被服务端拒绝）→ 原地退回登录表单', async () => {
    restoreMock.mockResolvedValue('anonymous')
    renderLogin()

    await waitFor(() => expect(screen.getByTestId('login-form')).toBeTruthy())
    expect(screen.queryByTestId('home')).toBeNull()
  })

  it('恢复链路抛错 → 回登录表单（不把人钉在「正在恢复登录态…」上）', async () => {
    restoreMock.mockRejectedValue(new Error('boom'))
    renderLogin()

    await waitFor(() => expect(screen.getByTestId('login-form')).toBeTruthy())
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('恢复中：给出可播报的状态提示（不白屏、不先闪一遍表单）', async () => {
    let settle!: (v: 'restored') => void
    restoreMock.mockReturnValue(
      new Promise<'restored'>((resolve) => {
        settle = resolve
      }),
    )
    renderLogin()

    expect(screen.getByRole('status').textContent).toContain('正在恢复登录态')
    expect(screen.queryByTestId('login-form')).toBeNull()

    settle('restored')
    await waitFor(() => expect(screen.getByTestId('home')).toBeTruthy())
  })
})
