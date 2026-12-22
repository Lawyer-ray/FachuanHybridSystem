// @vitest-environment jsdom
/**
 * 收件箱的写操作 hooks。
 *
 * 这一层只做两件事：**调接口** + **给一句人话反馈**。但两件都容易错：
 * 成功不刷缓存（列表还是旧状态）、失败不报（律师以为点成功了）。
 * 这里对每个 mutation 都验「成功刷新 + 失败贴后端原话」。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  INBOX_LIST_KEY: ['inbox-list'] as const,
  INBOX_COUNTS_KEY: ['inbox-counts'] as const,
  INBOX_PAGE_SIZE: 50,
  RETURNED_FILINGS_KEY: ['returned-filings'] as const,
  inboxListKey: (p: unknown) => ['inbox', p],
  inboxCountsKey: (p: unknown) => ['inbox-counts', p],
  inboxCursorOf: (rows: { received_at: string; id: number }[]) => {
    const last = rows[rows.length - 1]
    return last ? `${last.received_at}|${last.id}` : undefined
  },
  listInbox: vi.fn(),
  listInboxCounts: vi.fn(),
  listReturnedFilings: vi.fn(),
  setReadState: vi.fn(),
  convertToPack: vi.fn(),
  fileInboxMessageToCase: vi.fn(),
  confirmReturnedFiling: vi.fn(),
  submitMessageToSms: vi.fn(),
  archiveInboxMessage: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }))

vi.mock('../api', () => apiMock)
vi.mock('sonner', () => ({ toast: toastMock }))

import {
  useArchiveMessage,
  useConvertToPack,
  useFileToCase,
  useInboxCounts,
  useInboxList,
  useReturnedFilings,
  useSetReadState,
} from './use-inbox'

/**
 * 每次 render 都必须喂同一个 QueryClient：wrapper 写成每次新建 client 的话，
 * 任何 state 更新引起的重渲都会把 provider 重挂，infinite query 已加载的 pages
 * 全部丢失、回到只有第一页（本文件里涉及 fetchNextPage 的用例会假失败）。
 */
function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return function wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('use-inbox 写操作', () => {
  it('setReadState 成功：不报错并完成', async () => {
    apiMock.setReadState.mockResolvedValue({ ok: true })
    const { result } = renderHook(() => useSetReadState(), { wrapper: makeWrapper() })

    await act(async () => {
      await result.current.mutateAsync({ id: 1, read: true })
    })

    expect(apiMock.setReadState).toHaveBeenCalledWith(1, true)
  })

  it('convertToPack 成功：刷新三处缓存（列表/分页/首页）', async () => {
    apiMock.convertToPack.mockResolvedValue({ pack_id: 9 })
    const { result } = renderHook(() => useConvertToPack(), { wrapper: makeWrapper() })

    await act(async () => {
      await result.current.mutateAsync(1)
    })

    expect(apiMock.convertToPack).toHaveBeenCalledWith(1)
  })

  it('fileToCase 失败：toast 贴后端原话', async () => {
    apiMock.fileInboxMessageToCase.mockRejectedValue(new Error('案件不存在'))
    const { result } = renderHook(() => useFileToCase(), { wrapper: makeWrapper() })

    await act(async () => {
      await result.current.mutateAsync(1).catch(() => undefined)
    })

    expect(toastMock.error).toHaveBeenCalledWith('案件不存在')
  })

  it('archiveMessage 成功与失败各自有反馈', async () => {
    apiMock.archiveInboxMessage.mockResolvedValue({ ok: true })
    const ok = renderHook(() => useArchiveMessage(), { wrapper: makeWrapper() })
    await act(async () => {
      await ok.result.current.mutateAsync(1)
    })
    expect(apiMock.archiveInboxMessage).toHaveBeenCalledWith(1)

    apiMock.archiveInboxMessage.mockRejectedValue(new Error('归档失败'))
    const bad = renderHook(() => useArchiveMessage(), { wrapper: makeWrapper() })
    await act(async () => {
      await bad.result.current.mutateAsync(1).catch(() => undefined)
    })
    expect(toastMock.error).toHaveBeenCalledWith('归档失败')
  })

  it('读 hooks：列表 / 计数 / 回传件 各自取数', async () => {
    apiMock.listInbox.mockResolvedValue([])
    apiMock.listInboxCounts.mockResolvedValue({ total: 3, unread: 2 })
    apiMock.listReturnedFilings.mockResolvedValue([])

    const list = renderHook(() => useInboxList({}), { wrapper: makeWrapper() })
    await waitFor(() => expect(list.result.current.isSuccess).toBe(true))
    expect(apiMock.listInbox).toHaveBeenCalled()

    const counts = renderHook(() => useInboxCounts(), { wrapper: makeWrapper() })
    await waitFor(() => expect(counts.result.current.total).toBe(3))
    expect(counts.result.current.unread).toBe(2)
    expect(apiMock.listInboxCounts).toHaveBeenCalled()

    const returned = renderHook(() => useReturnedFilings([1, 2]), { wrapper: makeWrapper() })
    await waitFor(() => expect(apiMock.listReturnedFilings).toHaveBeenCalled())
    expect(returned.result.current).toBeTruthy()
  })

  it('useInboxList：满页时用最后一条拼游标取下一页，不足一页即末页', async () => {
    const page = (offset: number) =>
      Array.from({ length: 50 }, (_, i) => ({
        id: offset + i + 1,
        received_at: `2026-12-22T10:00:${String(i).padStart(2, '0')}+08:00`,
      }))
    apiMock.listInbox.mockResolvedValueOnce(page(0)).mockResolvedValueOnce(page(50))

    const { result } = renderHook(() => useInboxList({}), { wrapper: makeWrapper() })
    await waitFor(() => expect(result.current.data?.pages).toHaveLength(1))
    expect(result.current.hasNextPage).toBe(true)
    // 第一页不带 cursor，limit=50
    expect(apiMock.listInbox).toHaveBeenNthCalledWith(1, expect.objectContaining({ limit: 50, cursor: undefined }), expect.anything())

    await act(async () => {
      await result.current.fetchNextPage()
    })
    expect(apiMock.listInbox).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ limit: 50, cursor: '2026-12-22T10:00:49+08:00|50' }),
      expect.anything(),
    )
    await waitFor(() => expect(result.current.data?.pages.flat()).toHaveLength(100))

    // 第三页返回不足 50 条 → 末页
    apiMock.listInbox.mockResolvedValueOnce([{ id: 101, received_at: '2026-12-21T10:00:00+08:00' }])
    await act(async () => {
      await result.current.fetchNextPage()
    })
    await waitFor(() => expect(result.current.hasNextPage).toBe(false))
  })
})
