// @vitest-environment jsdom
/**
 * CourtSmsFlowDialog 的**演示闸门 / 客户材料通道 / 入库明细 / 记一笔旁线**（jsdom）。
 *
 * 为什么这些断言值得存在（每一条都对应一次现场翻车或一条不许破的口径）：
 * - 演示闸门（`demoPrelude` / `demoHold`）：演示栈上要先演「短信到手机 → 转发服务器 →
 *   五段解析」，演完只在**真实链路成功**时才交出真实成功态。2026-12-05 现场就栽在这：
 *   预填案号没对齐种子案件，动画演完屏幕上紧接着又播一遍原生步进器，最后停在
 *   「未匹配到案件」的表单上。所以这里钉住「演之前标题不许说处理完成」「演完但真实没成功
 *   就停在动画终帧」「演的过程中真实操作（重试/停止删除/打包下载）一律不上台」；
 * - 客户材料通道（`source='material'`）：同一套后端链路，但文案与阶段表都要按「材料」
 *   说。说成「法院短信」会让客户转来的 pdf 看起来像法院发的；
 * - 入库明细：被跳过的文件（.heic / 录屏）必须在弹窗里点名，否则用户以为全都进了处理，
 *   归档时才发现少了东西；
 * - 记一笔旁线：律师点「确认日期」保存后要刷新日历并同步已确认条数；但弹窗已经不在成功态
 *   时不许再拿旧 smsId 去打一次状态接口。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  courtSmsDownloadAllUrl: vi.fn(() => '/api/v1/court-sms/9/download-all'),
  courtSmsDocDownloadUrl: vi.fn((smsId: number, i: number) => `/api/v1/court-sms/${smsId}/docs/${i}`),
  triggerDownload: vi.fn(),
}))
vi.mock('../../../api', () => ({ ...apiMock, calendarKeys: { all: ['home', 'calendar'] } }))

const copyMock = vi.hoisted(() => ({ copyAllDocFiles: vi.fn(), copyDocFile: vi.fn() }))
vi.mock('./copy-files', () => copyMock)

/** 记一笔旁线的状态行（后端 SourceTasksOut.tasks 的前端投影，只列本文件断言用到的字段） */
interface CaptureStatusRow {
  task_id: number
  document_name: string
  status: string
  pending_count?: number
  confirmed_count?: number
}

