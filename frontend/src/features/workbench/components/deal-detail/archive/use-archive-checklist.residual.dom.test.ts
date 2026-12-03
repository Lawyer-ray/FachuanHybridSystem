// @vitest-environment jsdom
/**
 * `submitToOA` 轮询里**最后一条「已经没人看这条会话了」的出口**。
 *
 * `use-archive-checklist-actions.dom.test.tsx` 已钉住「卸载后下一拍不再发查询」
 * 与「在路上的那一拍回包不写状态」；这里补的是更窄的一格——**循环自己决定收工
 * 的那一拍**恰好撞上卸载：连续查询失败打满宽限（第 10 次）时，本来要往状态里写
 * `归档会话查询失败`，而抽屉已经关掉了。去掉那处 `alive` 判据，这条用例当场变红。
 *
 * （同函数末尾 `if (!alive.current) return` 之后紧跟 `phase='timeout'` 的那处判据
 *  无法从外部走到：上一个 `alive` 判据在它上面几行、中间没有任何 `await`，
 *  要让它为假只能在上一条判据为真的同一段同步续跑里翻转 ref。这一点已在
 *  lane 报告里写明，没有为它编造断言。）
 *
 * 与源文件同口径的魔法数（未导出，改源文件时这几个常量必须跟着改）：
 * `OA_TICK_MS = 2000`、`OA_MAX_QUERY_ERRORS = 10`。
 */
import { createElement, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>()
  return {
    ...actual,
    getArchiveChecklist: vi.fn(),
    getArchiveProducts: vi.fn(),
    getArchiveA4Report: vi.fn(),
    applyArchive: vi.fn(),
    getArchiveSession: vi.fn(),
  }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import type { OAArchiveSession } from '../../../api'

import { applyArchive, getArchiveA4Report, getArchiveChecklist, getArchiveProducts, getArchiveSession } from '../../../api'
import { useArchiveActions } from './use-archive-checklist'

const CONTRACT = 448
const OA_TICK_MS = 2000
const OA_MAX_QUERY_ERRORS = 10

/**
 * 盘上已经有一份整卷：`finalPdfPath` 有值，`submitToOA` 才会真的开始。
 * 没有它时函数在 `if (!finalPath) return` 就退出，轮询根本不会开始。
 */
const WITH_FINAL_PDF = {
  has_folder: true,
  archive_dir: '/media/demo/归档文件夹',
  is_cloud: false,
  files: [
    {
      name: '5-Final案卷材料（甲）_20261203.pdf',
      size_bytes: 1035844,
      is_final_pdf: true,
      modified_at: '2026-12-03T12:50:00+08:00',
    },
  ],
  final_pdf_name: '5-Final案卷材料（甲）_20261203.pdf',
  final_pdf_page_count: 19,
  final_pdf_size_bytes: 1035844,
  final_pdf_modified_at: '2026-12-03T12:50:00+08:00',
}

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // 文件是 `.ts`（不是 `.tsx`）：包一层 QueryClient 只能用 createElement，不能写 JSX
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client: qc }, children)
  return renderHook(() => useArchiveActions(CONTRACT), { wrapper })
}

/** 只冲微任务不推进时间（让「立即执行的第一拍」落地） */
async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
}

const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms))

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers()
  vi.mocked(getArchiveProducts).mockResolvedValue(WITH_FINAL_PDF)
  vi.mocked(getArchiveChecklist).mockResolvedValue({
    archive_category: 'nonlitigation',
    archive_category_label: '非诉',
    compact_archive: false,
    items: [],
    completed_count: 0,
    total_count: 0,
    required_completed_count: 0,
    required_total_count: 0,
    completion_percentage: 0,
  })
  vi.mocked(getArchiveA4Report).mockResolvedValue({
    checked: 0,
    unreadable: 0,
    total_pages: 0,
    non_a4_pages: 0,
    non_a4: [],
  })
  vi.mocked(applyArchive).mockResolvedValue({ id: 7, status: 'pending' } as never)
})

afterEach(() => vi.useRealTimers())

describe('submitToOA：循环自己收工时抽屉已经关掉', () => {
  it('连续查询失败打满宽限的那一拍恰好卸载：不把「归档会话查询失败」写进状态', async () => {
    let rejectLast!: (reason: Error) => void
    vi.mocked(getArchiveSession).mockRejectedValue(new Error('网关抖了'))
    const { result, unmount } = setup()
    await flush()

    let pending!: Promise<void>
    act(() => {
      pending = result.current.submitToOA()
    })
    await flush()
    expect(result.current.oa.phase).toBe('running')

    // 前 9 次失败只是计数（宽限内），第 10 次才决定收工
    await advance(OA_TICK_MS * (OA_MAX_QUERY_ERRORS - 1))
    expect(result.current.oa.phase).toBe('running')
    expect(result.current.oa.error).toBeNull()

    // 第 10 拍还在路上时用户关掉抽屉；这一拍的失败才是「打满宽限」的那一次
    vi.mocked(getArchiveSession).mockReturnValueOnce(
      new Promise<OAArchiveSession>((_resolve, reject) => {
        rejectLast = reject
      }),
    )
    await advance(OA_TICK_MS)
    expect(getArchiveSession).toHaveBeenCalledTimes(OA_MAX_QUERY_ERRORS)
    unmount()

    let settled = false
    await act(async () => {
      rejectLast(new Error('网关抖了'))
      await pending.then(() => {
        settled = true
      })
    })

    // 收工了（不把调用方那口 await 挂死），且没有第 11 次查询、没有下一拍
    expect(settled).toBe(true)
    expect(getArchiveSession).toHaveBeenCalledTimes(OA_MAX_QUERY_ERRORS)
    await advance(OA_TICK_MS * 5)
    expect(getArchiveSession).toHaveBeenCalledTimes(OA_MAX_QUERY_ERRORS)
    // 失败原因没有落到状态上（组件已经卸载，这一格保留的是关掉抽屉时的样子）
    expect(result.current.oa.phase).toBe('running')
    expect(result.current.oa.error).toBeNull()
  })
})
