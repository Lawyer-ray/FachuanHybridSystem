// @vitest-environment jsdom
/**
 * AutomationReportsCard 测试（jsdom）。
 *
 * 这张卡在首页只有两种结局：要么渲染「一行一台机器人」，要么**整块消失**。
 * 这里锁死六件事：
 * - 没有汇报 → 不渲染（首页不给附属模块留空态占位）
 * - 有汇报 → 行文案 = 机器名 · 今天/昨天/日期 + 一句话结论
 * - 未读 → 整行文字加重 + 行尾小圆点
 * - 点行 → 先发已读回执（失败也照跳），再按 items[0].href 跳转
 * - 汇报里**带可下载文件**（扫描件拆分的产物）→ 点行开详情抽屉逐份下载，不跳页
 * - 请求失败 → 不渲染（不弹错、不留红条）
 * 外加超过 3 行时的折叠、「全部已读」走向 ack-all，以及**右键删除**。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  fetchAutomationReports: vi.fn(),
  ackAutomationReport: vi.fn(),
  ackAllAutomationReports: vi.fn(),
  deleteAutomationReport: vi.fn(),
  AUTOMATION_REPORTS_KEY: ['automation-reports'] as const,
}))

vi.mock('../api', () => ({ ...apiMock }))

const navMock = vi.hoisted(() => ({ navigate: vi.fn() }))
vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>()
  return { ...actual, useNavigate: () => navMock.navigate }
})

// 「今天 / 昨天」按固定日期判：否则测试跑在 12 月后，11-30 会变成「11月30日」
vi.mock('@/hooks/use-today', () => ({ useToday: () => new Date(2026, 10, 30) })) // 2026-11-30

import type { AutomationReport } from '../api'
import { AutomationReportsCard } from './AutomationReportsCard'

function wrap(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

function report(over: Partial<AutomationReport> = {}): AutomationReport {
  return {
    id: 1,
    kind: 'oa_backfill',
    source_label: 'OA 案号回填',
    level: 'info',
    report_date: '2026-11-30',
    title: '回填 3 个项目的 OA 案号',
    counts: { filled: 3 },
    items: [],
    run_count: 1,
    is_unread: false,
    updated_at: '2026-11-30T09:12:00+08:00',
    ...over,
  }
}

/** 让 query 走完一轮（含 react-query 的通知批处理）后再断言 DOM 终态 */
async function flushQueries() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0))
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.ackAutomationReport.mockResolvedValue({ ok: true, unread: 0 })
  apiMock.ackAllAutomationReports.mockResolvedValue({ ok: true, unread: 0 })
})

