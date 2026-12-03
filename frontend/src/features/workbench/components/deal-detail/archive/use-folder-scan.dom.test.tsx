// @vitest-environment jsdom
/**
 * `useFolderScan`：「从合同文件夹同步」弹窗的数据层。
 *
 * 每条断言对应一次「不报错但说错话」的翻车或注释里写死的约定：
 * ① **演示栈不弹「已复用预置扫描结果」**（2026-12-06 主办方要求）——弹了等于自曝数据是预置的；
 * ② **轮询只为「还在跑」开着**：终态（completed/failed/imported…）必须停，
 *    少认一种状态就永远转圈；多看一种就让已经扫完的会话白拉一整天；
 * ③ **没有会话时 AI 归类 / 确认导入要当场报错**，不能拿着 undefined 去请求；
 * ④ **导入完成要同时失效归档清单**：材料数变了，只刷扫描会话会让清单停在旧条数；
 * ⑤ 弹窗关着（open=false）一个请求都不发；`busy` 槽位同一时刻只允许一件事。
 */
import { type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { FolderScanConfirmItem, FolderScanStatus, FolderScanWorkLog } from '../../../api'

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>()
  return {
    ...actual,
    getLatestFolderScan: vi.fn(),
    listFolderScanSubfolders: vi.fn(),
    startFolderScan: vi.fn(),
    aiClassifyFolderScan: vi.fn(),
    confirmFolderScanImport: vi.fn(),
    clearFolderScanSessions: vi.fn(),
  }
})
// 演示栈判据只认端口/sessionStorage：单测里必须能自己说了算
vi.mock('@/features/demo', () => ({ isDemoStack: vi.fn(() => false) }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { toast } from 'sonner'

import { isDemoStack } from '@/features/demo'

import {
  aiClassifyFolderScan,
  clearFolderScanSessions,
  confirmFolderScanImport,
  getLatestFolderScan,
  listFolderScanSubfolders,
  startFolderScan,
} from '../../../api'
import { archiveChecklistKey } from './use-archive-checklist'
import { folderScanKey, useFolderScan } from './use-folder-scan'

const CONTRACT = 448

/** 后端 `ContractFolderScanStatusOut` 的空壳（无会话时就是它，不是 404） */
function scan(over: Partial<FolderScanStatus> = {}): FolderScanStatus {
  return {
    session_id: '',
    status: 'completed',
    progress: 0,
    current_file: '',
    summary: { total_files: 0, deduped_files: 0, classified_files: 0 },
    candidates: [],
    error_message: '',
    archive_category: '',
    archive_item_options: [],
    work_log_suggestions: [],
    ai_classify_result: {},
    case_info_extractions: [],
    ...over,
  }
}

function setup(open = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  return { ...renderHook(() => useFolderScan(CONTRACT, open), { wrapper }), invalidateSpy }
}

/** 只冲微任务不推进时间（让「立即执行的第一拍」落地） */
async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
}

const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(isDemoStack).mockReturnValue(false)
  vi.mocked(getLatestFolderScan).mockResolvedValue(scan())
  vi.mocked(listFolderScanSubfolders).mockResolvedValue({ root_path: '/media/案件', subfolders: [] })
  vi.mocked(startFolderScan).mockResolvedValue({ session_id: 's1', status: 'pending', task_id: 't1' })
  vi.mocked(clearFolderScanSessions).mockResolvedValue({ cleared: 0 })
})
afterEach(() => vi.useRealTimers())

describe('开关与首拉', () => {
  it('open=false 时两个查询都不发（关着弹窗不许扫盘）', () => {
    setup(false)
    expect(getLatestFolderScan).not.toHaveBeenCalled()
    expect(listFolderScanSubfolders).not.toHaveBeenCalled()
  })

  it('open=true 时读最近一次会话 + 子文件夹（重开弹窗能接着看上次的结果）', async () => {
    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's9', candidates: [] }))
    const { result } = setup()

    await waitFor(() => expect(result.current.latest.data?.session_id).toBe('s9'))
    expect(getLatestFolderScan).toHaveBeenCalledWith(CONTRACT)
    expect(listFolderScanSubfolders).toHaveBeenCalledWith(CONTRACT)
    expect(folderScanKey(CONTRACT)).toEqual(['workbench', 'folder-scan', CONTRACT])
  })

  // 未绑定文件夹时后端会报错：那不是「重试能好」的错，重试三次只会让弹窗转三倍时间
  it('子文件夹列表失败只请求一次（降级成「只能扫全部」，不重试）', async () => {
    vi.mocked(listFolderScanSubfolders).mockRejectedValue(new Error('未绑定文件夹'))
    const { result } = setup()

    await waitFor(() => expect(result.current.subfolders.isError).toBe(true))
    expect(listFolderScanSubfolders).toHaveBeenCalledTimes(1)
  })
})

