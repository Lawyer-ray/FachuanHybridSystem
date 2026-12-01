// @vitest-environment jsdom
/**
 * 汇报详情抽屉：**「机器人说拆好了」之后，律师能直接把文件拿走**。
 *
 * 每个用例对着一条会真出事的规矩：
 *
 * 1. **下载必须经一次性票据**。裸 `<a href>` 打开后端下载直链必然 401（JWT 在
 *    localStorage，只有 ky 请求带 Authorization；安全审计 M-2 的事故就是它）。
 *    所以断言「换票函数收到的纯路径」与「downloadUrl 收到的是换过票的 URL」。
 * 2. **换票失败不许放行**。`withDownloadTicket` 失败时原样返回 url，放过去就是
 *    打开一个只写着 401 的标签页——要报人话，且不触发下载。
 * 3. **下载中不许重复取票**：票据一次性 + 只活 60 秒，连点两次后一次必 401。
 * 4. **路由条目走跳转、下载条目走下载**，两者不能串。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const dlMock = vi.hoisted(() => ({
  withDownloadTicket: vi.fn(),
  downloadUrl: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() }))

vi.mock('@/lib/download-ticket', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/download-ticket')>()
  return {
    appendTicket: actual.appendTicket,
    stripTicket: actual.stripTicket,
    withDownloadTicket: dlMock.withDownloadTicket,
  }
})
vi.mock('@/lib/download', () => ({ downloadUrl: dlMock.downloadUrl, saveBlob: vi.fn() }))
vi.mock('sonner', () => ({ toast: toastMock }))
// 「今天 / 昨天」按固定日期判，否则跑过 12 月后 11-30 会变成「11月30日」
vi.mock('@/hooks/use-today', () => ({ useToday: () => new Date(2026, 10, 30) }))

import type { AutomationReport } from '../api'
import { AutomationReportDrawer } from './AutomationReportDrawer'

const PDF_HREF = '/api/v1/pdf-splitting/jobs/job-1/segments/12/pdf'

function splitReport(over: Partial<AutomationReport> = {}): AutomationReport {
  return {
    id: 9,
    kind: 'pdf_split_ready',
    source_label: '扫描件拆分',
    level: 'info',
    report_date: '2026-11-30',
    title: '拆出 2 份材料（10 页）：诉讼_仲裁_案件专项代理合同、民事诉讼风险告知书',
    counts: { materials: 2, pages: 10, need_review: 0 },
    items: [
      { label: '打开拆分结果，逐份核对', href: '/material-prep/77?stage=todo', kind: 'page' },
      {
        label: '诉讼_仲裁_案件专项代理合同（p1-7）',
        href: PDF_HREF,
        kind: 'download',
      },
      {
        label: '民事诉讼风险告知书（p8-10）',
        href: '/api/v1/pdf-splitting/jobs/job-1/segments/13/pdf',
        kind: 'download',
      },
    ],
    run_count: 1,
    is_unread: true,
    updated_at: '2026-11-30T09:12:00+08:00',
    ...over,
  }
}

function renderDrawer(report: AutomationReport | null, onOpenPage = vi.fn()) {
  const onClose = vi.fn()
  render(<AutomationReportDrawer report={report} onClose={onClose} onOpenPage={onOpenPage} />)
  return { onClose, onOpenPage }
}

beforeEach(() => {
  vi.clearAllMocks()
  dlMock.withDownloadTicket.mockImplementation(async (url: string) => `${url}?ticket=tk`)
})

describe('AutomationReportDrawer', () => {
  it('关着时不渲染任何东西', () => {
    const { container } = render(
      <AutomationReportDrawer report={null} onClose={vi.fn()} onOpenPage={vi.fn()} />,
    )
    expect(container.innerHTML).toBe('')
  })

  it('展开：标题带机器名与日期，正文带结论与计数摘要', () => {
    renderDrawer(splitReport())

    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(screen.getByText('扫描件拆分 · 今天')).toBeTruthy()
    expect(screen.getByText(/拆出 2 份材料/)).toBeTruthy()
    expect(screen.getByText('2 份材料 · 10 页')).toBeTruthy()
  })

  it('列出一份材料一行，各带一个下载按钮', () => {
    renderDrawer(splitReport())

    expect(screen.getByText('诉讼_仲裁_案件专项代理合同（p1-7）')).toBeTruthy()
    expect(screen.getByRole('button', { name: '下载 诉讼_仲裁_案件专项代理合同（p1-7）' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '下载 民事诉讼风险告知书（p8-10）' })).toBeTruthy()
  })

  it('点下载：先按纯路径换票，再下载换票后的 URL', async () => {
    renderDrawer(splitReport())

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '下载 诉讼_仲裁_案件专项代理合同（p1-7）' }))
    })

    await waitFor(() => expect(dlMock.downloadUrl).toHaveBeenCalledWith(`${PDF_HREF}?ticket=tk`))
    expect(dlMock.withDownloadTicket).toHaveBeenCalledWith(PDF_HREF)
  })

  it('换票失败（原样返回 url）：报人话，且不触发下载', async () => {
    dlMock.withDownloadTicket.mockImplementation(async (url: string) => url)
    renderDrawer(splitReport())

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '下载 民事诉讼风险告知书（p8-10）' }))
    })

    await waitFor(() => expect(toastMock.error).toHaveBeenCalled())
    expect(dlMock.downloadUrl).not.toHaveBeenCalled()
  })

  it('下载中再点：不重复换票（票据一次性）', async () => {
    let release: (value: string) => void = () => {}
    dlMock.withDownloadTicket.mockImplementation(
      () => new Promise<string>((resolve) => (release = resolve)),
    )
    renderDrawer(splitReport())

    const button = screen.getByRole('button', { name: '下载 诉讼_仲裁_案件专项代理合同（p1-7）' })
    await act(async () => {
      fireEvent.click(button)
      fireEvent.click(button)
    })
    expect(dlMock.withDownloadTicket).toHaveBeenCalledTimes(1)
    await act(async () => {
      release(`${PDF_HREF}?ticket=tk`)
    })
  })

  it('路由条目：交给调用方跳转（下载条目不会走这条）', () => {
    const { onOpenPage } = renderDrawer(splitReport())

    fireEvent.click(screen.getByRole('button', { name: /打开拆分结果/ }))

    expect(onOpenPage).toHaveBeenCalledWith('/material-prep/77?stage=todo')
    expect(dlMock.downloadUrl).not.toHaveBeenCalled()
  })

  it('没有 kind 的老汇报：条目按路由跳转处理（兼容改造前写法）', () => {
    const { onOpenPage } = renderDrawer(
      splitReport({
        kind: 'oa_backfill',
        source_label: 'OA 案号回填',
        counts: {},
        items: [{ label: '查看项目', href: '/workbench/projects?oa=1' }],
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: /查看项目/ }))
    expect(onOpenPage).toHaveBeenCalledWith('/workbench/projects?oa=1')
  })
})
