// @vitest-environment jsdom
/**
 * /demo/live 终态展厅页冒烟测试。
 */

import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { DemoLivePage } from './DemoLivePage'
import { disableDemoMode, getDemoMode } from './demo-mode'

afterEach(() => {
  disableDemoMode()
})

describe('DemoLivePage', () => {
  it('进入后自动切换为 live 模式并展示 8 张目的地卡与回演示台入口', () => {
    render(<DemoLivePage />)
    expect(getDemoMode()).toBe('live')
    expect(screen.getByText('首页 · 今日工作台')).toBeTruthy()
    expect(screen.getByText('45 页整包扫描件阅读器')).toBeTruthy()
    expect(screen.getByText('归档工作台（特批 2 层）')).toBeTruthy()
    expect(screen.getByText('Final 案卷合订本（真 PDF）')).toBeTruthy()
    expect(screen.getByRole('button', { name: /返回 20 步演示台/ })).toBeTruthy()
  })
})