describe('轮询：只为「还在跑」开着', () => {
  it('status=running 时每 1.5s 再拉一次', async () => {
    vi.useFakeTimers()
    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's1', status: 'running' }))
    setup()
    await flush()
    expect(getLatestFolderScan).toHaveBeenCalledTimes(1)

    await advance(1500)
    expect(getLatestFolderScan).toHaveBeenCalledTimes(2)
  })

  // 少认一种「过程中」的状态（pending / classifying）会让弹窗在那一格停住，
  // 表现就是「AI 分类中转圈转到天荒地老」。
  it('status=classifying 仍在轮询，status=completed 立刻停', async () => {
    vi.useFakeTimers()
    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's1', status: 'classifying' }))
    setup()
    await flush()
    await advance(1500)
    expect(getLatestFolderScan).toHaveBeenCalledTimes(2)

    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's1', status: 'completed' }))
    await advance(1500)
    expect(getLatestFolderScan).toHaveBeenCalledTimes(3)

    await advance(10_000)
    expect(getLatestFolderScan).toHaveBeenCalledTimes(3)
  })
})

describe('开始扫描', () => {
  it('普通扫描 / 重新扫描：busy key 与文案分开，且刷一次会话', async () => {
    const { result, invalidateSpy } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    await act(() => result.current.start({ rescan: false, scanSubfolder: '2026-合同' }))
    expect(startFolderScan).toHaveBeenCalledWith(CONTRACT, { rescan: false, scanSubfolder: '2026-合同' })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: folderScanKey(CONTRACT) })
    expect(toast.success).toHaveBeenCalledWith('已开始扫描', { duration: 6000 })

    await act(() => result.current.start({ rescan: true, scanSubfolder: '' }))
    expect(toast.success).toHaveBeenCalledWith('已重新开始扫描', { duration: 6000 })
    expect(result.current.busy).toBeNull()
  })

  // 2026-12-06 按主办方要求改过：投影上弹「已复用预置的扫描结果」等于自曝数据是预置的。
  // 复用后右栏候选本来就是秒出，那本身就是反馈。
  it('演示栈且已有完成会话时直接复用：不真扫、也不弹任何 toast', async () => {
    vi.mocked(isDemoStack).mockReturnValue(true)
    vi.mocked(getLatestFolderScan).mockResolvedValue(
      scan({ session_id: 'demo-1', status: 'completed', candidates: [{} as never] }),
    )
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    await act(() => result.current.start({ rescan: false, scanSubfolder: '' }))
    expect(startFolderScan).not.toHaveBeenCalled()
    expect(toast.success).not.toHaveBeenCalled()
    expect(toast.error).not.toHaveBeenCalled()
  })

  // 复用的前提是「已完成 + 有候选」。半截会话（还在跑 / 候选为空）必须真扫一次，
  // 否则演示现场点「开始扫描」什么都不发生。
  it('演示栈但会话没有候选时仍然真扫', async () => {
    vi.mocked(isDemoStack).mockReturnValue(true)
    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's1', status: 'completed' }))
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    await act(() => result.current.start({ rescan: false, scanSubfolder: '' }))
    expect(startFolderScan).toHaveBeenCalledWith(CONTRACT, { rescan: false, scanSubfolder: '' })
    expect(toast.success).toHaveBeenCalledWith('已开始扫描', { duration: 6000 })
  })

  it('演示栈但后端连会话都没有（空壳）时也真扫，不把 undefined 当成「已扫过」', async () => {
    vi.mocked(isDemoStack).mockReturnValue(true)
    vi.mocked(getLatestFolderScan).mockResolvedValue({
      ...scan({ status: 'completed' }),
      candidates: undefined as unknown as FolderScanStatus['candidates'],
    })
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    await act(() => result.current.start({ rescan: false, scanSubfolder: '' }))
    expect(startFolderScan).toHaveBeenCalledWith(CONTRACT, { rescan: false, scanSubfolder: '' })
  })
})