const drMock = vi.hoisted(() => ({
  preloadRecognizeDialog: vi.fn(),
  searchCasesForBinding: vi.fn(async () => []),
  captureCourtSmsDates: vi.fn(async () => ({ items: [] })),
  getCourtSmsCaptureStatus: vi.fn<() => Promise<{ tasks: CaptureStatusRow[] }>>(async () => ({ tasks: [] })),
}))
vi.mock('@/features/document-recognition', () => ({
  preloadRecognizeDialog: drMock.preloadRecognizeDialog,
  searchCasesForBinding: drMock.searchCasesForBinding,
  captureCourtSmsDates: drMock.captureCourtSmsDates,
  getCourtSmsCaptureStatus: drMock.getCourtSmsCaptureStatus,
  RecognizeDialogLazy: ({
    open,
    onSaved,
    onClose,
  }: {
    open: boolean
    onSaved: () => void
    onClose: () => void
  }) =>
    open ? (
      <div>
        日期确认弹窗
        <button type="button" onClick={onSaved}>
          保存日期
        </button>
        <button type="button" onClick={onClose}>
          关掉确认
        </button>
      </div>
    ) : null,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import type { CourtSmsDetail } from '../../../api'
import type { UseCourtSmsResult } from './types'
import { CourtSmsFlowDialog } from './CourtSmsFlowDialog'

function detail(over: Partial<CourtSmsDetail> = {}): CourtSmsDetail {
  return {
    id: 9,
    content: '短信内容',
    sms_type: null,
    download_links: [],
    case_numbers: [],
    party_names: [],
    status: 'processing',
    error_message: null,
    retry_count: 0,
    download_task_status: null,
    download_task_error: null,
    case: null,
    documents: [],
    notification_results: null,
    ...over,
  } as CourtSmsDetail
}

function flow(over: Partial<UseCourtSmsResult> = {}): UseCourtSmsResult {
  return {
    phase: 'processing',
    outcome: null,
    smsId: 9,
    detail: detail(),
    stage: 1,
    submitError: null,
    actionBusy: false,
    source: 'sms',
    intake: null,
    submit: vi.fn(),
    openExisting: vi.fn(),
    assignCase: vi.fn(),
    retry: vi.fn(),
    resume: vi.fn(),
    abortAndRemove: vi.fn(),
    refresh: vi.fn(),
    reset: vi.fn(),
    ...over,
  } as UseCourtSmsResult
}

function renderDialog(props: Partial<Parameters<typeof CourtSmsFlowDialog>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrap = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  const onOpenChange = vi.fn()
  const ui = render(<CourtSmsFlowDialog open flow={flow()} onOpenChange={onOpenChange} {...props} />, { wrapper: wrap })
  return { ...ui, onOpenChange }
}

/** 演示栈判据是 sessionStorage 里的 `fachuan.demo`（见 features/demo/console/demo-mode.ts） */
function enableDemoStack() {
  window.sessionStorage.setItem('fachuan.demo', 'step')
}

beforeEach(() => {
  vi.clearAllMocks()
  window.sessionStorage.clear()
  window.localStorage.clear()
  drMock.captureCourtSmsDates.mockResolvedValue({ items: [] })
  drMock.getCourtSmsCaptureStatus.mockResolvedValue({ tasks: [] })
})

afterEach(() => {
  window.sessionStorage.clear()
  window.localStorage.clear()
})

describe('CourtSmsFlowDialog：处理中缺少详情', () => {
  it('详情还没到时文案说「正在排队解析」，不渲染错误提示条', () => {
    renderDialog({ flow: flow({ phase: 'processing', detail: null }) })

    expect(screen.getByText('正在处理法院短信…')).toBeTruthy()
    expect(screen.getByText('已提交，正在排队解析')).toBeTruthy()
    expect(document.body.textContent).not.toContain('文书下载失败')
  })

  it('下载失败但后端没给原因时写「未知原因」（不许留一个空的冒号）', () => {
    renderDialog({
      flow: flow({ detail: detail({ status: 'download_failed', error_message: null, retry_count: 0 }) }),
    })

    expect(document.body.textContent).toContain('文书下载失败：未知原因。')
    // 重试次数按 retry_count+1 显示，且封顶 3
    expect(document.body.textContent).toContain('第 1/3 次')
  })
})

describe('CourtSmsFlowDialog：客户材料通道的文案', () => {
  it('处理中按「材料」说，不当成法院短信', () => {
    renderDialog({ flow: flow({ phase: 'processing', detail: null, source: 'material' }) })

    expect(screen.getByText('客户材料归档')).toBeTruthy()
    expect(screen.getByText('正在处理案件材料…')).toBeTruthy()
    expect(screen.getByText('材料已入库，正在提取案号与当事人')).toBeTruthy()
  })

  it('材料提交失败时的标题是「材料提交失败」', () => {
    renderDialog({
      flow: flow({ phase: 'done', outcome: 'failed', smsId: null, detail: null, submitError: '文件过大', source: 'material' }),
    })

    expect(screen.getByText('材料提交失败')).toBeTruthy()
    expect(document.body.textContent).toContain('文件过大')
  })

  it('材料通道处理完成的说明是「材料已处理完成」（没有下载与短信）', () => {
    renderDialog({
      flow: flow({ phase: 'done', outcome: 'completed', detail: detail({ status: 'completed' }), source: 'material' }),
    })

    expect(screen.getByText('材料已处理完成')).toBeTruthy()
  })

  it('材料通道匹配不到案件时说明归属怎么定', () => {
    renderDialog({
      flow: flow({ phase: 'done', outcome: 'manual', detail: detail({ status: 'pending_manual' }), source: 'material' }),
    })

    expect(screen.getByText('未匹配到案件，需要人工分配')).toBeTruthy()
    expect(
      screen.getByText('材料已解析，但无法确定所属案件——从在办案件中选择一个继续完成归档'),
    ).toBeTruthy()
  })

  it('材料通道超时说明「材料识别可能较慢」', () => {
    renderDialog({ flow: flow({ phase: 'timeout', detail: detail({ status: 'processing' }), source: 'material' }) })

    expect(screen.getByText('材料识别可能较慢；可继续等待，或停止并删除任务后重新提交')).toBeTruthy()
  })
})

describe('CourtSmsFlowDialog：入库明细', () => {
  it('被跳过的文件点名说明原因（否则归档时才发现少了东西）', () => {
    renderDialog({
      flow: flow({
        phase: 'processing',
        source: 'material',
        intake: {
          saved: ['判决书.pdf', '裁定书.pdf'],
          skipped: [
            { name: '录屏.mp4', reason: '格式不支持' },
            { name: '导出.heic', reason: '超过 50MB' },
          ],
        },
      }),
    })

    expect(document.body.textContent).toContain('已入库 2 件材料')
    expect(document.body.textContent).toContain('跳过 2 件')
    expect(document.body.textContent).toContain('录屏.mp4（格式不支持）')
    expect(document.body.textContent).toContain('导出.heic（超过 50MB）')
  })

  it('入库明细两头都空时不占地方（后端报空的 intake 不该挤出空白框）', () => {
    renderDialog({
      flow: flow({ phase: 'processing', source: 'material', intake: { saved: [], skipped: [] } }),
    })

    expect(document.body.textContent).not.toContain('已入库')
  })

  it('全部入库时不出现「跳过」字样', () => {
    renderDialog({
      flow: flow({ phase: 'processing', source: 'material', intake: { saved: ['判决书.pdf'], skipped: [] } }),
    })

    expect(document.body.textContent).toContain('已入库 1 件材料')
    expect(document.body.textContent).not.toContain('跳过')
  })
})

describe('CourtSmsFlowDialog：人工分配区的案号线索', () => {
  it('短信里解析到案号与当事人时都显示（律师据此选案子）', () => {
    renderDialog({
      flow: flow({
        phase: 'done',
        outcome: 'manual',
        detail: detail({
          status: 'pending_manual',
          case_numbers: ['（2026）粤0112民初10427号'],  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
          party_names: ['恒晟五金', '雅居家具'],
        }),
      }),
    })

    expect(screen.getByText('（2026）粤0112民初10427号')).toBeTruthy()  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    expect(document.body.textContent).toContain('（当事人：恒晟五金、雅居家具）')
  })

  it('只解析到案号时不显示当事人括号', () => {
    renderDialog({
      flow: flow({
        phase: 'done',
        outcome: 'manual',
        detail: detail({ status: 'pending_manual', case_numbers: ['（2026）粤0112民初10427号'], party_names: [] }),  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
      }),
    })

    expect(screen.getByText('（2026）粤0112民初10427号')).toBeTruthy()  // privacy-allow：测试夹具（虚构数据，非真实当事人/案号/电话）
    expect(document.body.textContent).not.toContain('当事人：')
  })

  it('一个案号都没解析到时不出这一块', () => {
    renderDialog({
      flow: flow({ phase: 'done', outcome: 'manual', detail: detail({ status: 'pending_manual', case_numbers: [] }) }),
    })

    expect(document.body.textContent).not.toContain('短信中解析到案号')
  })

  it('终态已到但详情还没拉回来：只给标题与重试入口，不渲染选择器', () => {
    const retry = vi.fn(async () => {})
    renderDialog({ flow: flow({ phase: 'done', outcome: 'manual', detail: null, smsId: 9, retry }) })

    expect(screen.getByText('未匹配到案件，需要人工分配')).toBeTruthy()
    expect(screen.queryByPlaceholderText('搜索案号 / 案件名 / 当事人')).toBeNull()
    expect(screen.getByText('重新自动匹配')).toBeTruthy()
  })
})

describe('CourtSmsFlowDialog：演示栈的闸门', () => {
  it('演之前标题不许说「处理完成」，下方是短信链路动画', () => {
    enableDemoStack()
    renderDialog({ flow: flow({ phase: 'processing', detail: detail({ status: 'processing', content: '法院短信原文' }) }) })

    expect(screen.getByText('收法院短信')).toBeTruthy()
    expect(screen.getByText('正在处理法院短信…')).toBeTruthy()
    expect(screen.getByText('短信已自动转发，服务器正在解析与归位')).toBeTruthy()
    // 动画在演：屏幕上不许出现真实链路的操作
    expect(screen.getByLabelText('短信通知链路演示')).toBeTruthy()
    expect(screen.queryByText('停止并删除')).toBeNull()
  })

  it('演完但真实链路没成功时停在动画终帧，标题跟上演的终态', () => {
    enableDemoStack()
    renderDialog({ flow: flow({ phase: 'processing', detail: detail({ status: 'processing' }) }) })

    fireEvent.click(screen.getByLabelText('短信通知链路演示'))

    // 标题跟上演的终态（「处理完成」在动画里也有一处，按标题元素的 title 属性定位）
    expect(document.querySelector('[title="处理完成"]')).toBeTruthy()
    expect(screen.getByText('机器人已把文书按案件规范重命名并归档到案件日志')).toBeTruthy()
    // 真实那条「还在跑」的步进器与操作都不能上台
    expect(screen.queryByText('停止并删除')).toBeNull()
    expect(document.body.textContent).not.toContain('正在处理法院短信')
  })

  it('没有短信原文时先显示「正在接收并读取这条短信…」', () => {
    enableDemoStack()
    renderDialog({ flow: flow({ phase: 'processing', detail: detail({ status: 'processing', content: undefined }) }) })

    expect(screen.getByText('正在接收并读取这条短信…')).toBeTruthy()
    expect(screen.queryByLabelText('短信通知链路演示')).toBeNull()
  })

  it('材料通道的演示定格文案是「机器人已把材料按案件规范重命名并归档」', () => {
    enableDemoStack()
    renderDialog({ flow: flow({ phase: 'processing', source: 'material', detail: detail({ status: 'processing' }) }) })

    fireEvent.click(screen.getByLabelText('短信通知链路演示'))

    expect(screen.getByText('机器人已把材料按案件规范重命名并归档')).toBeTruthy()
    expect(screen.getByText('客户材料归档')).toBeTruthy()
  })

  it('真实链路成功了演完就交出真实成功态（预置记录不能只停在动画上）', () => {
    enableDemoStack()
    renderDialog({
      flow: flow({
        phase: 'done',
        outcome: 'completed',
        detail: detail({
          status: 'completed',
          documents: [
            { id: 1, name: 'a.pdf', source: 'sms', download_url: null },
            { id: 2, name: 'b.pdf', source: 'sms', download_url: null },
          ],
          case: { id: 1, name: '张三诉李四' } as never,
        }),
      }),
    })

    // 演之前：真实成功结果还不上台
    expect(screen.getByLabelText('短信通知链路演示')).toBeTruthy()
    expect(document.body.textContent).not.toContain('已下载文书')

    fireEvent.click(screen.getByLabelText('短信通知链路演示'))

    expect(document.querySelector('[title="处理完成"]')).toBeTruthy()
    expect(document.body.textContent).toContain('已下载文书 2 件')
    expect(screen.getByText('打包下载 2 件')).toBeTruthy()
  })

  it('提交就被后端打回时不上演示动画，直接说清失败原因', () => {
    enableDemoStack()
    renderDialog({
      flow: flow({ phase: 'done', outcome: 'failed', smsId: null, detail: null, submitError: '短信内容为空' }),
    })

    expect(screen.getByText('短信提交失败')).toBeTruthy()
    expect(document.body.textContent).toContain('短信内容为空')
    expect(screen.queryByText('正在接收并读取这条短信…')).toBeNull()
    expect(screen.queryByLabelText('短信通知链路演示')).toBeNull()
  })
})

describe('CourtSmsFlowDialog：全部复制的守卫', () => {
  it('smsId 是脏值（0）时不发复制请求（全空列表复制会打到后端）', () => {
    renderDialog({
      flow: flow({
        phase: 'done',
        outcome: 'completed',
        smsId: 0,
        detail: detail({ status: 'completed', documents: [{ id: 1, name: 'a.pdf', source: 'sms', download_url: null }] }),
      }),
    })

    fireEvent.click(screen.getByText('全部复制'))

    expect(copyMock.copyAllDocFiles).not.toHaveBeenCalled()
  })
})

describe('CourtSmsFlowDialog：记一笔旁线', () => {
  it('点「确认日期」打开确认弹窗，保存后刷新日历与已确认条数', async () => {
    drMock.getCourtSmsCaptureStatus.mockResolvedValue({
      tasks: [{ task_id: 11, document_name: '裁定书.pdf', status: 'success', pending_count: 2, confirmed_count: 0 }],
    })
    renderDialog({ flow: flow({ phase: 'done', outcome: 'completed', detail: detail({ status: 'completed' }) }) })

    expect(await screen.findByText('待确认 2 条日期')).toBeTruthy()
    const callsBefore = drMock.getCourtSmsCaptureStatus.mock.calls.length

    fireEvent.click(screen.getByText('确认日期'))
    expect(screen.getByText('日期确认弹窗')).toBeTruthy()

    fireEvent.click(screen.getByText('保存日期'))

    await waitFor(() => expect(drMock.getCourtSmsCaptureStatus.mock.calls.length).toBeGreaterThan(callsBefore))
    // 关掉确认弹窗不报错
    fireEvent.click(screen.getByText('关掉确认'))
    expect(screen.queryByText('日期确认弹窗')).toBeNull()
  })

  it('弹窗已不在成功态时保存，不再拿旧 smsId 去打状态接口', async () => {
    drMock.getCourtSmsCaptureStatus.mockResolvedValue({
      tasks: [{ task_id: 11, document_name: '裁定书.pdf', status: 'success', pending_count: 2, confirmed_count: 0 }],
    })
    const { rerender, onOpenChange } = renderDialog({
      flow: flow({ phase: 'done', outcome: 'completed', detail: detail({ status: 'completed' }) }),
    })
    expect(await screen.findByText('待确认 2 条日期')).toBeTruthy()
    fireEvent.click(screen.getByText('确认日期'))

    // 切回处理中：captureSmsId 变成 null
    rerender(
      <CourtSmsFlowDialog
        open
        flow={flow({ phase: 'processing', detail: detail({ status: 'processing' }) })}
        onOpenChange={onOpenChange}
      />,
    )
    const callsBefore = drMock.getCourtSmsCaptureStatus.mock.calls.length

    fireEvent.click(screen.getByText('保存日期'))

    await new Promise((r) => setTimeout(r, 20))
    expect(drMock.getCourtSmsCaptureStatus.mock.calls.length).toBe(callsBefore)
  })
})
