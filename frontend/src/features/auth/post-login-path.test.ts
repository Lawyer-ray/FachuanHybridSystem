/**
 * 登录后落点校验单测（node 环境）。
 *
 * `state.from` 是 URL 带来的字符串，直接丢给 navigate 等于开一个开放重定向：
 * `//evil.com`（协议相对）与 `/\evil.com`（反斜杠变体）都会被浏览器带去站外。
 */
import { describe, expect, it } from 'vitest'

import { safePostLoginPath } from './post-login-path'

describe('safePostLoginPath', () => {
  it('站内路径原样保留（含 query 与 hash）', () => {
    expect(safePostLoginPath('/projects/42?tab=files#top')).toBe('/projects/42?tab=files#top')
  })

  it('没有 from / 非字符串 → 首页', () => {
    expect(safePostLoginPath(undefined)).toBe('/')
    expect(safePostLoginPath(null)).toBe('/')
    expect(safePostLoginPath(42)).toBe('/')
    expect(safePostLoginPath({ pathname: '/projects' })).toBe('/')
  })

  it('非站内绝对路径 → 首页（相对路径也不接受，避免落到意料之外的当前目录）', () => {
    expect(safePostLoginPath('projects/42')).toBe('/')
    expect(safePostLoginPath('https://evil.example/x')).toBe('/')
  })

  it('协议相对地址 //evil.example 被挡下（开放重定向）', () => {
    expect(safePostLoginPath('//evil.example/login')).toBe('/')
  })

  it('反斜杠变体 /\\evil.example 被挡下（浏览器可能解析成站外）', () => {
    expect(safePostLoginPath('/\\evil.example')).toBe('/')
  })

  it('登录页自己不算目标（否则登完原地打转）', () => {
    expect(safePostLoginPath('/login')).toBe('/')
    expect(safePostLoginPath('/login?from=%2Fprojects')).toBe('/')
  })
})
