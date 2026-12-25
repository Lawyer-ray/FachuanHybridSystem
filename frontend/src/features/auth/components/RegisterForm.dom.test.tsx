// @vitest-environment jsdom
/**
 * RegisterForm 测试（jsdom）。
 *
 * 覆盖：字段渲染与自动填充属性、必填校验、提交中禁用、业务失败展示后端文案、
 * 成功回调拿到响应与凭据、用户名/手机号 trim 后传递、显示/隐藏密码切换。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const registerMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({ authApi: { register: registerMock } }))

import { RegisterForm } from './RegisterForm'

/** 测试用注册口令（仅单测，非真实凭据） */
const TEST_PASSWORD = 'testpass123' // pragma: allowlist secret

function fill(fields: { username?: string; password?: string; realName?: string; phone?: string }) {
  if (fields.username !== undefined) {
    fireEvent.change(screen.getByLabelText(/用户名/), { target: { value: fields.username } })
  }
  if (fields.password !== undefined) {
    fireEvent.change(screen.getByLabelText(/^密码/), { target: { value: fields.password } })
  }
  if (fields.realName !== undefined) {
    fireEvent.change(screen.getByLabelText(/真实姓名/), { target: { value: fields.realName } })
  }
  if (fields.phone !== undefined) {
    fireEvent.change(screen.getByLabelText(/手机号/), { target: { value: fields.phone } })
  }
}

function submit() {
  fireEvent.click(screen.getByRole('button', { name: /注册/ }))
}

const OK_RESPONSE = {
  success: true,
  user: { id: 1, username: 'newlawyer', real_name: '', phone: null, license_no: '', is_admin: true, is_active: true },
  requires_approval: false,
  setup_in_progress: true,
  message: '注册成功，系统正在初始化...',
}

beforeEach(() => {
  vi.clearAllMocks()
  registerMock.mockResolvedValue(OK_RESPONSE)
})

describe('RegisterForm：字段与自动填充属性', () => {
  it('渲染四个输入框，密码默认隐藏、用户名关闭拼写纠正', () => {
    const { container } = render(<RegisterForm onRegistered={vi.fn()} />)
    expect(screen.getByLabelText(/用户名/)).toBeTruthy()
    expect(screen.getByLabelText(/^密码/)).toBeTruthy()
    expect(screen.getByLabelText(/真实姓名/)).toBeTruthy()
    expect(screen.getByLabelText(/手机号/)).toBeTruthy()
    expect((screen.getByLabelText(/^密码/) as HTMLInputElement).type).toBe('password')
    expect((screen.getByLabelText(/用户名/) as HTMLInputElement).autocomplete).toBe('username')
    expect((screen.getByLabelText(/^密码/) as HTMLInputElement).autocomplete).toBe('new-password')
    expect(screen.getByLabelText(/用户名/).getAttribute('spellcheck')).toBe('false')
    container.remove()
  })

  it('密码可见性切换：点「显示」改 text，再点回 password', () => {
    const { container } = render(<RegisterForm onRegistered={vi.fn()} />)
    const pwd = screen.getByLabelText(/^密码/) as HTMLInputElement
    fireEvent.click(screen.getByRole('button', { name: '显示' }))
    expect(pwd.type).toBe('text')
    expect(screen.getByRole('button', { name: '隐藏' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '隐藏' }))
    expect(pwd.type).toBe('password')
    container.remove()
  })
})

describe('RegisterForm：校验', () => {
  it('用户名不足 3 个字符时提示且不调接口', async () => {
    const { container } = render(<RegisterForm onRegistered={vi.fn()} />)
    fill({ username: 'ab', password: TEST_PASSWORD })
    submit()
    await waitFor(() => expect(screen.getByText('用户名至少 3 个字符')).toBeTruthy())
    expect(registerMock).not.toHaveBeenCalled()
    container.remove()
  })

  it('密码不足 8 位时提示且不调接口', async () => {
    const { container } = render(<RegisterForm onRegistered={vi.fn()} />)
    fill({ username: 'lawyer', password: 'short' }) // pragma: allowlist secret
    submit()
    await waitFor(() => expect(screen.getByText('密码至少 8 位')).toBeTruthy())
    expect(registerMock).not.toHaveBeenCalled()
    container.remove()
  })
})

describe('RegisterForm：提交', () => {
  it('成功：trim 字符串并传 null 给空姓名/手机号，回调收到响应与凭据', async () => {
    const onRegistered = vi.fn()
    const { container } = render(<RegisterForm onRegistered={onRegistered} />)
    fill({ username: '  newlawyer ', password: TEST_PASSWORD })
    submit()

    await waitFor(() =>
      expect(registerMock).toHaveBeenCalledWith({
        username: 'newlawyer',
        password: TEST_PASSWORD,
        real_name: null,
        phone: null,
      }),
    )
    await waitFor(() => expect(onRegistered).toHaveBeenCalledWith(OK_RESPONSE, { username: 'newlawyer', password: TEST_PASSWORD }))
    container.remove()
  })

  it('业务失败（200 + success:false）：展示后端文案且不回调', async () => {
    registerMock.mockResolvedValue({
      success: false,
      user: null,
      requires_approval: true,
      setup_in_progress: false,
      message: '用户名至少3个字符',
    })
    const onRegistered = vi.fn()
    const { container } = render(<RegisterForm onRegistered={onRegistered} />)
    fill({ username: 'lawyer', password: TEST_PASSWORD })
    submit()

    await waitFor(() => expect(screen.getByText('用户名至少3个字符')).toBeTruthy())
    expect(onRegistered).not.toHaveBeenCalled()
    container.remove()
  })

  it('请求抛错：走 errMessage 兜底文案（不让 loading 卡死）', async () => {
    registerMock.mockRejectedValue(new Error('网络断开了'))
    const { container } = render(<RegisterForm onRegistered={vi.fn()} />)
    fill({ username: 'lawyer', password: TEST_PASSWORD })
    submit()

    await waitFor(() => expect(screen.getByText('网络断开了')).toBeTruthy())
    expect((screen.getByRole('button', { name: '注册' }) as HTMLButtonElement).disabled).toBe(false)
    container.remove()
  })

  it('提交中按钮禁用并显示「注册中…」', async () => {
    let resolveRegister: (v: typeof OK_RESPONSE) => void = () => {}
    registerMock.mockReturnValue(
      new Promise<typeof OK_RESPONSE>((r) => {
        resolveRegister = r
      }),
    )
    const { container } = render(<RegisterForm onRegistered={vi.fn()} />)
    fill({ username: 'lawyer', password: TEST_PASSWORD })
    submit()

    const btn = await waitFor(() => screen.getByRole('button', { name: /注册中/ }) as HTMLButtonElement)
    expect(btn.disabled).toBe(true)
    resolveRegister(OK_RESPONSE)
    await waitFor(() => expect(screen.getByRole('button', { name: '注册' })).toBeTruthy())
    container.remove()
  })

  it('onRegistered 抛错也要复位提交态并展示错误', async () => {
    const onRegistered = vi.fn().mockRejectedValue(new Error('后续登录炸了'))
    const { container } = render(<RegisterForm onRegistered={onRegistered} />)
    fill({ username: 'lawyer', password: TEST_PASSWORD })
    submit()

    await waitFor(() => expect(screen.getByText('后续登录炸了')).toBeTruthy())
    expect((screen.getByRole('button', { name: '注册' }) as HTMLButtonElement).disabled).toBe(false)
    container.remove()
  })
})
