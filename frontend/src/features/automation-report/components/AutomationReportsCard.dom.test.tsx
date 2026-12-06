// @vitest-environment jsdom
/**
 * AutomationReportsCard 测试（jsdom）。
 *
 * 这张卡在首页只有两种结局：要么渲染「一行一台机器人」，要么**整块消失**。
 * 这里锁死六件事：
 * - **常驻**：没有汇报只会少一行字，卡（和「历史」入口）始终在（2026-12 改）
 * - 有汇报 → 行文案 = 机器名 · 今天/昨天/日期 + 一句话结论
 * - 未读 → 整行文字加重 + 行尾小圆点
 * - 点行 → 先发已读回执（失败也照跳），再按 items[0].href 跳转
 * - 汇报里**带可下载文件**（扫描件拆分的产物）→ 点行开详情抽屉逐份下载，不跳页
 * - 汇报里**条目多于一条**（回传件汇报那种，items 不带 kind）→ 也开抽屉，不再只落进 items[0]
 * - 请求失败 → 不渲染（不弹错、不留红条）
 * 外加超过 3 行时的折叠、「全部已读」走向 ack-all，以及**右键已阅**（不再是删除）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  fetchAutomationReports: vi.fn(),
  ackAutomationReport: vi.fn(),
  ackAllAutomationReports: vi.fn(),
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

/**
 * 让 query 走完一轮（含 react-query 的通知批处理）后再断言 DOM 终态。
 *
 * 只等**一个**宏任务不够：mock 的 `resolve` 落进微任务后，react-query 还要再排一次
 * 通知才重渲染。机器负载高的时候（并行 worker / 另一个会话在跑 tsc）断言会落在
 * 「正在读取…」那一帧上，同一个用例时绿时红——实测 load≈20 时本文件 6 跑 4 红。
 * 连跑几轮宏任务把「解析 → 通知 → 重渲染」全部放完，断言不依赖调度运气。
 */
async function flushQueries() {
  await act(async () => {
    for (let i = 0; i < 5; i += 1) await new Promise((r) => setTimeout(r, 0))
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.ackAutomationReport.mockResolvedValue({ ok: true, unread: 0 })
  apiMock.ackAllAutomationReports.mockResolvedValue({ ok: true, unread: 0 })
})

describe('AutomationReportsCard', () => {
  it('没有汇报：卡常驻，只给一行空态——「历史」入口不能跟着消失', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({ items: [], unread: 0 })
    render(wrap(<AutomationReportsCard />))
    await flushQueries()

    expect(apiMock.fetchAutomationReports).toHaveBeenCalledTimes(1)
    // 用 getAllByText：并行 worker 里若上一个用例的 DOM 未被清理，getByText 会因「命中多个」直接抛错
    expect(screen.getAllByText('机器人').length).toBeGreaterThan(0)
    expect(screen.getByText('最近 7 天没有机器人汇报')).toBeTruthy()
    // 关键：没有汇报的那几天，也要能点进历史
    expect(screen.getByRole('button', { name: '历史' })).toBeTruthy()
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

    // 等数据到位：卡头现在**先**出现（常驻），不能拿它当「数据已到」的信号
    expect(await screen.findByText('2 条未读')).toBeTruthy()
    expect(screen.getByText('机器人')).toBeTruthy()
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
            // 案件工作台已随原型页删除：汇报里的「打开」只当普通站内链接透传
            { label: '打开项目「某案」', href: '/projects/490', kind: 'page' },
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
    // 材料名与落位都在抽屉里；点「打开项目」才跳页
    expect(screen.getByText('诉讼_仲裁_案件专项代理合同')).toBeTruthy()
    expect(screen.getAllByText('1-律师资料/1-合同')).toHaveLength(2)
    expect(navMock.navigate).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: /打开项目/ }))
    expect(navMock.navigate).toHaveBeenCalledWith('/projects/490')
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
    // 折叠行的剩余条数必须是**能点的入口**（历史明细就在那个弹层里）
    expect(screen.getByRole('button', { name: /还有 2 条/ })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '全部已读' }))
    await waitFor(() => expect(apiMock.ackAllAutomationReports).toHaveBeenCalledTimes(1))
    // 已读态在服务端，回执成功后重取一次（让未读小圆点与计数一起消失）
    await waitFor(() => expect(apiMock.fetchAutomationReports).toHaveBeenCalledTimes(2))
  })

  it('「历史」打开最近 30 天的分组列表，点一条就跳转', async () => {
    apiMock.fetchAutomationReports.mockImplementation(async (days = 7) => ({
      items:
        days === 30
          ? [
              report({ id: 11, title: '今天的结论' }),
              report({ id: 12, report_date: '2026-11-28', title: '上周的结论', items: [{ label: '打开', href: '/projects/9' }] }),
            ]
          : [report({ id: 11, title: '今天的结论' })],
      unread: 1,
    }))
    render(wrap(<AutomationReportsCard />))

    fireEvent.click(await screen.findByRole('button', { name: '历史' }))

    // 窗口拉到 30 天（卡片自己是 7 天），并按天分组：11 月 28 日那条与今天不同组
    expect(await screen.findByText('上周的结论')).toBeTruthy()
    // 弹层只留一行说明（「仅自己可见」）；再堆一段解释就是让人先读文案才看数据
    expect(screen.getByText('仅自己可见')).toBeTruthy()
    expect(screen.queryByText(/同所同事/)).toBeNull()
    expect(apiMock.fetchAutomationReports).toHaveBeenCalledWith(30)
    expect(screen.getByText('11月28日')).toBeTruthy()

    fireEvent.click(screen.getByTitle('上周的结论'))
    await waitFor(() => expect(navMock.navigate).toHaveBeenCalledWith('/projects/9'))
    // 跳转前先把弹层关掉，回来时不被盖住
    await waitFor(() => expect(screen.queryByText('机器人汇报 · 最近 30 天')).toBeNull())
  })

  // 追加在 `AutomationReportsCard` 这个 describe 的末尾（「历史」之后、「请求失败」之前）。
  // 与「材料清单型汇报」同为「点行开抽屉」，但这一条**一个 download / material 条目都没有**
  // （items 不带 kind），锁的是新判据「items.length > 1 也开抽屉」。
  // 单条仍然直跳 items[0].href，由上面「点行：先发已读回执，再按 items[0].href 跳转」那条锁着。
  it('多条条目但都不带 kind（回传件汇报）：点行开抽屉，第 2 条起不再不可达', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [
        report({
          id: 12,
          kind: 'inbox_returned_filing',
          source_label: '回传件归位',
          title: '3 封回传件等你确认',
          items: [
            { label: '打开项目「某案」', href: '/projects/491' },
            { label: '打开项目「某某合同」', href: '/projects/88' },
            { label: '待归位：2026-11-28 扫描件.pdf', hint: '认不出案件' },
          ],
        }),
      ],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    fireEvent.click(await screen.findByRole('button', { name: '回传件归位 3 封回传件等你确认' }))

    // 抽屉把三条都列出来：卡片那一行只装得下 items[0]
    await waitFor(() => expect(screen.getByRole('dialog')).toBeTruthy())
    expect(screen.getByText('打开项目「某某合同」')).toBeTruthy()
    expect(screen.getByText('待归位：2026-11-28 扫描件.pdf')).toBeTruthy()
    // 不再是「只跳 items[0].href」
    expect(navMock.navigate).not.toHaveBeenCalled()

    // 抽屉里的第 2 条能点：这才是「3 封邮件都能打开」的实际落点
    fireEvent.click(screen.getByRole('button', { name: '打开项目「某某合同」' }))
    expect(navMock.navigate).toHaveBeenCalledWith('/projects/88')
  })

  it('请求失败：卡仍常驻，写一行小字，不弹错也不透出原始报错', async () => {
    apiMock.fetchAutomationReports.mockRejectedValue(new Error('接口挂了'))
    render(wrap(<AutomationReportsCard />))
    await flushQueries()
    expect(screen.getByText('机器人')).toBeTruthy()
    expect(screen.getByText('汇报读取失败，稍后再试')).toBeTruthy()
    expect(screen.queryByText(/接口挂了/)).toBeNull()
  })
})


