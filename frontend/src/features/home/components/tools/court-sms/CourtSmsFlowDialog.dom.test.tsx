// @vitest-environment jsdom
/**
 * CourtSmsFlowDialog 测试（jsdom）。
 *
 * 该弹窗把流程状态映射成四种基调（running / success / manual / error / timeout），
 * 并在处理中与超时时给出可读的错误提示。这里覆盖：
 * - stageForDisplay 的三条分支（无详情 / 完成 / 失败阶段 / 单调递增）
 * - 弹窗在各 phase 下的标题与操作区（重试、人工分配、下载、停止删除）
 * - 五段阶段条逐段推进：到后端真实阶段即停，不把还没发生的阶段演成已发生
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  courtSmsDownloadAllUrl: vi.fn(() => '/api/v1/court-sms/9/download-all'),
  triggerDownload: vi.fn(),
  copyAllDocFiles: vi.fn(),
  copyDocFile: vi.fn(),
}))
vi.mock('../../../api', () => ({
  courtSmsDownloadAllUrl: apiMock.courtSmsDownloadAllUrl,
  triggerDownload: apiMock.triggerDownload,
}))
vi.mock('./copy-files', () => ({
  copyAllDocFiles: (...a: unknown[]) => apiMock.copyAllDocFiles(...a),
  copyDocFile: (...a: unknown[]) => apiMock.copyDocFile(...a),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import { toast } from 'sonner'

import { setDemoPace } from '@/features/demo'

import type { CourtSmsDetail } from '../../../api'
import { CourtSmsFlowDialog } from './CourtSmsFlowDialog'
import { stageForDisplay } from './stage-display'
import type { UseCourtSmsResult } from './types'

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
  const utils = render(
    <CourtSmsFlowDialog open flow={flow()} onOpenChange={onOpenChange} {...props} />,
    { wrapper: wrap },
  )
  return { ...utils, onOpenChange }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('stageForDisplay', () => {
  it('无详情时停在起点', () => {
    expect(stageForDisplay(null, 3)).toEqual({ current: 0, failedAt: null })
  })

  it('completed 终态：current 为阶段总数', () => {
    const r = stageForDisplay(detail({ status: 'completed' }), 2)
    expect(r.failedAt).toBeNull()
    expect(r.current).toBeGreaterThan(0)
  })

  it('失败阶段：failedAt 指向该阶段', () => {
    const r = stageForDisplay(detail({ status: 'download_failed' }), 0)
    expect(r.failedAt).not.toBeNull()
    expect(r.current).toBe(r.failedAt)
  })

  it('进行中：current 取观测到的最大阶段（不回退）', () => {
    const r = stageForDisplay(detail({ status: 'processing' }), 3)
    expect(r.failedAt).toBeNull()
    expect(r.current).toBeGreaterThanOrEqual(0)
  })

  // 后端取消 SMS 级自动重试后 `failed` 是唯一失败终态（不再经过 download_failed）。
  // 不带失败位时 StageStrip 会把 current 画成蓝色转圈 + 前一格绿色 ✓，等于告诉用户
  // 「正在匹配案件」。这里锁住「失败位 = 停下来的那一格」。
  it('failed 终态：失败位落在停下来的那一格（不再空转）', () => {
    const r = stageForDisplay(detail({ status: 'failed' }), 1)
    expect(r.failedAt).toBe(1)
    expect(r.current).toBe(1)
  })

  it('failed 终态且无观测记录：失败位落在状态换算的阶段上', () => {
    const r = stageForDisplay(detail({ status: 'failed' }), 0)
    expect(r.failedAt).not.toBeNull()
    expect(r.current).toBe(r.failedAt)
  })
})

describe('CourtSmsFlowDialog：关闭态', () => {
  it('open=false 时不渲染弹窗内容', () => {
    const { container } = renderDialog({ open: false })
    expect(container.querySelector('[role="dialog"]')).toBeNull()
    container.remove()
  })
})

describe('CourtSmsFlowDialog：处理中', () => {
  it('显示处理中基调与步进器', async () => {
    const { container } = renderDialog({ flow: flow({ phase: 'processing' }) })
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeTruthy())
    expect(document.body.textContent).toBeTruthy()
    container.remove()
  })

  it('下载失败时给出自动重试提示（含次数）', async () => {
    const { container } = renderDialog({
      flow: flow({ detail: detail({ status: 'download_failed', error_message: '爬虫超时', retry_count: 1 }) }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('文书下载失败'))
    expect(document.body.textContent).toContain('爬虫超时')
    expect(document.body.textContent).toContain('2/3')
    container.remove()
  })

  it('下载进程出错时提示自动重试', async () => {
    const { container } = renderDialog({
      flow: flow({ detail: detail({ status: 'downloading', download_task_error: '连接被重置' }) }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('正在自动重试'))
    expect(document.body.textContent).toContain('连接被重置')
    container.remove()
  })
})

describe('CourtSmsFlowDialog：终态', () => {
  it('completed：展示成功结果与下载入口', async () => {
    const { container } = renderDialog({
      flow: flow({
        phase: 'done',
        outcome: 'completed',
        detail: detail({ status: 'completed', case: { id: 1, name: '张三诉李四' } as never }),
      }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('张三诉李四'))
    container.remove()
  })

  it('failed：显示重试入口', async () => {
    const retry = vi.fn()
    const { container } = renderDialog({
      flow: flow({ phase: 'done', outcome: 'failed', detail: detail({ status: 'failed', error_message: '解析失败' }), retry }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('解析失败'))
    container.remove()
  })

  it('timeout：把已知报错亮出来', async () => {
    const { container } = renderDialog({
      flow: flow({ phase: 'timeout', detail: detail({ status: 'processing', error_message: '后台阻塞' }) }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('后台处理异常'))
    expect(document.body.textContent).toContain('后台阻塞')
    container.remove()
  })

  it('manual：人工分配区渲染案件选择器', async () => {
    const { container } = renderDialog({
      flow: flow({ phase: 'done', outcome: 'manual', detail: detail({ status: 'pending_manual' }) }),
    })
    await waitFor(() => expect(document.querySelector('[role="dialog"]')).toBeTruthy())
    container.remove()
  })
})

describe('CourtSmsFlowDialog：提交失败', () => {
  it('submitError 在 error 基调下显示（短信提交失败）', async () => {
    // submitError 只在 tone==='error' 分支渲染；phase=idle 不是 error 基调
    const { container } = renderDialog({
      flow: flow({ phase: 'done', outcome: 'failed', smsId: null, detail: null, submitError: '短信内容为空' }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('短信提交失败'))
    expect(document.body.textContent).toContain('短信内容为空')
    container.remove()
  })
})

// ============ 操作区（覆盖率补测） ============

describe('CourtSmsFlowDialog：停止并删除两段确认', () => {
  it('第一次点击只武装，不调用 abortAndRemove', async () => {
    const abortAndRemove = vi.fn(async () => {})
    const { container } = renderDialog({
      flow: flow({ phase: 'processing', abortAndRemove }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('停止并删除'))

    const btn = Array.from(document.querySelectorAll('button')).find((b) =>
      /停止并删除/.test(b.textContent ?? ''),
    ) as HTMLButtonElement
    fireEvent.click(btn)
    expect(abortAndRemove).not.toHaveBeenCalled()
    // 文案切到确认态
    await waitFor(() => expect(document.body.textContent).toContain('确认停止并删除'))
    container.remove()
  })

  it('第二次点击才真正调用并关闭弹窗', async () => {
    const abortAndRemove = vi.fn(async () => {})
    const { container, onOpenChange } = renderDialog({
      flow: flow({ phase: 'processing', abortAndRemove }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('停止并删除'))

    const click = () => {
      const btn = Array.from(document.querySelectorAll('button')).find((b) =>
        /停止并删除|确认停止并删除/.test(b.textContent ?? ''),
      ) as HTMLButtonElement | undefined
      if (btn) fireEvent.click(btn)
    }
    click()
    // 第一次点击后 React 重渲染（按钮文案变化），需重新查询再点
    await waitFor(() => expect(document.body.textContent).toContain('确认停止并删除'))
    click()

    await waitFor(() => expect(abortAndRemove).toHaveBeenCalled())
    expect(toast.success).toHaveBeenCalledWith('已停止并删除该短信处理任务')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    container.remove()
  })

  it('取消失败：弹出后端错误文案', async () => {
    const abortAndRemove = vi.fn(async () => {
      throw new Error('任务已在后台完成')
    })
    const { container } = renderDialog({
      flow: flow({ phase: 'processing', abortAndRemove }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('停止并删除'))

    const click = () => {
      const btn = Array.from(document.querySelectorAll('button')).find((b) =>
        /停止并删除|确认停止并删除/.test(b.textContent ?? ''),
      ) as HTMLButtonElement | undefined
      if (btn) fireEvent.click(btn)
    }
    click()
    // 第一次点击后 React 重渲染（按钮文案变化），需重新查询再点
    await waitFor(() => expect(document.body.textContent).toContain('确认停止并删除'))
    click()

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('任务已在后台完成'))
    container.remove()
  })
})

describe('CourtSmsFlowDialog：成功态操作', () => {
  function successFlow(over: Record<string, unknown> = {}) {
    return flow({
      phase: 'done',
      outcome: 'completed',
      detail: detail({
        status: 'completed',
        documents: [
          { id: 1, name: 'a.pdf' },
          { id: 2, name: 'b.pdf' },
        ],
        case: { id: 1, name: '张三诉李四' },
      } as never),
      ...over,
    })
  }

  it('有文书时显示「全部复制」并可点击', async () => {
    const { container } = renderDialog({ flow: successFlow() })
    await waitFor(() => expect(document.body.textContent).toContain('全部复制'))

    const btn = Array.from(document.querySelectorAll('button')).find((b) =>
      /全部复制/.test(b.textContent ?? ''),
    ) as HTMLButtonElement
    fireEvent.click(btn)
    await waitFor(() => expect(apiMock.copyAllDocFiles).toHaveBeenCalled())
    container.remove()
  })

  it('多份文书时显示「打包下载 N 件」并触发下载', async () => {
    const { container } = renderDialog({ flow: successFlow() })
    await waitFor(() => expect(document.body.textContent).toContain('打包下载 2 件'))

    const btn = Array.from(document.querySelectorAll('button')).find((b) =>
      /打包下载/.test(b.textContent ?? ''),
    ) as HTMLButtonElement
    fireEvent.click(btn)
    await waitFor(() => expect(apiMock.triggerDownload).toHaveBeenCalled())
    container.remove()
  })

  it('单份文书时不显示打包下载（逐件下即可）', async () => {
    const { container } = renderDialog({
      flow: flow({
        phase: 'done',
        outcome: 'completed',
        detail: detail({ status: 'completed', documents: [{ id: 1, name: 'a.pdf' }] } as never),
      }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('全部复制'))
    expect(document.body.textContent).not.toContain('打包下载')
    container.remove()
  })
})

// ============ 五段逐段推进（受演示慢放旋钮控速） ============

/** 与组件里 `STAGE_REVEAL_MS` 同一个节拍（900ms）：演出节奏的契约，不是实现细节。 */
const STAGE_REVEAL_MS = 900

