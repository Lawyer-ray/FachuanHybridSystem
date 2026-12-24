/**
 * 注册表单。
 *
 * 与 PasswordLoginForm 共用登录页家族的原生字段/按钮样式（fc-fields / fc-input /
 * fc-btn）：注册页是同一张白底卡片，只是标题与字段不同，不另起一套视觉。
 *
 * 字段与后端 POST /organization/register 的 RegisterIn 对齐：username / password
 * 必填，real_name / phone 可空。密码策略以后端 AUTH_PASSWORD_VALIDATORS 为准
 * （这里只做 8 位长度前置提示，常见密码/纯数字由后端返回可读文案）。
 */
import { useState } from 'react'

import { errMessage } from '@/lib/errors'

import { authApi } from '../api'
import type { RegisterResponse } from '../types'

interface Props {
  /** 注册成功回调（res.success=true）；返回 Promise 以便提交态覆盖后续登录 */
  onRegistered: (
    res: RegisterResponse,
    credentials: { username: string; password: string },
  ) => Promise<void> | void
}

export function RegisterForm({ onRegistered }: Props) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [realName, setRealName] = useState('')
  const [phone, setPhone] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmedUsername = username.trim()
    if (trimmedUsername.length < 3) {
      setError('用户名至少 3 个字符')
      return
    }
    if (password.length < 8) {
      setError('密码至少 8 位')
      return
    }
    setLoading(true)
    setError('')
    try {
      const res = await authApi.register({
        username: trimmedUsername,
        password,
        real_name: realName.trim() || null,
        phone: phone.trim() || null,
      })
      if (!res.success) {
        setError(res.message || '注册失败，请稍后重试')
        return
      }
      await onRegistered(res, { username: trimmedUsername, password })
    } catch (err) {
      setError(errMessage(err, '注册失败，请稍后重试'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <form className="fc-fields" onSubmit={(e) => { void submit(e) }} noValidate>
      <div className="fc-field">
        <label className="fc-field__label" htmlFor="fc-reg-username">
          用户名 / Username
        </label>
        <div className="fc-field__row">
          <input
            id="fc-reg-username"
            name="username"
            className="fc-input"
            placeholder="请输入用户名（至少 3 个字符）"
            autoComplete="username"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
        </div>
      </div>

      <div className="fc-field">
        <label className="fc-field__label" htmlFor="fc-reg-password">
          密码 / Password
        </label>
        <div className="fc-field__row fc-field__row--action">
          <input
            id="fc-reg-password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            className="fc-input"
            placeholder="请输入密码（至少 8 位）"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-describedby="fc-reg-password-hint"
          />
          <button
            type="button"
            className="fc-input-toggle"
            aria-pressed={showPassword}
            onClick={() => setShowPassword((v) => !v)}
          >
            {showPassword ? '隐藏' : '显示'}
          </button>
        </div>
        <p id="fc-reg-password-hint" className="fc-hint fc-field__hint">
          至少 8 位，不能是纯数字或常见密码
        </p>
      </div>

      <div className="fc-field">
        <label className="fc-field__label" htmlFor="fc-reg-real-name">
          真实姓名 / Name（选填）
        </label>
        <div className="fc-field__row">
          <input
            id="fc-reg-real-name"
            name="real_name"
            className="fc-input"
            placeholder="用于案件文书与审批显示"
            autoComplete="name"
            value={realName}
            onChange={(e) => setRealName(e.target.value)}
          />
        </div>
      </div>

      <div className="fc-field">
        <label className="fc-field__label" htmlFor="fc-reg-phone">
          手机号 / Phone（选填）
        </label>
        <div className="fc-field__row">
          <input
            id="fc-reg-phone"
            name="phone"
            type="tel"
            className="fc-input"
            placeholder="请输入手机号"
            autoComplete="tel"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
          />
        </div>
      </div>

      {error && (
        <p className="fc-error" role="alert">
          {error}
        </p>
      )}

      <button type="submit" className="fc-btn" disabled={loading}>
        {loading ? '注册中…' : '注册'}
      </button>
    </form>
  )
}
