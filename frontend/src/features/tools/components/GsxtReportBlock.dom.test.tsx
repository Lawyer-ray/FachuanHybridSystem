// @vitest-environment jsdom
/**
 * 小工具页 · 企业信用报告（GSXT）块测试（jsdom）。
 *
 * mock 边界：`../api/gsxt`（submitGsxtReport / listGsxtReports）与 `@/features/party`
 * 的 `listParties`，`@/lib/download-ticket` 的 `withDownloadTicket`。钉住：
 * 1. 搜当事人 → 选中后才拉列表（enabled 语义），每行渲染 status_display + 时间，
 *    有报告时「查看报告」链接存在、点击时换票后新窗口打开；
 * 2. 点「获取企业信用报告」→ 调 startGsxtTakeover（client_id 正确）→ 弹窗 BrowserTakeoverDialog 出现 + toast；
 * 3. 启动接管 400（GSXT_CREDENTIAL_MISSING）→ 页面展示后端 message；
 * 4. 非 legal（自然人 / 非法人组织）→ 按钮禁用 + 提示文案；
 * 5. 列表加载失败 → ErrorBlock 可见且可重试。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { format } from 'date-fns'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listParties: vi.fn(),
  listGsxtReports: vi.fn(),
  startGsxtTakeover: vi.fn(),
}))
const takeoverMock = vi.hoisted(() => ({ dialog: vi.fn() }))
const dlMock = vi.hoisted(() => ({ withDownloadTicket: vi.fn() }))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }))

vi.mock('@/features/party', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    listParties: apiMock.listParties,
  }
})

vi.mock('../api/gsxt', () => ({
  listGsxtReports: apiMock.listGsxtReports,
  startGsxtTakeover: apiMock.startGsxtTakeover,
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

import { GsxtReportBlock } from './GsxtReportBlock'

const LEGAL_PAGE = {
  items: [
    {
      id: 11,
      name: '某甲公司',
      phone: '13800138000', // privacy-allow
      client_type: 'legal',
      is_our_client: true,
      id_number: null,
      case_count: 0,
      contract_count: 0,
      identity_doc_status: 'none',
      duplicate_group: null,
      updated_at: '2026-01-01T00:00:00Z',
    },
  ],
  total: 1,
  page: 1,
  page_size: 50,
  facets: { total: 1, ours: 1, theirs: 0, with_cases: 0, duplicates: 0 },
}

const NATURAL_PAGE = {
  ...LEGAL_PAGE,
  items: [{ ...LEGAL_PAGE.items[0]!, id: 12, name: '张某', client_type: 'natural' }],
}

const TASKS = [
  {
    id: 101,
    status: 'success',
    status_display: '成功',
    created_at: '2026-01-02T09:30:00+08:00',
    updated_at: '2026-01-02T09:35:00+08:00',
    has_report: true,
    report_url: '/media/gsxt_reports/2026/01/report-a.pdf',
  },
  {
    id: 102,
    status: 'waiting_captcha',
    status_display: '等待验证码',
    created_at: '2026-01-03T10:00:00+08:00',
    updated_at: '2026-01-03T10:00:00+08:00',
    has_report: false,
    report_url: null,
  },
]

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <GsxtReportBlock />
    </QueryClientProvider>,
  )
}

async function pickParty(name = /某甲公司/) {
  fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '某' } })
  fireEvent.click(await screen.findByRole('button', { name }, { timeout: 1500 }))
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listParties.mockResolvedValue(LEGAL_PAGE)
  apiMock.listGsxtReports.mockResolvedValue(TASKS)
  apiMock.startGsxtTakeover.mockResolvedValue({
    task_id: 103,
    session_id: 'sess-gsxt-1',
    status: 'running',
    url: 'https://shiming.gsxt.gov.cn/socialuser-use-rllogin.html',
  })
  dlMock.withDownloadTicket.mockImplementation(async (url: string) => `${url}?ticket=TK`)
  vi.spyOn(window, 'open').mockImplementation(() => null)
})

describe('GsxtReportBlock 选人与任务列表', () => {
  it('未选当事人时不拉列表；选中后拉该当事人的最近任务并渲染状态、时间与报告链接', async () => {
    setup()
    expect(apiMock.listGsxtReports).not.toHaveBeenCalled()
    expect(screen.getByText(/先搜索并选中一位法人当事人/)).toBeTruthy()

    await pickParty()

    await waitFor(() => expect(apiMock.listGsxtReports).toHaveBeenCalledWith(11))
    expect(await screen.findByText('成功')).toBeTruthy()
    expect(screen.getByText('等待验证码')).toBeTruthy()
    // 时间按本地时区格式化（date-fns format），CI 的 UTC runner 与本地 +08 渲染不同，
    // 期望值按同一口径从 ISO 现算，避免把运行机器时区钉进断言。
    const fmt = (iso: string) => format(new Date(iso), 'yyyy-MM-dd HH:mm')
    expect(screen.getByText(fmt(TASKS[0]!.created_at))).toBeTruthy()
    expect(screen.getByText(fmt(TASKS[1]!.created_at))).toBeTruthy()

    const link = screen.getByRole('link', { name: '查看报告' })
    expect(link.getAttribute('href')).toBe('/media/gsxt_reports/2026/01/report-a.pdf')
    expect(link.getAttribute('target')).toBe('_blank')
    // 只有 has_report+report_url 的那一行有链接
    expect(screen.getAllByRole('link', { name: '查看报告' })).toHaveLength(1)
  })

  it('点「查看报告」：换 60 秒一次性票据后新窗口打开（不直接导航未鉴权 href）', async () => {
    setup()
    await pickParty()
    const link = await screen.findByRole('link', { name: '查看报告' })
    fireEvent.click(link)

    await waitFor(() =>
      expect(dlMock.withDownloadTicket).toHaveBeenCalledWith('/media/gsxt_reports/2026/01/report-a.pdf'),
    )
    await waitFor(() =>
      expect(window.open).toHaveBeenCalledWith(
        '/media/gsxt_reports/2026/01/report-a.pdf?ticket=TK',
        '_blank',
        'noopener,noreferrer',
      ),
    )
  })

  it('没有任务时给空态文案', async () => {
    apiMock.listGsxtReports.mockResolvedValue([])
    setup()
    await pickParty()
    expect(await screen.findByText('暂无企业信用报告任务')).toBeTruthy()
  })

  it('列表加载失败：显示 ErrorBlock 并可重试', async () => {
    apiMock.listGsxtReports.mockRejectedValueOnce(new Error('服务暂不可用'))
    setup()
    await pickParty()
    expect(await screen.findByText('服务暂不可用')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    await waitFor(() => expect(apiMock.listGsxtReports).toHaveBeenCalledTimes(2))
  })

  it('没有匹配当事人时给空态', async () => {
    apiMock.listParties.mockResolvedValue({ ...LEGAL_PAGE, items: [], total: 0 })
    setup()
    fireEvent.change(screen.getByLabelText('搜索当事人'), { target: { value: '查无此人' } })
    expect(await screen.findByText('没有匹配的当事人', {}, { timeout: 1500 })).toBeTruthy()
  })
})

describe('GsxtReportBlock 提交', () => {
  it('点「获取企业信用报告」→ 调 startGsxtTakeover → 弹窗出现（sessionId 透传）→ 刷新列表 + toast', async () => {
    setup()
    await pickParty()
    await waitFor(() => expect(apiMock.listGsxtReports).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByRole('button', { name: '获取企业信用报告' }))

    await waitFor(() => expect(apiMock.startGsxtTakeover).toHaveBeenCalledWith(11))
    const dialog = await screen.findByTestId('takeover-dialog')
    expect(dialog.getAttribute('data-session')).toBe('sess-gsxt-1')
    expect(dialog.getAttribute('data-url')).toBe('https://shiming.gsxt.gov.cn/socialuser-use-rllogin.html')
    await waitFor(() => expect(apiMock.listGsxtReports).toHaveBeenCalledTimes(2))
    await waitFor(() =>
      expect(toastMock.success).toHaveBeenCalledWith(expect.stringContaining('已打开远程接管')),
    )
    // 关闭弹窗 → 再刷新列表
    fireEvent.click(screen.getByRole('button', { name: '关闭接管' }))
    await waitFor(() => expect(apiMock.listGsxtReports).toHaveBeenCalledTimes(3))
    expect(screen.queryByTestId('takeover-dialog')).toBeNull()
  })

  it('启动接管 400（GSXT_CREDENTIAL_MISSING）：页面展示后端 message，不弹成功 toast', async () => {
    const err = Object.assign(new Error('Request failed with status code 400'), {
      data: {
        code: 'GSXT_CREDENTIAL_MISSING',
        message: '未找到国家企业信用信息公示系统账号，请先在账号密码管理中添加',
      },
    })
    apiMock.startGsxtTakeover.mockRejectedValue(err)
    setup()
    await pickParty()
    fireEvent.click(screen.getByRole('button', { name: '获取企业信用报告' }))

    expect(await screen.findByText('未找到国家企业信用信息公示系统账号，请先在账号密码管理中添加')).toBeTruthy()
    expect(toastMock.success).not.toHaveBeenCalled()
    expect(toastMock.error).toHaveBeenCalledWith(
      '未找到国家企业信用信息公示系统账号，请先在账号密码管理中添加',
    )
    expect(screen.queryByTestId('takeover-dialog')).toBeNull()
  })

  it('启动接管抛普通错误：errMessage 兜底文案', async () => {
    apiMock.startGsxtTakeover.mockRejectedValue(new Error('网络断了'))
    setup()
    await pickParty()
    fireEvent.click(screen.getByRole('button', { name: '获取企业信用报告' }))
    expect(await screen.findByText(/网络断了/)).toBeTruthy()
  })
})

describe('GsxtReportBlock 主体类型限制', () => {
  it('自然人当事人：按钮禁用 + 提示仅法人/非法人组织支持', async () => {
    apiMock.listParties.mockResolvedValue(NATURAL_PAGE)
    setup()
    await pickParty(/张某/)

    const btn = screen.getByRole('button', { name: '获取企业信用报告' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(screen.getByText('仅法人/非法人组织当事人支持获取企业信用报告')).toBeTruthy()

    fireEvent.click(btn)
    expect(apiMock.startGsxtTakeover).not.toHaveBeenCalled()
  })

  it('法人当事人：按钮可用且无禁用提示', async () => {
    setup()
    await pickParty()
    const btn = screen.getByRole('button', { name: '获取企业信用报告' }) as HTMLButtonElement
    expect(btn.disabled).toBe(false)
    expect(screen.queryByText('仅法人/非法人组织当事人支持获取企业信用报告')).toBeNull()
  })
})
