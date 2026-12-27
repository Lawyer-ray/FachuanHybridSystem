// @vitest-environment jsdom
/**
 * material-prep 材料包 hooks 单测（jsdom）。
 *
 * mock 只打 api 层（../api 的列表 / 计数 / 上传 / 打标 / 删除 / 重命名），
 * 覆盖：useMaterialPacks（游标分页 infinite query）与 usePackCounts 的查询配置
 * （staleTime / 禁 focus 重拉）与数据透传、四个变更 hook 的参数下推与成功后
 * PACKS_KEY 失效、失败路径不失效。
 */
import { type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    listMaterialPacks: vi.fn(),
    listPackCounts: vi.fn(),
    uploadPack: vi.fn(),
    setPackStatusRemote: vi.fn(),
    deletePack: vi.fn(),
    renamePack: vi.fn(),
  }
})

import {
  PACK_PAGE_SIZE,
  deletePack,
  listMaterialPacks,
  listPackCounts,
  renamePack,
  setPackStatusRemote,
  uploadPack,
} from '../api'
import type { InboxMessage, InboxMessageDetail } from '../types'

import {
  PACKS_KEY,
  useCreatePack,
  useDeletePack,
  useJudgePack,
  useMaterialPacks,
  usePackCounts,
  useRenamePack,
} from './use-material-packs'

const listMock = vi.mocked(listMaterialPacks)
const countsMock = vi.mocked(listPackCounts)
const uploadMock = vi.mocked(uploadPack)
const setStatusMock = vi.mocked(setPackStatusRemote)
const deleteMock = vi.mocked(deletePack)
const renameMock = vi.mocked(renamePack)

function makePack(id: number, subject: string): InboxMessage {
  return {
    id,
    source_name: '手动上传',
    source_type: 'manual_upload',
    subject,
    sender: '',
    recipient: '',
    received_at: '2026-10-01 10:00:00',
    attachments: [],
    has_attachments: true,
    attachment_count: 1,
    uploaded_by_id: null,
    uploaded_by_name: '',
    urgency_tag: '',
    is_read: true,
    upload_link_id: null,
    upload_link_title: '',
    upload_contract_id: null,
    upload_contract_name: '',
    created_at: '2026-10-01 10:00:00',
    status: 'todo',
    segs: 2,
    named: 1,
    pages: 10,
    mats: 1,
    types: ['pdf'],
    compose: '上传',
  }
}

function makeDetail(id: number, subject: string): InboxMessageDetail {
  return {
    ...makePack(id, subject),
    body_text: '',
    body_html: '',
    attachments: [],
    draft_state: {},
  }
}

