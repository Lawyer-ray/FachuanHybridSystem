// @vitest-environment jsdom
/**
 * RegisterPage 测试（jsdom）。
 *
 * 覆盖三条分支：首位用户（requires_approval=false）→ 自动登录后跳原页；
 * 自动登录失败 → 停在「注册成功」说明；后续用户 → 停在「等待管理员审批」。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { registerMock, loginMock } = vi.hoisted(() => ({
  registerMock: vi.fn(),
  loginMock: vi.fn(),
}))

vi.mock('./api', () => ({ authApi: { register: registerMock, login: vi.fn() } }))
vi.mock('./store', () => ({
  useAuth: (sel: (s: { login: typeof loginMock }) => unknown) => sel({ login: loginMock }),
}))
vi.mock('./login.css', () => ({}))

import { RegisterPage } from './RegisterPage'

/** 测试用注册口令（仅单测，非真实凭据） */
const TEST_PASSWORD = 'testpass123' // pragma: allowlist secret

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/register']}>
      <Routes>
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/" element={<div data-testid="home">首页</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

function fillAndSubmit() {
  fireEvent.change(screen.getByLabelText(/用户名/), { target: { value: 'firstuser' } })
  fireEvent.change(screen.getByLabelText(/^密码/), { target: { value: TEST_PASSWORD } })
  fireEvent.click(screen.getByRole('button', { name: /注册/ }))
}

const BASE_USER = {
  id: 1,
  username: 'firstuser',
  real_name: '',
  phone: null,
  license_no: '',
  is_admin: true,
  is_active: true,
}

beforeEach(() => {
  vi.clearAllMocks()
  loginMock.mockResolvedValue({ ok: true })
})

describe('RegisterPage：渲染', () => {
  it('标题、注册表单与返回登录链接都在', () => {
    const { container } = renderPage()
    expect(screen.getByRole('heading', { level: 1, name: '创建账号' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '注册' })).toBeTruthy()
    const back = screen.getByRole('link', { name: '返回登录' })
    expect(back.getAttribute('href')).toBe('/login')
    container.remove()
  })
})

describe('RegisterPage：首位用户', () => {
  it('requires_approval=false → 自动登录成功后跳首页', async () => {
    registerMock.mockResolvedValue({
      success: true,
      user: BASE_USER,
      requires_approval: false,
      setup_in_progress: true,
      message: '注册成功，系统正在初始化...',
    })
    const { container } = renderPage()
    fillAndSubmit()

    await waitFor(() => expect(loginMock).toHaveBeenCalledWith('firstuser', TEST_PASSWORD))
    await waitFor(() => expect(screen.getByTestId('home')).toBeTruthy())
    container.remove()
  })

  it('自动登录失败 → 停在「注册成功」并提示返回登录，不跳转', async () => {
    registerMock.mockResolvedValue({
      success: true,
      user: BASE_USER,
      requires_approval: false,
      setup_in_progress: true,
      message: '注册成功，系统正在初始化...',
    })
    loginMock.mockResolvedValue({ ok: false, message: '登录失败' })
    const { container } = renderPage()
    fillAndSubmit()

    await waitFor(() => expect(screen.getByText('注册成功')).toBeTruthy())
    expect(screen.getByText('注册成功，系统正在初始化...')).toBeTruthy()
    expect(screen.getByRole('link', { name: '返回登录' })).toBeTruthy()
    expect(screen.queryByTestId('home')).toBeNull()
    container.remove()
  })
})

describe('RegisterPage：后续用户', () => {
  it('requires_approval=true → 停在「等待管理员审批」，不调登录', async () => {
    registerMock.mockResolvedValue({
      success: true,
      user: { ...BASE_USER, is_admin: false, is_active: false },
      requires_approval: true,
      setup_in_progress: false,
      message: '注册成功，请等待管理员审批后登录',
    })
    const { container } = renderPage()
    fillAndSubmit()

    await waitFor(() => expect(screen.getByText('等待管理员审批')).toBeTruthy())
    expect(screen.getByText('注册成功，请等待管理员审批后登录')).toBeTruthy()
    expect(loginMock).not.toHaveBeenCalled()
    expect(screen.queryByTestId('home')).toBeNull()
    container.remove()
  })
})
