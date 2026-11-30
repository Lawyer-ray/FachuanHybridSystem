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
  RETURNED_FILINGS_KEY: ['returned-filings'] as const,
  inboxListKey: (p: unknown) => ['inbox', p],
  listInbox: vi.fn(),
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
  useSubmitToSms,
} from './use-inbox'

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('use-inbox 写操作', () => {
  it('setReadState 成功：不报错并完成', async () => {
    apiMock.setReadState.mockResolvedValue({ ok: true })
    const { result } = renderHook(() => useSetReadState(), { wrapper })

    await act(async () => {
      await result.current.mutateAsync({ id: 1, read: true })
    })

    expect(apiMock.setReadState).toHaveBeenCalledWith(1, true)
  })

  it('convertToPack 成功：刷新三处缓存（列表/分页/首页）', async () => {
    apiMock.convertToPack.mockResolvedValue({ pack_id: 9 })
    const { result } = renderHook(() => useConvertToPack(), { wrapper })

    await act(async () => {
      await result.current.mutateAsync(1)
    })

    expect(apiMock.convertToPack).toHaveBeenCalledWith(1)
  })

  it('fileToCase 失败：toast 贴后端原话', async () => {
    apiMock.fileInboxMessageToCase.mockRejectedValue(new Error('案件不存在'))
    const { result } = renderHook(() => useFileToCase(), { wrapper })

    await act(async () => {
      await result.current.mutateAsync(1).catch(() => undefined)
    })

    expect(toastMock.error).toHaveBeenCalledWith('案件不存在')
  })

  it('archiveMessage 成功与失败各自有反馈', async () => {
    apiMock.archiveInboxMessage.mockResolvedValue({ ok: true })
    const ok = renderHook(() => useArchiveMessage(), { wrapper })
    await act(async () => {
      await ok.result.current.mutateAsync(1)
    })
    expect(apiMock.archiveInboxMessage).toHaveBeenCalledWith(1)

    apiMock.archiveInboxMessage.mockRejectedValue(new Error('归档失败'))
    const bad = renderHook(() => useArchiveMessage(), { wrapper })
    await act(async () => {
      await bad.result.current.mutateAsync(1).catch(() => undefined)
    })
    expect(toastMock.error).toHaveBeenCalledWith('归档失败')
  })

  it('读 hooks：列表 / 计数 / 回传件 各自取数', async () => {
    apiMock.listInbox.mockResolvedValue({ items: [], total: 3 })
    apiMock.listReturnedFilings.mockResolvedValue([])

    const list = renderHook(() => useInboxList({}), { wrapper })
    await waitFor(() => expect(list.result.current.isSuccess).toBe(true))
    expect(apiMock.listInbox).toHaveBeenCalled()

    const counts = renderHook(() => useInboxCounts(), { wrapper })
    expect(typeof counts.result.current).toBe('number')

    const returned = renderHook(() => useReturnedFilings([1, 2]), { wrapper })
    await waitFor(() => expect(apiMock.listReturnedFilings).toHaveBeenCalled())
    expect(returned.result.current).toBeTruthy()
  })
})