describe('AI 归类 / 清空 / 确认导入', () => {
  it('还没有扫描结果时 AI 归类当场报错，不发请求', async () => {
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    await act(() => result.current.aiClassify('all'))
    expect(aiClassifyFolderScan).not.toHaveBeenCalled()
    // 失败提示比一般动作留得久（9s）：这句话要让人看清「先扫一次」
    expect(toast.error).toHaveBeenCalledWith('还没有扫描结果', { duration: 9000 })
  })

  it('有会话时按 scope 提交 AI 归类', async () => {
    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's3', status: 'completed' }))
    vi.mocked(aiClassifyFolderScan).mockResolvedValue({ session_id: 's3', status: 'classifying', task_id: 't' })
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.data?.session_id).toBe('s3'))

    await act(() => result.current.aiClassify('unmatched'))
    expect(aiClassifyFolderScan).toHaveBeenCalledWith(CONTRACT, 's3', { scope: 'unmatched' })
    expect(toast.success).toHaveBeenCalledWith('已提交 AI 归类，完成后列表会自动刷新', { duration: 6000 })
  })

  it('清空结果：有 / 无两个文案（0 次不许说「已清空 0 次」）', async () => {
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    vi.mocked(clearFolderScanSessions).mockResolvedValue({ cleared: 3 })
    await act(() => result.current.clearSessions())
    expect(toast.success).toHaveBeenCalledWith('已清空 3 次扫描结果', { duration: 6000 })

    vi.mocked(clearFolderScanSessions).mockResolvedValue({ cleared: 0 })
    await act(() => result.current.clearSessions())
    expect(toast.success).toHaveBeenCalledWith('没有可清空的扫描结果', { duration: 6000 })
  })

  it('确认导入：只提交点名的项，并同时失效扫描会话与归档清单（材料数变了）', async () => {
    vi.mocked(getLatestFolderScan).mockResolvedValue(scan({ session_id: 's5', status: 'completed' }))
    vi.mocked(confirmFolderScanImport).mockResolvedValue({ session_id: 's5', status: 'imported', imported_count: 2 })
    const { result, invalidateSpy } = setup()
    await waitFor(() => expect(result.current.latest.data?.session_id).toBe('s5'))

    const items: FolderScanConfirmItem[] = [
      { source_path: '/media/案件/a.pdf', selected: true, category: 'case_material', archive_item_code: 'judgment', is_docx: false },
    ]
    const logs: FolderScanWorkLog[] = [{ date: '2026-12-03', content: '阅卷' }]
    await act(() => result.current.confirm(items, logs))

    expect(confirmFolderScanImport).toHaveBeenCalledWith(CONTRACT, 's5', items, logs)
    expect(toast.success).toHaveBeenCalledWith('已导入 2 个文件', { duration: 6000 })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: folderScanKey(CONTRACT) })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: archiveChecklistKey(CONTRACT) })
  })

  it('没有会话时确认导入报错，不拿 undefined 去请求', async () => {
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    await act(() => result.current.confirm([], []))
    expect(confirmFolderScanImport).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenCalledWith('还没有扫描结果', { duration: 9000 })
  })

  it('失败时用 errMessage(具体错误, 兜底文案)', async () => {
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    vi.mocked(clearFolderScanSessions).mockRejectedValue(new Error('任务队列不可用'))
    await act(() => result.current.clearSessions())
    expect(toast.error).toHaveBeenCalledWith('任务队列不可用', { duration: 9000 })

    vi.mocked(clearFolderScanSessions).mockRejectedValue('非 Error 的抛错')
    await act(() => result.current.clearSessions())
    expect(toast.error).toHaveBeenCalledWith('清空扫描结果失败', { duration: 9000 })
  })
})

describe('busy 槽位：同一时刻只允许一件事', () => {
  it('第一件没跑完时第二件被忽略', async () => {
    let release!: (v: { cleared: number }) => void
    vi.mocked(clearFolderScanSessions).mockReturnValue(new Promise((r) => (release = r)))
    vi.mocked(startFolderScan).mockResolvedValue({ session_id: 's2', status: 'pending', task_id: 't2' })
    const { result } = setup()
    await waitFor(() => expect(result.current.latest.isSuccess).toBe(true))

    let first!: Promise<void>
    act(() => {
      first = result.current.clearSessions()
    })
    await waitFor(() => expect(result.current.busy).toBe('clear'))

    await act(() => result.current.start({ rescan: true, scanSubfolder: '' }))
    expect(startFolderScan).not.toHaveBeenCalled()

    await act(async () => {
      release({ cleared: 1 })
      await first
    })
    expect(result.current.busy).toBeNull()
  })
})
