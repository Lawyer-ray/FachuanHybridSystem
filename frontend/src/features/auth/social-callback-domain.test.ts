import { describe, expect, it } from 'vitest'
import { resolveCallbackError, sanitizeRedirect, withQuery } from './social-callback-domain'
import { SOCIAL_LOGIN_ERROR_TEXT } from './constants'

describe('sanitizeRedirect', () => {
  it('放行站内相对路径', () => {
    expect(sanitizeRedirect('/')).toBe('/')
    expect(sanitizeRedirect('/material-prep')).toBe('/material-prep')
    expect(sanitizeRedirect('/material-prep/abc-123')).toBe('/material-prep/abc-123')
  })

  it('放行带 query 的相对路径', () => {
    expect(sanitizeRedirect('/search?q=test&sort=desc')).toBe('/search?q=test&sort=desc')
  })

  it('拒绝协议相对 URL（浏览器会当绝对地址）', () => {
    expect(sanitizeRedirect('//evil.com')).toBe('/')
    expect(sanitizeRedirect('//evil.com/path')).toBe('/')
  })

  it('拒绝反斜杠变体（部分浏览器把 /\\evil.com 解析成站外）', () => {
    expect(sanitizeRedirect('/\\evil.com')).toBe('/')
    expect(sanitizeRedirect('\\/evil.com')).toBe('/')
  })

  it('登录页自己不算落点（否则回调完原地打转）', () => {
    expect(sanitizeRedirect('/login')).toBe('/')
    expect(sanitizeRedirect('/login?from=%2Fprojects')).toBe('/')
    expect(sanitizeRedirect('/login#top')).toBe('/')
  })

  it('拒绝带协议的绝对地址', () => {
    expect(sanitizeRedirect('https://evil.com')).toBe('/')
    expect(sanitizeRedirect('http://evil.com/path')).toBe('/')
  })

  it('拒绝危险 scheme', () => {
    expect(sanitizeRedirect('javascript:alert(1)')).toBe('/')
    expect(sanitizeRedirect('data:text/html,<script>')).toBe('/')
  })

  it('空值回落首页', () => {
    expect(sanitizeRedirect(null)).toBe('/')
    expect(sanitizeRedirect('')).toBe('/')
  })
})

describe('resolveCallbackError', () => {
  it('已知错误码映射为可读文案', () => {
    expect(resolveCallbackError('state_expired')).toBe(SOCIAL_LOGIN_ERROR_TEXT.state_expired)
    expect(resolveCallbackError('provider_denied')).toBe(SOCIAL_LOGIN_ERROR_TEXT.provider_denied)
  })

  it('空错误码返回空串（供调用方区分"没报错"）', () => {
    expect(resolveCallbackError(null)).toBe('')
    expect(resolveCallbackError('')).toBe('')
  })

  it('未知错误码归一为通用失败，不透出后端细节', () => {
    expect(resolveCallbackError('some_internal_traceback_xyz')).toBe(SOCIAL_LOGIN_ERROR_TEXT.exchange_failed)
  })

  it('原型链键（toString 等）不算已知错误码，返回 fallback 文案', () => {
    // 'toString' in obj 会沿原型链命中，旧实现会透出 undefined 文案
    expect(resolveCallbackError('toString')).toBe(SOCIAL_LOGIN_ERROR_TEXT.exchange_failed)
    expect(resolveCallbackError('constructor')).toBe(SOCIAL_LOGIN_ERROR_TEXT.exchange_failed)
    expect(resolveCallbackError('hasOwnProperty')).toBe(SOCIAL_LOGIN_ERROR_TEXT.exchange_failed)
  })

  it('所有文案都非空', () => {
    for (const [code, text] of Object.entries(SOCIAL_LOGIN_ERROR_TEXT)) {
      expect(text.length, code).toBeGreaterThan(0)
    }
  })
})

describe('withQuery', () => {
  it('无 query 的路径直接追加参数', () => {
    expect(withQuery('/settings/bindings', { bound: 'feishu' })).toBe('/settings/bindings?bound=feishu')
  })

  it('保留原有 query，不覆盖无关参数', () => {
    expect(withQuery('/search?q=a&sort=desc', { bound: 'feishu' })).toBe('/search?q=a&sort=desc&bound=feishu')
  })

  it('同名参数以新值为准', () => {
    expect(withQuery('/settings/bindings?bound=wechat', { bound: 'feishu' })).toBe('/settings/bindings?bound=feishu')
  })
})
