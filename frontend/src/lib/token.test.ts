/**
 * token.ts 纯逻辑单测（node 环境）。
 *
 * parseJwtPayload 是私有函数（未导出），这里通过 isTokenExpired 的返回值间接
 * 覆盖其解析链路：正常三段式 / 坏输入 / 非 JSON payload / base64url-UTF8 解码
 * 各分支均以可观测行为断言。存取链路用内存版 localStorage stub。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
  getTokenIssuedAt,
  hasToken,
  hasUsableRefreshToken,
  hasUsableSession,
  isTokenExpired,
  setTokens,
  shouldRefreshToken,
  withAuthToken,
} from './token'

function b64url(input: unknown): string {
  const raw = typeof input === 'string' ? input : JSON.stringify(input)
  return Buffer.from(raw, 'utf-8').toString('base64url')
}

function makeJwt(payload: Record<string, unknown>): string {
  return `${b64url({ alg: 'HS256', typ: 'JWT' })}.${b64url(payload)}.sig`
}

let storage: Map<string, string>

beforeEach(() => {
  vi.clearAllMocks()
  storage = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => {
      storage.set(key, value)
    },
    removeItem: (key: string) => {
      storage.delete(key)
    },
    clear: () => {
      storage.clear()
    },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('isTokenExpired（经私有 parseJwtPayload 间接覆盖解析链路）', () => {
  it('未过期 token → false', () => {
    const exp = Math.floor(Date.now() / 1000) + 3600
    expect(isTokenExpired(makeJwt({ exp, sub: 'lawyer-1' }))).toBe(false)
  })

  it('已过期 token → true', () => {
    const exp = Math.floor(Date.now() / 1000) - 3600
    expect(isTokenExpired(makeJwt({ exp }))).toBe(true)
  })

  it('30 秒提前量：exp 距今不足 30 秒视为已过期', () => {
    const exp = Math.floor(Date.now() / 1000) + 29
    expect(isTokenExpired(makeJwt({ exp }))).toBe(true)
  })

  it('exp 距今超过 30 秒不视为过期', () => {
    const exp = Math.floor(Date.now() / 1000) + 31
    expect(isTokenExpired(makeJwt({ exp }))).toBe(false)
  })

  it('payload 含中文等多字节字符仍能解析（base64url → UTF-8 解码链路）', () => {
    const exp = Math.floor(Date.now() / 1000) + 3600
    expect(isTokenExpired(makeJwt({ exp, real_name: '张三律师', org: '北京分所' }))).toBe(false)
  })

  it('无 exp 字段 → true', () => {
    expect(isTokenExpired(makeJwt({ sub: 'lawyer-1' }))).toBe(true)
  })

  it('exp 为字符串而非 number → true', () => {
    const exp = String(Math.floor(Date.now() / 1000) + 3600)
    expect(isTokenExpired(makeJwt({ exp }))).toBe(true)
  })

  it('非三段式坏 token → true（parseJwtPayload 取不到第二段返回 null）', () => {
    expect(isTokenExpired('not-a-jwt')).toBe(true)
    expect(isTokenExpired('')).toBe(true)
    expect(isTokenExpired('a.b.c.d.e')).toBe(true) // 多段：split[1] 非法 base64 → 解码抛错被吞
  })

  it('三段式但 payload 非 JSON → true（JSON.parse 抛错被吞为 null）', () => {
    const token = `${b64url({ alg: 'HS256' })}.${b64url('this is not json {')}.sig`
    expect(isTokenExpired(token)).toBe(true)
  })
})

describe('token 存取链路（stub localStorage）', () => {
  it('setTokens 后 getAccessToken / getRefreshToken 可读回', () => {
    setTokens({ access: 'access-token', refresh: 'refresh-token' })
    expect(getAccessToken()).toBe('access-token')
    expect(getRefreshToken()).toBe('refresh-token')
    expect(hasToken()).toBe(true)
  })

  it('clearTokens 后 token 清空、hasToken 为 false', () => {
    setTokens({ access: 'access-token', refresh: 'refresh-token' })
    clearTokens()
    expect(getAccessToken()).toBeNull()
    expect(getRefreshToken()).toBeNull()
    expect(hasToken()).toBe(false)
  })

  it('shouldRefreshToken：无 token → false', () => {
    expect(shouldRefreshToken()).toBe(false)
  })

  it('shouldRefreshToken：token 未过期 → false', () => {
    const exp = Math.floor(Date.now() / 1000) + 3600
    setTokens({ access: makeJwt({ exp }), refresh: 'r' })
    expect(shouldRefreshToken()).toBe(false)
  })

  it('shouldRefreshToken：token 已过期 → true', () => {
    const exp = Math.floor(Date.now() / 1000) - 3600
    setTokens({ access: makeJwt({ exp }), refresh: 'r' })
    expect(shouldRefreshToken()).toBe(true)
  })
})

describe('getTokenIssuedAt（「用最新的 token」的判据）', () => {
  it('iat 换算成毫秒', () => {
    const iat = 1_800_000_000
    expect(getTokenIssuedAt(makeJwt({ iat }))).toBe(iat * 1000)
  })

  it('无 iat / iat 非数字 / 坏 token → null', () => {
    expect(getTokenIssuedAt(makeJwt({ sub: 'x' }))).toBeNull()
    expect(getTokenIssuedAt(makeJwt({ iat: '1800000000' }))).toBeNull()
    expect(getTokenIssuedAt('not-a-jwt')).toBeNull()
  })

  it('后登录的人 iat 更大（两人各有一份有效 token 时取大的那份）', () => {
    const earlier = getTokenIssuedAt(makeJwt({ iat: 1_800_000_000 }))
    const later = getTokenIssuedAt(makeJwt({ iat: 1_800_000_300 }))
    expect(later).toBeGreaterThan(earlier as number)
  })
})

describe('hasUsableSession：进 /login 时到底算不算「已登录」', () => {
  const future = () => Math.floor(Date.now() / 1000) + 3600
  const past = () => Math.floor(Date.now() / 1000) - 3600

  it('什么都没有 → false', () => {
    expect(hasUsableSession()).toBe(false)
    expect(hasUsableRefreshToken()).toBe(false)
  })

  it('access 未过期 → true', () => {
    setTokens({ access: makeJwt({ exp: future() }), refresh: makeJwt({ exp: future() }) })
    expect(hasUsableSession()).toBe(true)
  })

  it('access 已过期但 refresh 未过期 → true（可静默续期，不该要求重登）', () => {
    setTokens({ access: makeJwt({ exp: past() }), refresh: makeJwt({ exp: future() }) })
    expect(hasUsableSession()).toBe(true)
    expect(hasUsableRefreshToken()).toBe(true)
  })

  it('两份都过期 → false（此时才该回登录表单）', () => {
    setTokens({ access: makeJwt({ exp: past() }), refresh: makeJwt({ exp: past() }) })
    expect(hasUsableSession()).toBe(false)
    expect(hasUsableRefreshToken()).toBe(false)
  })

  it('只有 access（无 refresh）且已过期 → false', () => {
    setTokens({ access: makeJwt({ exp: past() }), refresh: '' })
    expect(hasUsableSession()).toBe(false)
  })

  it('只有 refresh 且未过期 → true（access 被清掉的页面也能靠它回来）', () => {
    setTokens({ access: '', refresh: makeJwt({ exp: future() }) })
    expect(hasUsableSession()).toBe(true)
  })
})

describe('withAuthToken（换下载票据，安全审计 M-2）', () => {
  it('换取票据并拼 ?ticket=（JWT 不再进 URL）', async () => {
    // mock 只打 download-ticket 模块，不走真实网络
    const mod = await import('./download-ticket')
    const spy = vi.spyOn(mod, 'withDownloadTicket').mockResolvedValue('/media/a.pdf?ticket=TK')
    try {
      await expect(withAuthToken('/media/a.pdf')).resolves.toBe('/media/a.pdf?ticket=TK')
      expect(spy).toHaveBeenCalledWith('/media/a.pdf')
    } finally {
      spy.mockRestore()
    }
  })

  it('换票失败时原样返回路径（交给后端按 403 处理）', async () => {
    const mod = await import('./download-ticket')
    const spy = vi.spyOn(mod, 'withDownloadTicket').mockResolvedValue('/api/v1/x')
    try {
      await expect(withAuthToken('/api/v1/x')).resolves.toBe('/api/v1/x')
    } finally {
      spy.mockRestore()
    }
  })
})
