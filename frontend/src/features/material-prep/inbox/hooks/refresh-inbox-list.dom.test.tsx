// @vitest-environment jsdom
/**
 * refreshInboxList：失效前把 infinite 缓存裁成仅第一页，避免多页时逐页重取。
 *
 * 收件箱列表改成游标分页后，invalidateQueries 会按 oldPages.length 逐页重新请求；
 * 这里锁定：① 多页缓存裁成 1 页（pageParams 同步裁）再失效；② 0/1 页或无缓存时不破坏
 * 也不抛错；③ 集成真实 useInboxList 时，加载 2 页后刷新只多发 1 次第一页请求。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ listInbox: vi.fn() }))

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return { ...actual, listInbox: apiMock.listInbox }
})

import { INBOX_LIST_KEY, inboxListKey } from '../api'
import type { InboxRow } from '../types'
import { refreshInboxList } from './refresh-inbox-list'
import { useInboxList } from './use-inbox'

const row = (id: number): InboxRow => ({
  id,
  source_name: '测试来源',
  source_type: 'imap',
  subject: `邮件 ${id}`,
  sender: 'a@example.com',
  recipient: 'b@example.com',
  received_at: `2026-12-22T10:00:${String(id).padStart(2, '0')}+08:00`,
  has_attachments: false,
  attachment_count: 0,
  uploaded_by_id: null,
  uploaded_by_name: '',
  urgency_tag: '',
  created_at: '2026-12-22T10:00:00+08:00',
  status: 'todo',
  segs: 0,
  named: 0,
  pages: 0,
  mats: 0,
  types: [],
  compose: '',
  is_read: false,
  converted_message_id: null,
  upload_link_title: '',
  upload_contract_name: '',
  attachments: [],
})

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

function makeWrapper(client: QueryClient) {
  return function wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('refreshInboxList：缓存裁剪与失效', () => {
  it('多页缓存：裁成仅第一页（pages 与 pageParams 同步裁）后再 invalidate', async () => {
    const qc = makeClient()
    const key = inboxListKey({})
    qc.setQueryData(key, {
      pages: [[row(1)], [row(2)], [row(3)]],
      pageParams: [undefined, 'c1', 'c2'],
    })
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    await refreshInboxList(qc)

    expect(qc.getQueryData(key)).toEqual({
      pages: [[row(1)]],
      pageParams: [undefined],
    })
    expect(invalidateSpy).toHaveBeenCalledTimes(1)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: [...INBOX_LIST_KEY] })
  })

  it('单页缓存：保持原样且照常 invalidate', async () => {
    const qc = makeClient()
    const key = inboxListKey({})
    const data = { pages: [[row(1)]], pageParams: [undefined] }
    qc.setQueryData(key, data)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    await refreshInboxList(qc)

    expect(qc.getQueryData(key)).toEqual(data)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: [...INBOX_LIST_KEY] })
  })

  it('未初始化缓存：不抛错也不创建查询，仍调用 invalidate', async () => {
    const qc = makeClient()
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    await expect(refreshInboxList(qc)).resolves.toBeUndefined()

    expect(qc.getQueryCache().getAll()).toHaveLength(0)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: [...INBOX_LIST_KEY] })
  })
})

describe('refreshInboxList：与真实 useInboxList 集成', () => {
  it('加载两页后刷新：只多发 1 次第一页请求（cursor undefined）', async () => {
    const page = (offset: number) =>
      Array.from({ length: 50 }, (_, i) => row(offset + i + 1))
    apiMock.listInbox.mockResolvedValueOnce(page(0)).mockResolvedValueOnce(page(50))
    const qc = makeClient()
    const { result } = renderHook(() => useInboxList({}), { wrapper: makeWrapper(qc) })

    await waitFor(() => expect(result.current.data?.pages).toHaveLength(1))
    await act(async () => {
      await result.current.fetchNextPage()
    })
    await waitFor(() => expect(result.current.data?.pages).toHaveLength(2))
    expect(apiMock.listInbox).toHaveBeenCalledTimes(2)

    // 刷新时第一页返回更新后的内容（仍满页，保证后续可翻页）
    apiMock.listInbox.mockResolvedValueOnce(page(0))
    await act(async () => {
      await refreshInboxList(qc)
    })
    await waitFor(() => expect(apiMock.listInbox).toHaveBeenCalledTimes(3))

    expect(qc.getQueryData(inboxListKey({}))).toMatchObject({
      pages: expect.any(Array),
      pageParams: [undefined],
    })
    expect(apiMock.listInbox).toHaveBeenNthCalledWith(
      3,
      expect.objectContaining({ limit: 50, cursor: undefined }),
      expect.anything(),
    )
    // 裁页后重新只保留 1 页，不残留第 2 页
    await waitFor(() => expect(result.current.data?.pages).toHaveLength(1))
  })
})