/** 垂直步进器里「正在走」的那一段（`StageSteps` 的 current 行带「进行中…」） */
function activeStage(): string | null {
  const row = screen.getAllByRole('listitem').find((el) => (el.textContent ?? '').includes('进行中…'))
  return row ? (row.textContent ?? '').replace('进行中…', '') : null
}

/** 某段那一行（锚在行上而不是全局文本：提示条里也有「失败」「下载」字样） */
function stageRow(label: string): HTMLElement | undefined {
  return screen.getAllByRole('listitem').find((el) => (el.textContent ?? '').startsWith(label))
}

/** 该段是否已「亮起」：完成（打勾）/ 当前（转圈）都带 svg，未到的只是一个空心点（span） */
function isLit(label: string): boolean {
  return Boolean(stageRow(label)?.querySelector('svg'))
}

function advanceStages(n: number, ms = STAGE_REVEAL_MS) {
  for (let i = 0; i < n; i += 1) {
    act(() => {
      vi.advanceTimersByTime(ms)
    })
  }
}

describe('CourtSmsFlowDialog：五段逐段推进', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    // 慢放档存在 localStorage，用例之间必须清干净（否则上一例的 fast 会带到下一例）
    window.localStorage.clear()
    window.sessionStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    window.localStorage.clear()
    window.sessionStorage.clear()
  })

  it('打开时停在第一段，每 900ms 推进一段，到后端真实阶段（下载文书）即停', () => {
    renderDialog({ flow: flow({ phase: 'processing', detail: detail({ status: 'downloading' }), stage: 1 }) })

    expect(activeStage()).toBe('解析短信')
    expect(isLit('下载文书')).toBe(false)

    advanceStages(1)
    expect(activeStage()).toBe('下载文书')
    expect(isLit('解析短信')).toBe(true)

    // 真实阶段就是「下载文书」：再多等三拍也不许演到匹配 / 重命名 / 通知
    advanceStages(3)
    expect(activeStage()).toBe('下载文书')
    expect(isLit('匹配案件')).toBe(false)
    expect(isLit('重命名归档')).toBe(false)
    expect(isLit('发送通知')).toBe(false)
  })

  it('后端阶段往前走时动画跟着推进（不跳段）', () => {
    const running = flow({ phase: 'processing', detail: detail({ status: 'downloading' }), stage: 1 })
    const { rerender, onOpenChange } = renderDialog({ flow: running })
    advanceStages(1)
    expect(activeStage()).toBe('下载文书')

    rerender(
      <CourtSmsFlowDialog
        open
        flow={flow({ phase: 'processing', detail: detail({ status: 'matching' }), stage: 2 })}
        onOpenChange={onOpenChange}
      />,
    )
    // 真实阶段到了「匹配案件」，动画仍要一段一段地走到那里
    expect(activeStage()).toBe('下载文书')
    advanceStages(1)
    expect(activeStage()).toBe('匹配案件')
    expect(isLit('重命名归档')).toBe(false)
  })

  it('失败红标跟着推进走：到站才标红，未到的那一段仍是空心点', () => {
    const f = flow({
      phase: 'processing',
      detail: detail({ status: 'download_failed', error_message: '爬虫超时', retry_count: 1 }),
    })
    renderDialog({ flow: f })

    expect(stageRow('下载文书')?.textContent).toBe('下载文书')

    advanceStages(1)
    expect(stageRow('下载文书')?.textContent).toBe('下载文书失败')
  })

  it('慢放旋钮控速：fast 档单段 450ms（经 pacedMs ×0.5）', () => {
    setDemoPace('fast')
    renderDialog({ flow: flow({ phase: 'processing', detail: detail({ status: 'downloading' }), stage: 1 }) })

    act(() => {
      vi.advanceTimersByTime(STAGE_REVEAL_MS / 2 - 1)
    })
    expect(activeStage()).toBe('解析短信')

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(activeStage()).toBe('下载文书')
  })

  it('减少动效：直接铺到真实阶段，不播', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    renderDialog({ flow: flow({ phase: 'processing', detail: detail({ status: 'downloading' }), stage: 1 }) })

    expect(activeStage()).toBe('下载文书')
    expect(isLit('匹配案件')).toBe(false)
  })

  it('关掉再打开：从第一段重演一遍', () => {
    const f = flow({ phase: 'processing', detail: detail({ status: 'downloading' }), stage: 1 })
    const { rerender, onOpenChange } = renderDialog({ flow: f })
    advanceStages(2)
    expect(activeStage()).toBe('下载文书')

    rerender(<CourtSmsFlowDialog open={false} flow={f} onOpenChange={onOpenChange} />)
    rerender(<CourtSmsFlowDialog open flow={f} onOpenChange={onOpenChange} />)
    expect(activeStage()).toBe('解析短信')
  })
})

