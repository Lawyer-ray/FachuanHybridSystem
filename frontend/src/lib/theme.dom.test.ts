// @vitest-environment jsdom
/**
 * 外观主题（`lib/theme.ts`）：三态（light/dark/system）+ `.dark` 挂摘 + 持久化。
 *
 * 钉住三件事：
 * 1. `resolveTheme` 对 system 读 `prefers-color-scheme`；light/dark 恒定；
 * 2. `setMode` 写 localStorage 并把 `.dark` / `colorScheme` 落到 `<html>`；
 * 3. 内联脚本与 store 共用同一个 storage key（`fachuan:theme`）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { applyTheme, resolveTheme, THEME_STORAGE_KEY, useTheme } from './theme'

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('dark')
  document.documentElement.style.colorScheme = ''
  useTheme.setState({ mode: 'system', resolved: 'light' })
})

describe('theme', () => {
  it('THEME_STORAGE_KEY 与 index.html 内联脚本一致', () => {
    expect(THEME_STORAGE_KEY).toBe('fachuan:theme')
  })

  it('resolveTheme：light/dark 固定；system 跟随 prefers-color-scheme', () => {
    expect(resolveTheme('light')).toBe('light')
    expect(resolveTheme('dark')).toBe('dark')
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('prefers-color-scheme: dark'), addEventListener: vi.fn(), removeEventListener: vi.fn() }))
    expect(resolveTheme('system')).toBe('dark')
    vi.unstubAllGlobals()
  })

  it('setMode 写 localStorage 并切 <html> 的 .dark 与 colorScheme', () => {
    useTheme.getState().setMode('dark')
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    expect(document.documentElement.style.colorScheme).toBe('dark')
    useTheme.getState().setMode('light')
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light')
    expect(document.documentElement.classList.contains('dark')).toBe(false)
    expect(document.documentElement.style.colorScheme).toBe('light')
  })

  it('applyTheme 返回解析后的主题', () => {
    expect(applyTheme('dark')).toBe('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })
})