function setup() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries')
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return { queryClient, invalidateSpy, wrapper }
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('useMaterialPacks 查询', () => {
  it('挂载按 status 拉第一页（limit=50、无 cursor），pages 原样透传', async () => {
    const packs = [makePack(1, '起诉状材料'), makePack(2, '证据材料')]
    listMock.mockResolvedValue(packs)
    const { wrapper } = setup()
    const { result } = renderHook(() => useMaterialPacks('todo'), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(listMock).toHaveBeenCalledTimes(1)
    expect(listMock).toHaveBeenCalledWith(
      { status: 'todo', limit: PACK_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    )
    expect(result.current.data?.pages).toEqual([packs])
    expect(result.current.data?.pages.flat()[0]).toMatchObject({ subject: '起诉状材料', segs: 2, named: 1 })
  })

  it('列表失败：error 就位、data 为 undefined（调用方渲染兜底）', async () => {
    listMock.mockRejectedValue(new Error('后端不可达'))
    const { wrapper } = setup()
    const { result } = renderHook(() => useMaterialPacks('todo'), { wrapper })
    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(result.current.data).toBeUndefined()
    expect(result.current.error).toBeInstanceOf(Error)
  })

  it('满页（50 条）才继续：fetchNextPage 带上一页最后一条的 received_at|id 游标', async () => {
    const fullPage = Array.from({ length: PACK_PAGE_SIZE }, (_, i) =>
      makePack(i + 1, `材料 ${i + 1}`),
    )
    const last = fullPage.at(-1)!
    last.received_at = '2026-10-02 08:30:00'
    listMock
      .mockResolvedValueOnce(fullPage)
      .mockResolvedValueOnce([makePack(PACK_PAGE_SIZE + 1, '第二页材料')])
    const { wrapper } = setup()
    const { result } = renderHook(() => useMaterialPacks('todo'), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(result.current.hasNextPage).toBe(true)

    await act(async () => {
      await result.current.fetchNextPage()
    })
    expect(listMock).toHaveBeenNthCalledWith(
      2,
      { status: 'todo', limit: PACK_PAGE_SIZE, cursor: `${last.received_at}|${last.id}` },
      expect.any(AbortSignal),
    )
    await waitFor(() =>
      expect(result.current.data?.pages.flat()).toHaveLength(PACK_PAGE_SIZE + 1),
    )
    // 第二页不足一页 → 不再有下一页
    expect(result.current.hasNextPage).toBe(false)
  })

  it('不足一页即末页：hasNextPage=false，不会再发下一页请求', async () => {
    const pack = makePack(1, '唯一一页')
    listMock.mockResolvedValue([pack])
    const { wrapper } = setup()
    const { result } = renderHook(() => useMaterialPacks('done'), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(result.current.hasNextPage).toBe(false)
    await act(async () => {
      await result.current.fetchNextPage()
    })
    expect(listMock).toHaveBeenCalledTimes(1)
  })

  it('按 status 分缓存槽：切页签不共用已加载的页', async () => {
    listMock.mockImplementation(async ({ status }) => [makePack(status === 'todo' ? 1 : 2, status)])
    const { wrapper } = setup()
    const { result, rerender } = renderHook(({ status }: { status: 'todo' | 'done' }) => useMaterialPacks(status), {
      wrapper,
      initialProps: { status: 'todo' as 'todo' | 'done' },
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(result.current.data?.pages.flat()[0]?.id).toBe(1)

    rerender({ status: 'done' })
    await waitFor(() => expect(result.current.data?.pages.flat()[0]?.id).toBe(2))
    expect(listMock).toHaveBeenCalledWith(
      { status: 'done', limit: PACK_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    )
  })

  it('查询配置：staleTime 30s、窗口 focus 不重拉（收件箱不频繁变）', async () => {
    const packs = [makePack(1, '材料')]
    listMock.mockResolvedValue(packs)
    const { queryClient, wrapper } = setup()
    const { result } = renderHook(() => useMaterialPacks('todo'), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))

    const query = queryClient.getQueryCache().find({ queryKey: [...PACKS_KEY, 'todo'] })
    // options 的联合类型未暴露 staleTime / refetchOnWindowFocus，按实际配置字段收窄读
    const opts = query?.options as { staleTime?: number; refetchOnWindowFocus?: boolean }
    expect(opts?.staleTime).toBe(30_000)
    expect(opts?.refetchOnWindowFocus).toBe(false)

    // 行为侧验证：聚焦事件不触发第二次请求
    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    await act(async () => {
      await Promise.resolve()
    })
    expect(listMock).toHaveBeenCalledTimes(1)
  })
})

describe('usePackCounts 计数', () => {
  it('走独立计数接口：staleTime 30s、窗口 focus 不重拉，数字原样返回', async () => {
    const counts = { total: 5, todo: 2, done: 2, filed: 1 }
    countsMock.mockResolvedValue(counts)
    const { queryClient, wrapper } = setup()
    const { result } = renderHook(() => usePackCounts(), { wrapper })
    await waitFor(() => expect(result.current.total).toBe(5))
    expect(result.current).toEqual(counts)
    expect(countsMock).toHaveBeenCalledTimes(1)
    expect(countsMock).toHaveBeenCalledWith(expect.any(AbortSignal))

    const query = queryClient.getQueryCache().find({ queryKey: [...PACKS_KEY, 'counts'] })
    const opts = query?.options as { staleTime?: number; refetchOnWindowFocus?: boolean }
    expect(opts?.staleTime).toBe(30_000)
    expect(opts?.refetchOnWindowFocus).toBe(false)

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    await act(async () => {
      await Promise.resolve()
    })
    expect(countsMock).toHaveBeenCalledTimes(1)
  })

  it('计数未到位时返回全 0 缺省值（页签角标不出现 undefined/NaN）', () => {
    countsMock.mockImplementation(() => new Promise(() => {}))
    const { wrapper } = setup()
    const { result } = renderHook(() => usePackCounts(), { wrapper })
    expect(result.current).toEqual({ total: 0, todo: 0, done: 0, filed: 0 })
  })
})

describe('useCreatePack', () => {
  it('mutateAsync 把 File[] 下推 uploadPack，成功后失效 PACKS_KEY', async () => {
    uploadMock.mockResolvedValue(makeDetail(1, '新包'))
    const files = [new File(['a'], 'a.pdf')]
    const { invalidateSpy, wrapper } = setup()
    const { result } = renderHook(() => useCreatePack(), { wrapper })
    await result.current.mutateAsync(files)
    expect(uploadMock).toHaveBeenCalledWith(files)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: PACKS_KEY })
  })

  it('uploadPack 失败：错误向上抛（调用方 toast），不触发失效', async () => {
    uploadMock.mockRejectedValue(new Error('上传超时'))
    const { invalidateSpy, wrapper } = setup()
    const { result } = renderHook(() => useCreatePack(), { wrapper })
    await expect(result.current.mutateAsync([new File(['a'], 'a.pdf')])).rejects.toThrow('上传超时')
    expect(invalidateSpy).not.toHaveBeenCalled()
  })
})

describe('useJudgePack', () => {
  it('打标参数下推 setPackStatusRemote（id / status / assign），成功后失效列表', async () => {
    setStatusMock.mockResolvedValue(undefined)
    const { invalidateSpy, wrapper } = setup()
    const { result } = renderHook(() => useJudgePack(), { wrapper })
    const assign = { target: 'existing' as const, caseId: 9 }
    await result.current.mutateAsync({ id: 3, status: 'done', assign })
    expect(setStatusMock).toHaveBeenCalledWith(3, 'done', assign)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: PACKS_KEY })
  })

  it('返回值附带 invalidate 方法：可手动触发列表失效（远程成功但需强制刷新时）', async () => {
    setStatusMock.mockResolvedValue(undefined)
    const { invalidateSpy, wrapper } = setup()
    const { result } = renderHook(() => useJudgePack(), { wrapper })
    expect(typeof result.current.invalidate).toBe('function')
    act(() => {
      result.current.invalidate()
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: PACKS_KEY })
  })
})

describe('useDeletePack', () => {
  it('删除委托 deletePack(id)，成功后失效列表', async () => {
    deleteMock.mockResolvedValue({ ok: true, message_id: 3 })
    const { invalidateSpy, wrapper } = setup()
    const { result } = renderHook(() => useDeletePack(), { wrapper })
    await result.current.mutateAsync(3)
    expect(deleteMock).toHaveBeenCalledWith(3)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: PACKS_KEY })
  })
})

describe('useRenamePack', () => {
  it('重命名委托 renamePack(id, subject)，成功后失效列表', async () => {
    renameMock.mockResolvedValue({ ok: true, message_id: 3, subject: '新标题' })
    const { invalidateSpy, wrapper } = setup()
    const { result } = renderHook(() => useRenamePack(), { wrapper })
    await result.current.mutateAsync({ id: 3, subject: '新标题' })
    expect(renameMock).toHaveBeenCalledWith(3, '新标题')
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: PACKS_KEY })
  })
})