describe('AutomationReportsCard：右键已阅', () => {
  it('右键未读行 → 菜单是「标为已阅」→ 发回执并按 id 精准标记', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [report({ is_unread: true }), report({ id: 77, source_label: '另一台机器', title: '处理了 12 份文书' })],
      unread: 1,
    })
    apiMock.ackAutomationReport.mockResolvedValue({ ok: true, unread: 0 })
    render(wrap(<AutomationReportsCard />))

    const row = await screen.findByRole('button', { name: /OA 案号回填/ })
    // Radix 的 ContextMenu 由 contextmenu 事件打开（右键 / 触屏长按）
    await act(async () => {
      fireEvent.contextMenu(row)
    })

    const item = await screen.findByRole('menuitem', { name: '标为已阅' })
    await act(async () => {
      fireEvent.click(item)
    })

    await waitFor(() => expect(apiMock.ackAutomationReport).toHaveBeenCalledWith(1))
    // 右键已阅**不会**顺手跳页（点行才会跳）
    expect(navMock.navigate).not.toHaveBeenCalled()
    // 也不再提供删除：汇报是记录，删掉只是把它藏起来
    expect(screen.queryByRole('menuitem', { name: /删除/ })).toBeNull()
  })

  it('已阅的行变灰并划删除线，与未读行在视觉上分得开', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({
      items: [report({ id: 1, is_unread: true }), report({ id: 2, title: '这条我看过了', is_unread: false })],
      unread: 1,
    })
    render(wrap(<AutomationReportsCard />))

    expect(await screen.findByText('这条我看过了')).toBeTruthy()
    const read = screen.getByText('这条我看过了').closest('span.min-w-0') as HTMLElement
    const unread = screen.getByText('回填 3 个项目的 OA 案号').closest('span.min-w-0') as HTMLElement
    expect(read.className).toContain('line-through')
    expect(unread.className).not.toContain('line-through')
  })

  it('回执失败：静默（不弹错、不把整块卡片变成错误态）', async () => {
    apiMock.fetchAutomationReports.mockResolvedValue({ items: [report({ is_unread: true })], unread: 1 })
    apiMock.ackAutomationReport.mockRejectedValue(new Error('boom'))
    render(wrap(<AutomationReportsCard />))

    const row = await screen.findByRole('button', { name: /OA 案号回填/ })
    await act(async () => {
      fireEvent.contextMenu(row)
    })
    const item = await screen.findByRole('menuitem', { name: '标为已阅' })
    await act(async () => {
      fireEvent.click(item)
    })

    await waitFor(() => expect(apiMock.ackAutomationReport).toHaveBeenCalled())
    expect(screen.getByRole('button', { name: /OA 案号回填/ })).toBeTruthy()
  })
})