describe('AutomationReportsCard', () => {
  it('没有汇报：整块不渲染（首页不留空态占位）', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({ items: [], unread: 0 })
    const { container } = render(wrap(<AutomationReportsCard />))
    await flushQueries()
    expect(apiMock.fetchAutomationReports).toHaveBeenCalledTimes(1)
    expect(container.innerHTML).toBe('')
    expect(screen.queryByText('机器人')).toBeNull()
  })

  it('有汇报：一行一台机器人，机器名 · 今天/昨天/日期 + 结论', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [
        report({
          id: 1,
          report_date: '2026-11-30',
          items: [{ label: '查看项目', href: '/workbench' }],
        }),
        report({ id: 2, report_date: '2026-11-29', level: 'error', title: '扫描失败：OA 登录失效' }),
        report({ id: 3, kind: 'preservation', source_label: '财产保全续期', report_date: '2026-11-28' }),
      ],
      unread: 2,
    })
    render(wrap(<AutomationReportsCard />))

    expect(await screen.findByText('机器人')).toBeTruthy()
    expect(screen.getByText('2 条未读')).toBeTruthy()
    // 日期口径：今天 / 昨天 / 更早按中文月日
    expect(screen.getByText('OA 案号回填 · 今天')).toBeTruthy()
    expect(screen.getByText('OA 案号回填 · 昨天')).toBeTruthy()
    expect(screen.getByText('财产保全续期 · 11月28日')).toBeTruthy()
    expect(screen.getByText('扫描失败：OA 登录失效')).toBeTruthy()
    // 行是按钮，无障碍名拼成「<机器人名> <结论>」
    expect(screen.getByRole('button', { name: 'OA 案号回填 回填 3 个项目的 OA 案号' })).toBeTruthy()
  })

  it('未读：整行文字加重，行尾多一个小圆点；已读行不加', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [report({ id: 1, is_unread: true }), report({ id: 2, title: '已读的那台', is_unread: false })],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    const unreadTitle = await screen.findByText('回填 3 个项目的 OA 案号')
    // 加重挂在标题的父容器上（整行一起变重，包括机器名/日期）
    expect(unreadTitle.parentElement?.className).toContain('font-medium')
    const unreadRow = screen.getByRole('button', { name: 'OA 案号回填 回填 3 个项目的 OA 案号' })
    expect(unreadRow.querySelector('.bg-status-blue')).toBeTruthy()

    const readTitle = screen.getByText('已读的那台')
    expect(readTitle.parentElement?.className).not.toContain('font-medium')
    const readRow = screen.getByRole('button', { name: 'OA 案号回填 已读的那台' })
    expect(readRow.querySelector('.bg-status-blue')).toBeNull()
  })

  it('点行：先发已读回执，再按 items[0].href 跳转', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [report({ id: 42, items: [{ label: '查看项目', href: '/workbench/projects?oa=1' }] })],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    fireEvent.click(await screen.findByRole('button', { name: 'OA 案号回填 回填 3 个项目的 OA 案号' }))
    expect(apiMock.ackAutomationReport).toHaveBeenCalledWith(42)
    await waitFor(() => expect(navMock.navigate).toHaveBeenCalledWith('/workbench/projects?oa=1'))
  })

  it('带可下载文件的汇报（扫描件拆分）：点行开详情抽屉，不直接跳页', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [
        report({
          id: 9,
          kind: 'pdf_split_ready',
          source_label: '扫描件拆分',
          title: '拆出 2 份材料（10 页）',
          counts: { materials: 2, pages: 10 },
          items: [
            { label: '打开拆分结果，逐份核对', href: '/material-prep/77?stage=todo', kind: 'page' },
            {
              label: '起诉状（p1-7）',
              href: '/api/v1/pdf-splitting/jobs/job-1/segments/12/pdf',
              kind: 'download',
            },
          ],
        }),
      ],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    fireEvent.click(await screen.findByRole('button', { name: '扫描件拆分 拆出 2 份材料（10 页）' }))

    // 抽屉里逐份列出可下载文件：这是「首页汇报 → 直接下载」的落点
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())
    expect(screen.getByRole('button', { name: '下载 起诉状（p1-7）' })).toBeTruthy()
    // 不允许把律师直接甩去别的页面（老行为只对没有可下载文件的汇报保留）
    expect(navMock.navigate).not.toHaveBeenCalled()
    expect(apiMock.ackAutomationReport).toHaveBeenCalledWith(9)
  })

  it('材料清单型汇报（回传件拆分）：点行开抽屉看拆出了哪几份，不直接跳走', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [
        report({
          id: 11,
          kind: 'inbox_returned_split',
          source_label: '回传件拆分',
          title: '拆出 2 份材料，已归入「某案」，另有 1 项未写入',
          counts: { materials: 2, skipped: 1 },
          items: [
            { label: '打开案件「某案」', href: '/bank-litigation/490', kind: 'page' },
            { label: '诉讼_仲裁_案件专项代理合同', hint: '1-律师资料/1-合同', kind: 'material' },
            { label: '律师办案服务质量监督卡', hint: '1-律师资料/1-合同', kind: 'material' },
          ],
        }),
      ],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    fireEvent.click(await screen.findByRole('button', { name: /回传件拆分/ }))

    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())
    // 材料名与落位都在抽屉里；点「打开案件」才跳页
    expect(screen.getByText('诉讼_仲裁_案件专项代理合同')).toBeTruthy()
    expect(screen.getAllByText('1-律师资料/1-合同')).toHaveLength(2)
    expect(navMock.navigate).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: /打开案件/ }))
    expect(navMock.navigate).toHaveBeenCalledWith('/bank-litigation/490')
  })

  it('回执失败：静默，不拦跳转也不弹错', async () => {
    apiMock.ackAutomationReport.mockRejectedValue(new Error('ack 挂了'))
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [report({ id: 7, items: [{ label: '查看项目', href: '/workbench' }] })],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    fireEvent.click(await screen.findByRole('button', { name: 'OA 案号回填 回填 3 个项目的 OA 案号' }))
    await waitFor(() => expect(navMock.navigate).toHaveBeenCalledWith('/workbench'))
  })

  it('超过 3 条：只显示前 3 行 + 「还有 N 条」，全部已读走 ack-all', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [1, 2, 3, 4, 5].map((id) => report({ id, title: `第 ${id} 条结论` })),
      unread: 5,
    })
    render(wrap(<AutomationReportsCard />))

    expect(await screen.findByText('第 3 条结论')).toBeTruthy()
    expect(screen.queryByText('第 4 条结论')).toBeNull()
    expect(screen.getByText('还有 2 条')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '全部已读' }))
    await waitFor(() => expect(apiMock.ackAllAutomationReports).toHaveBeenCalledTimes(1))
    // 已读态在服务端，回执成功后重取一次（让未读小圆点与计数一起消失）
    await waitFor(() => expect(apiMock.fetchAutomationReports).toHaveBeenCalledTimes(2))
  })

  it('请求失败：整块不渲染，不弹错', async () => {
    apiMock.fetchAutomationReports.mockRejectedValue(new Error('接口挂了'))
    const { container } = render(wrap(<AutomationReportsCard />))
    await flushQueries()
    expect(container.innerHTML).toBe('')
    expect(screen.queryByText('机器人')).toBeNull()
    expect(screen.queryByText(/接口挂了/)).toBeNull()
  })
})


