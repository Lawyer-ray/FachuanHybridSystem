// @vitest-environment jsdom
/**
 * ThemePicker（设置页「外观」三态分段）：light / dark / system 三个 radio，
 * 点击后写 store + localStorage + `<html>.dark`，选中态用 aria-checked 表达。
 */
import { render, screen, fireEvent } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { THEME_STORAGE_KEY, useTheme } from '@/lib/theme'
import { ThemePicker } from './ThemePicker'

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('dark')
  useTheme.setState({ mode: 'system', resolved: 'light' })
})

describe('ThemePicker', () => {
  it('渲染浅色/深色/跟随系统三个 radio，当前模式的 aria-checked=true', () => {
    render(<ThemePicker />)
    const radios = screen.getAllByRole('radio')
    expect(radios).toHaveLength(3)
    expect(screen.getByRole('radio', { name: '跟随系统' }).getAttribute('aria-checked')).toBe('true')
    expect(screen.getByRole('radio', { name: '浅色' }).getAttribute('aria-checked')).toBe('false')
  })

  it('点「深色」→ 写 localStorage 并给 <html> 挂 .dark；点「浅色」→ 摘掉', () => {
    render(<ThemePicker />)
    fireEvent.click(screen.getByRole('radio', { name: '深色' }))
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    expect(screen.getByRole('radio', { name: '深色' }).getAttribute('aria-checked')).toBe('true')

    fireEvent.click(screen.getByRole('radio', { name: '浅色' }))
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light')
    expect(document.documentElement.classList.contains('dark')).toBe(false)
  })
})