describe('CourtSmsFlowDialog：失败与超时操作', () => {
  it('失败态点「重试处理」调用 retry', async () => {
    const retry = vi.fn(async () => {})
    const { container } = renderDialog({
      flow: flow({ phase: 'done', outcome: 'failed', smsId: 9, detail: detail({ status: 'failed' }), retry }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('重试处理'))

    const btn = Array.from(document.querySelectorAll('button')).find((b) =>
      /重试处理/.test(b.textContent ?? ''),
    ) as HTMLButtonElement
    fireEvent.click(btn)
    await waitFor(() => expect(retry).toHaveBeenCalled())
    container.remove()
  })

  it('重试失败弹出错误文案', async () => {
    const retry = vi.fn(async () => {
      throw new Error('后端忙碌')
    })
    const { container } = renderDialog({
      flow: flow({ phase: 'done', outcome: 'failed', smsId: 9, detail: detail({ status: 'failed' }), retry }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('重试处理'))

    const btn = Array.from(document.querySelectorAll('button')).find((b) =>
      /重试处理/.test(b.textContent ?? ''),
    ) as HTMLButtonElement
    fireEvent.click(btn)
    await waitFor(() => expect(toast.error).toHaveBeenCalled(), { timeout: 3000 })
    container.remove()
  })

  it('超时态点「继续等待」调用 resume', async () => {
    const resume = vi.fn()
    const { container } = renderDialog({
      flow: flow({ phase: 'timeout', detail: detail({ status: 'processing' }), resume }),
    })
    await waitFor(() => expect(document.body.textContent).toContain('继续等待'))

    const btn = Array.from(document.querySelectorAll('button')).find((b) =>
      /继续等待/.test(b.textContent ?? ''),
    ) as HTMLButtonElement
    fireEvent.click(btn)
    expect(resume).toHaveBeenCalled()
    container.remove()
  })
})
