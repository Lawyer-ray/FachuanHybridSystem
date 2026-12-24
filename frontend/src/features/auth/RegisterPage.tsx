/**
 * 注册页（/register）。
 *
 * 与登录页同属未登录态页：白底卡片、同一块品牌铭牌、同一套字段样式，
 * **不播开场动画**（开场只给 /login 的首屏叙事用）。
 *
 * 流程（对齐后端 POST /organization/register 的语义）：
 * - 首位用户（系统尚无已激活账号）→ 后端直接激活并初始化系统；
 *   这里接着用刚注册的账密自动登录并进入系统；自动登录失败则提示返回登录。
 * - 后续用户 → `requires_approval=true`：账号已创建但未激活，页面停在「等待审批」
 *   说明，不跳转（审批由管理员在后台完成，见 docs/analysis/registration-blocked-2026-11-25）。
 */
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { loginPath } from '@/app/paths'

import './login.css'
import { LoginMark } from './components/LoginMark'
import { RegisterForm } from './components/RegisterForm'
import { usePostLoginPath } from './post-login-path'
import { useAuth } from './store'
import type { RegisterResponse } from './types'

type DoneState = { kind: 'pending' | 'activated'; message: string }

export function RegisterPage() {
  const navigate = useNavigate()
  const login = useAuth((s) => s.login)
  const postLoginPath = usePostLoginPath()
  const [done, setDone] = useState<DoneState | null>(null)

  const handleRegistered = async (
    res: RegisterResponse,
    credentials: { username: string; password: string },
  ) => {
    if (res.requires_approval) {
      setDone({ kind: 'pending', message: res.message || '注册成功，请等待管理员审批后登录' })
      return
    }
    // 首位用户：后端已激活；自动登录走与登录页同一条 token 链路
    const result = await login(credentials.username, credentials.password)
    if (result.ok) {
      void navigate(postLoginPath, { replace: true })
      return
    }
    setDone({
      kind: 'activated',
      message: res.message || '注册成功，请返回登录页登录',
    })
  }

  if (done) {
    const pending = done.kind === 'pending'
    return (
      <div className="fc-auth fc-auth--ready">
        <main className="fc-card">
          <LoginMark />
          <p className="fc-eyebrow">注册 / Sign up</p>
          <h1 className="fc-title">{pending ? '等待管理员审批' : '注册成功'}</h1>
          <p className="fc-hint fc-reg-done__message">{done.message}</p>
          <p className="fc-auth__alt">
            <Link to={loginPath()} className="fc-link">
              返回登录
            </Link>
          </p>
        </main>
      </div>
    )
  }

  return (
    <div className="fc-auth fc-auth--ready">
      <main className="fc-card">
        <LoginMark />
        <p className="fc-eyebrow">注册 / Sign up</p>
        <h1 className="fc-title">创建账号</h1>
        <RegisterForm onRegistered={handleRegistered} />
        <p className="fc-auth__alt">
          已有账号？
          <Link to={loginPath()} className="fc-link">
            返回登录
          </Link>
        </p>
      </main>
    </div>
  )
}
