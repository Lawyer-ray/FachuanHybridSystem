// @vitest-environment jsdom
/**
 * 小工具页 · 快递查询块测试（jsdom）。
 *
 * mock 边界：`../api/express`（listExpressSessions / listExpressTasks /
 * startExpressLoginTakeover / createExpressTask）、`@/lib/download-ticket` 的
 * `withDownloadTicket`、`@/features/browser-takeover` 的 BrowserTakeoverDialog。
 * 钉住：
 * 1. 承运商切换（顺丰/EMS）与登录态显示；
 * 2. 未登录点「扫码登录（远程接管）」→ 调 startExpressLoginTakeover('sf') → 弹窗出现；
 * 3. 输入单号点「查询」→ 调 createExpressTask(carrier, number) → 刷新任务列表；
 * 4. 任务列表渲染状态/承运商/单号/时间；success + result_url 时「查看结果 PDF」换票后打开；
 * 5. waiting_login 提示去扫码；列表加载失败显示 ErrorBlock。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { format } from 'date-fns'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listExpressSessions: vi.fn(),
  listExpressTasks: vi.fn(),
  startExpressLoginTakeover: vi.fn(),
  createExpressTask: vi.fn(),
}))
const takeoverMock = vi.hoisted(() => ({ dialog: vi.fn() }))
const dlMock = vi.hoisted(() => ({ withDownloadTicket: vi.fn() }))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }))

vi.mock('../api/express', () => ({
  listExpressSessions: apiMock.listExpressSessions,
  listExpressTasks: apiMock.listExpressTasks,
  startExpressLoginTakeover: apiMock.startExpressLoginTakeover,
  createExpressTask: apiMock.createExpressTask,
}))

vi.mock('@/lib/download-ticket', () => ({
  withDownloadTicket: dlMock.withDownloadTicket,
}))

vi.mock('@/features/browser-takeover', () => ({
  BrowserTakeoverDialog: (props: { open: boolean; url: string; sessionId?: string | null; onClose: () => void }) => {
    takeoverMock.dialog(props)
    return props.open ? (
      <div data-testid="takeover-dialog" data-session={props.sessionId ?? ''} data-url={props.url}>
        <button type="button" onClick={props.onClose}>
          关闭接管
        </button>
      </div>
    ) : null
  },
}))

vi.mock('sonner', () => ({ toast: toastMock }))

import { ExpressQueryBlock } from './ExpressQueryBlock'

const SESSIONS_LOGGED_OUT = [
  {
    carrier_type: 'sf',
    status: 'empty',
    status_display: '未登录',
    has_storage_state: false,
    last_login_at: null,
  },
  {
    carrier_type: 'ems',
    status: 'active',
    status_display: '已登录',
    has_storage_state: true,
    last_login_at: '2026-01-01T08:00:00+08:00',
  },
]

const TASKS = [
  {
    id: 101,
    task_id: 101,
    title: '顺丰-SF1569188465678',
    status: 'success',
    carrier_type: 'sf',
    tracking_number: 'SF1569188465678',
    result_pdf: 'express_query/results/101/abc_SF1569188465678.pdf',
    result_url: '/media/express_query/results/101/abc_SF1569188465678.pdf',
    error_message: '',
    created_at: '2026-01-02T09:30:00+08:00',
    updated_at: '2026-01-02T09:35:00+08:00',
  },
  {
    id: 102,
    task_id: 102,
    title: 'EMS-1313351023914',
    status: 'waiting_login',
    carrier_type: 'ems',
    tracking_number: '1313351023914',
    result_pdf: null,
    result_url: null,
    error_message: '请先扫码登录EMS',
    created_at: '2026-01-03T10:00:00+08:00',
    updated_at: '2026-01-03T10:00:00+08:00',
  },
]

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ExpressQueryBlock />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listExpressSessions.mockResolvedValue(SESSIONS_LOGGED_OUT)
  apiMock.listExpressTasks.mockResolvedValue(TASKS)
  apiMock.startExpressLoginTakeover.mockResolvedValue({
    session_id: 'sess-express-1',
    url: 'https://www.sf-express.com/',
    carrier_type: 'sf',
  })
  apiMock.createExpressTask.mockResolvedValue({
    id: 103,
    task_id: 103,
    title: '顺丰-SF1569188465678',
    status: 'querying',
    carrier_type: 'sf',
    tracking_number: 'SF1569188465678',
    result_pdf: null,
    result_url: null,
    error_message: '',
    created_at: '2026-01-04T10:00:00+08:00',
    updated_at: '2026-01-04T10:00:00+08:00',
  })
  dlMock.withDownloadTicket.mockImplementation(async (url: string) => `${url}?ticket=TK`)
  vi.spyOn(window, 'open').mockImplementation(() => null)
})

describe('ExpressQueryBlock 登录态与承运商切换', () => {
  it('默认顺丰显示未登录；切到 EMS 显示已登录', async () => {
    setup()
    expect(await screen.findByText('未登录')).toBeTruthy()
    fireEvent.click(screen.getByRole('tab', { name: 'EMS' }))
    expect(await screen.findByText('已登录')).toBeTruthy()
  })

  it('点「扫码登录（远程接管）」→ 调 startExpressLoginTakeover(sf) 并弹 BrowserTakeoverDialog', async () => {
    setup()
    await screen.findByText('未登录')
    fireEvent.click(screen.getByRole('button', { name: '扫码登录（远程接管）' }))

    await waitFor(() => expect(apiMock.startExpressLoginTakeover).toHaveBeenCalledWith('sf'))
    const dialog = await screen.findByTestId('takeover-dialog')
    expect(dialog.getAttribute('data-session')).toBe('sess-express-1')
    expect(dialog.getAttribute('data-url')).toBe('https://www.sf-express.com/')

    // 关闭弹窗后刷新 sessions
    fireEvent.click(screen.getByRole('button', { name: '关闭接管' }))
    await waitFor(() => expect(screen.queryByTestId('takeover-dialog')).toBeNull())
    await waitFor(() => expect(apiMock.listExpressSessions).toHaveBeenCalledTimes(2))
  })

  it('点扫码登录失败：显示后端可读文案', async () => {
    apiMock.startExpressLoginTakeover.mockRejectedValueOnce({ data: { message: '远程浏览器接管已关闭' } })
    setup()
    await screen.findByText('未登录')
    fireEvent.click(screen.getByRole('button', { name: '扫码登录（远程接管）' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toContain('远程浏览器接管已关闭')
  })
})

describe('ExpressQueryBlock 提交查询', () => {
  it('已登录承运商输入单号点查询 → 调 createExpressTask 并刷新列表', async () => {
    setup()
    // 切到 EMS（active + has_storage_state）
    fireEvent.click(screen.getByRole('tab', { name: 'EMS' }))
    await screen.findByText('已登录')

    fireEvent.change(screen.getByLabelText('运单号'), { target: { value: ' 1313351023914 ' } })
    fireEvent.click(screen.getByRole('button', { name: '查询' }))

    await waitFor(() => expect(apiMock.createExpressTask).toHaveBeenCalledWith('ems', '1313351023914'))
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    await waitFor(() => expect(apiMock.listExpressTasks).toHaveBeenCalledTimes(2))
  })

  it('未登录时点查询：提示去扫码，仍调后端（由后端 400 给可读文案）', async () => {
    apiMock.createExpressTask.mockRejectedValueOnce({ data: { message: '请先扫码登录顺丰' } })
    setup()
    await screen.findByText('未登录')

    fireEvent.change(screen.getByLabelText('运单号'), { target: { value: 'SF1569188465678' } })
    fireEvent.click(screen.getByRole('button', { name: '查询' }))

    expect(toastMock.warning).toHaveBeenCalledWith('请先点击「扫码登录（远程接管）」完成登录')
    await waitFor(() => expect(apiMock.createExpressTask).toHaveBeenCalledWith('sf', 'SF1569188465678'))
    expect((await screen.findByRole('alert')).textContent).toContain('请先扫码登录顺丰')
  })

  it('单号为空时查询按钮禁用', async () => {
    setup()
    await screen.findByText('未登录')
    const btn = screen.getByRole('button', { name: '查询' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('运单号'), { target: { value: 'SF1569188465678' } })
    expect(btn.disabled).toBe(false)
  })
})

describe('ExpressQueryBlock 任务列表', () => {
  it('渲染状态徽标 + 承运商 + 单号 + 时间；waiting_login 提示扫码', async () => {
    setup()
    expect(await screen.findByText('成功')).toBeTruthy()
    expect(screen.getByText('等待登录')).toBeTruthy()
    expect(screen.getByText('SF1569188465678')).toBeTruthy()
    expect(screen.getByText('1313351023914')).toBeTruthy()
    const fmt = (iso: string) => format(new Date(iso), 'yyyy-MM-dd HH:mm')
    expect(screen.getByText(fmt(TASKS[0]!.created_at))).toBeTruthy()
    expect(screen.getByText('请先扫码登录该承运商')).toBeTruthy()
    // 只有 success + result_url 那一行有「查看结果 PDF」
    expect(screen.getAllByRole('link', { name: '查看结果 PDF' })).toHaveLength(1)
  })

  it('点「查看结果 PDF」：换 60 秒一次性票据后新窗口打开', async () => {
    setup()
    const link = await screen.findByRole('link', { name: '查看结果 PDF' })
    expect(link.getAttribute('href')).toBe('/media/express_query/results/101/abc_SF1569188465678.pdf')
    fireEvent.click(link)

    await waitFor(() =>
      expect(dlMock.withDownloadTicket).toHaveBeenCalledWith('/media/express_query/results/101/abc_SF1569188465678.pdf'),
    )
    await waitFor(() =>
      expect(window.open).toHaveBeenCalledWith(
        '/media/express_query/results/101/abc_SF1569188465678.pdf?ticket=TK',
        '_blank',
        'noopener,noreferrer',
      ),
    )
  })

  it('没有任务时给空态文案', async () => {
    apiMock.listExpressTasks.mockResolvedValue([])
    setup()
    expect(await screen.findByText('暂无快递查询任务')).toBeTruthy()
  })

  it('列表加载失败：显示 ErrorBlock 并可重试', async () => {
    apiMock.listExpressTasks.mockRejectedValueOnce(new Error('服务暂不可用'))
    setup()
    expect(await screen.findByText('服务暂不可用')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    await waitFor(() => expect(apiMock.listExpressTasks).toHaveBeenCalledTimes(2))
  })

  it('有 querying 任务时 5s 后重新拉取列表（轮询）', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      apiMock.listExpressTasks.mockResolvedValue([
        { ...TASKS[0]!, id: 104, status: 'querying', result_url: null, result_pdf: null },
      ])
      setup()
      await screen.findByText('查询中')
      await waitFor(() => expect(apiMock.listExpressTasks).toHaveBeenCalledTimes(1))
      await vi.advanceTimersByTimeAsync(5_000)
      await waitFor(() => expect(apiMock.listExpressTasks).toHaveBeenCalledTimes(2))
    } finally {
      vi.useRealTimers()
    }
  })
})
