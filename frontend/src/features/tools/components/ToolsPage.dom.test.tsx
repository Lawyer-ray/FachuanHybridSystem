// @vitest-environment jsdom
/**
 * 小工具页（/tools）结构测试（jsdom）。
 *
 * 各工具子块各自有独立测试（CompanyLookupBlock / IdentityMergeBlock /
 * ConflictCheckBlock / GsxtReportBlock 与搬来的 ToolDock），这里只验证页面壳把
 * 五个区块都挂上、标题与摘要文案在位，以及「快捷工具」仍是原首页四卡（ToolDock）。
 */
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('./ToolDock', () => ({ ToolDock: () => <div data-testid="dock">快捷工具四卡</div> }))
vi.mock('./CompanyLookupBlock', () => ({ CompanyLookupBlock: () => <div>COMPANY_BLOCK</div> }))
vi.mock('./IdentityMergeBlock', () => ({ IdentityMergeBlock: () => <div>IDENTITY_BLOCK</div> }))
vi.mock('./ConflictCheckBlock', () => ({ ConflictCheckBlock: () => <div>CONFLICT_BLOCK</div> }))
vi.mock('./GsxtReportBlock', () => ({ GsxtReportBlock: () => <div>GSXT_BLOCK</div> }))
vi.mock('./ExpressQueryBlock', () => ({ ExpressQueryBlock: () => <div>EXPRESS_BLOCK</div> }))
vi.mock('./LprInterestBlock', () => ({ LprInterestBlock: () => <div>LPR_BLOCK</div> }))

import { ToolsPage } from './ToolsPage'

describe('ToolsPage', () => {
  it('渲染标题「小工具」与全部区块（快捷工具 / 企业查询 / 身份证合并 / 利冲检查 / GSXT）', () => {
    render(<ToolsPage />)

    expect(screen.getByRole('heading', { level: 1, name: '小工具' })).toBeTruthy()
    expect(screen.getByTestId('dock')).toBeTruthy()
    expect(screen.getByText('COMPANY_BLOCK')).toBeTruthy()
    expect(screen.getByText('IDENTITY_BLOCK')).toBeTruthy()
    expect(screen.getByText('CONFLICT_BLOCK')).toBeTruthy()
    expect(screen.getByText('GSXT_BLOCK')).toBeTruthy()
    expect(screen.getByText('EXPRESS_BLOCK')).toBeTruthy()
    expect(screen.getByText('LPR_BLOCK')).toBeTruthy()
    // 占位说明已删除（真块接管）
    expect(screen.queryByText(/企业信用报告生成接口由后端后续提供/)).toBeNull()
  })

  it('页头摘要列出常用工具名（首页入口卡同口径）', () => {
    render(<ToolsPage />)
    const summary = screen.getByText(/法院短信 · 文书转换 · 文档解析 · 续封申请书/)
    expect(summary.textContent).toContain('LPR 利息计算器')
    expect(summary.textContent).toContain('查企业')
    expect(summary.textContent).toContain('身份证合并')
    expect(summary.textContent).toContain('利冲检查')
    expect(summary.textContent).toContain('快递查询')
  })
})