describe('AutomationReportsCard：右键删除', () => {
  it('右键行 → 菜单出现「删除这条汇报」→ 调删除接口并按 id 精准删除', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [report(), report({ id: 77, source_label: '另一台机器', title: '处理了 12 份文书' })],
      unread: 0,
    })
    apiMock.deleteAutomationReport.mockResolvedValue({ ok: true, unread: 0 })
    render(wrap(<AutomationReportsCard />))

    const row = await screen.findByRole('button', { name: /OA 案号回填/ })
    // Radix 的 ContextMenu 由 contextmenu 事件打开（右键 / 触屏长按）
    await act(async () => {
      fireEvent.contextMenu(row)
    })

    const item = await screen.findByRole('menuitem', { name: '删除这条汇报' })
    await act(async () => {
      fireEvent.click(item)
    })

    // 只删被右键的那一条，另一台机器的汇报不受影响
    await waitFor(() => expect(apiMock.deleteAutomationReport).toHaveBeenCalledTimes(1))
    expect(apiMock.deleteAutomationReport).toHaveBeenCalledWith(1)
  })

  it('删除失败：静默（不弹错、不把整块卡片变成错误态）', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({ items: [report()], unread: 0 })
    apiMock.deleteAutomationReport.mockRejectedValue(new Error('boom'))
    render(wrap(<AutomationReportsCard />))

    const row = await screen.findByRole('button', { name: /OA 案号回填/ })
    await act(async () => {
      fireEvent.contextMenu(row)
    })
    const item = await screen.findByRole('menuitem', { name: '删除这条汇报' })
    await act(async () => {
      fireEvent.click(item)
    })

    await waitFor(() => expect(apiMock.deleteAutomationReport).toHaveBeenCalled())
    // 失败不抛到渲染层：行还在、卡片还在
    expect(screen.getByRole('button', { name: /OA 案号回填/ })).toBeTruthy()
  })
})
