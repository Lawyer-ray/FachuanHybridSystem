// @vitest-environment jsdom
/**
 * use-inbox-events：`/inbox/events` SSE 订阅的解析、静默退避重连与卸载清理。
 *
 * 测试环境默认 `MODE='test'` 会让 hook 直接 return（jsdom 不建长连接），
 * 所以每个用例先 `vi.stubEnv('MODE', 'development')` 打开真实逻辑，再 mock
 * `fetch` 返回受控 `ReadableStream`；重连定时器用 fake timers 逐拍推进。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({ getApiBaseUrl: vi.fn(() => 'https://api.test/api/v1') }))
const tokenMock = vi.hoisted(() => ({
  getAccessToken: vi.fn<() => string | null>(() => 'jwt-token'),
}))
const toastMock = vi.hoisted(() => ({ info: vi.fn() }))
const inboxApiMock = vi.hoisted(() => ({
  INBOX_LIST_KEY: ['inbox-list'] as const,
  INBOX_COUNTS_KEY: ['inbox-counts'] as const,
  INBOX_SOURCES_KEY: ['inbox-sources'] as const,
}))

vi.mock('@/lib/api', () => apiMock)
vi.mock('@/lib/token', () => tokenMock)
vi.mock('sonner', () => ({ toast: toastMock }))
vi.mock('../api', () => inboxApiMock)

import { useInboxEvents } from './use-inbox-events'

const encoder = new TextEncoder()
const fetchMock = vi.fn<typeof fetch>()

/** 把一组 SSE 文本块包成真实 Response（body 为 ReadableStream，可任意分片） */
function sseResponse(chunks: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
  return new Response(body, { status: 200 })
}

function setup(enabled?: boolean) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries')
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const utils = renderHook(() => useInboxEvents(enabled), { wrapper })
  return { ...utils, invalidateSpy }
}

/** 只冲微任务 + 当前时刻到期的 timer，不推进时间 */
async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
}

/** 推进 fake timers 指定毫秒并冲刷微任务 */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  fetchMock.mockReset()
  tokenMock.getAccessToken.mockReturnValue('jwt-token')
  apiMock.getApiBaseUrl.mockReturnValue('https://api.test/api/v1')
  vi.stubEnv('MODE', 'development')
  vi.stubGlobal('fetch', fetchMock)
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe('use-inbox-events：入口守卫', () => {
  it('enabled=false：不发起 fetch，也不安排重连', async () => {
    const { invalidateSpy } = setup(false)
    await flush()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(invalidateSpy).not.toHaveBeenCalled()
    await advance(10_000)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('MODE=test：测试环境默认直接 return，不建长连接', async () => {
    vi.stubEnv('MODE', 'test')
    setup()
    await flush()

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('fetch 不是函数：early return，不创建 AbortController', async () => {
    const AbortCtor = vi.fn()
    vi.stubGlobal('fetch', undefined)
    vi.stubGlobal('AbortController', AbortCtor)
    setup(true)
    await flush()

    expect(AbortCtor).not.toHaveBeenCalled()
  })

  it('AbortController 缺失：early return，不发 fetch', async () => {
    vi.stubGlobal('AbortController', undefined)
    setup(true)
    await flush()

    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('use-inbox-events：连接与鉴权头', () => {
  it('有 token：请求 `${base}/inbox/events` 并带 Bearer 头，卸载后不再重连', async () => {
    fetchMock.mockResolvedValueOnce(sseResponse([]))
    const { unmount } = setup(true)
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('https://api.test/api/v1/inbox/events')
    expect(init?.credentials).toBe('same-origin')
    expect(init?.headers).toEqual({
      Accept: 'text/event-stream',
      Authorization: 'Bearer jwt-token',
    })
    expect(init?.signal).toBeInstanceOf(AbortSignal)

    // 流正常结束会安排 3s 后重连；卸载必须清掉 timer
    unmount()
    await advance(3_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('无 token：只带 Accept 头，不带 Authorization', async () => {
    tokenMock.getAccessToken.mockReturnValue(null)
    fetchMock.mockResolvedValueOnce(sseResponse([]))
    const { unmount } = setup(true)
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [, init] = fetchMock.mock.calls[0]!
    expect(init?.headers).toEqual({ Accept: 'text/event-stream' })
    unmount()
  })
})

describe('use-inbox-events：SSE 事件解析', () => {
  it('event: inbox + new_messages：invalidate 三个 key 并 toast 新邮件数', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse(['event: inbox\ndata: {"event":"new_messages","new_count":2}\n\n']),
    )
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(invalidateSpy).toHaveBeenCalledTimes(4)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['inbox-list'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['inbox-counts'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['inbox-sources'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['home-inbox'] })
    expect(toastMock.info).toHaveBeenCalledWith('收到 2 封新邮件')
    unmount()
  })

  it('new_messages 的 new_count 为 0 或缺失：仍刷新三处但不 toast', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse([
        'event: inbox\ndata: {"event":"new_messages","new_count":0}\n\n',
        'event: inbox\ndata: {"event":"new_messages"}\n\n',
      ]),
    )
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(invalidateSpy).toHaveBeenCalledTimes(8)
    expect(toastMock.info).not.toHaveBeenCalled()
    unmount()
  })

  it('sync_done 与 sync_failed：只刷新 INBOX_SOURCES_KEY', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse([
        'event: inbox\ndata: {"event":"sync_done"}\n\n',
        'event: inbox\ndata: {"event":"sync_failed","error":"mail down"}\n\n',
      ]),
    )
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(invalidateSpy).toHaveBeenCalledTimes(2)
    expect(invalidateSpy).toHaveBeenNthCalledWith(1, { queryKey: ['inbox-sources'] })
    expect(invalidateSpy).toHaveBeenNthCalledWith(2, { queryKey: ['inbox-sources'] })
    expect(toastMock.info).not.toHaveBeenCalled()
    unmount()
  })

  it('非法 JSON、非 inbox 事件名、无 data 行与未知事件：均静默忽略', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse([
        ': keep-alive\n\n',
        'event: heartbeat\ndata: {"event":"new_messages","new_count":5}\n\n',
        'event: inbox\n\n',
        'event: inbox\ndata: {not-json}\n\n',
        'event: inbox\ndata: {"event":"mystery"}\n\n',
        'event: inbox\ndata: {}\n\n',
        'data: {"event":"sync_done"}\n\n',
      ]),
    )
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(invalidateSpy).not.toHaveBeenCalled()
    expect(toastMock.info).not.toHaveBeenCalled()
    unmount()
  })

  it('多行 data 按 SSE 规范用换行拼接后解析', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse(['event: inbox\ndata: {"event":"new_messages",\ndata: "new_count":3}\n\n']),
    )
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(invalidateSpy).toHaveBeenCalledTimes(4)
    expect(toastMock.info).toHaveBeenCalledWith('收到 3 封新邮件')
    unmount()
  })
})

describe('use-inbox-events：跨 chunk 缓冲', () => {
  it('半个 JSON 跨块、分隔符跨块、同块多事件与尾部事件都能正确解析', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse([
        'event: inbox\ndata: {"event":"new_mess',
        'ages","new_count":2}\n',
        '\nevent: inbox\ndata: {"event":"sync_done"}\n\nevent: inbox\ndata: {"event":"new_messages","new_count":4}\n\n',
        'event: inbox\ndata: {"event":"sync_failed","error":"mail down"}\n\n',
      ]),
    )
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(toastMock.info.mock.calls.map((c) => c[0])).toEqual([
      '收到 2 封新邮件',
      '收到 4 封新邮件',
    ])
    // 两条 new_messages × 4 个 key + sync_done / sync_failed 各 1 个
    expect(invalidateSpy).toHaveBeenCalledTimes(10)
    unmount()
  })
})

describe('use-inbox-events：静默退避与重连', () => {
  it('HTTP 非 ok：不 toast，3s 后重连，第二次成功照常处理事件', async () => {
    fetchMock
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(sseResponse(['event: inbox\ndata: {"event":"sync_done"}\n\n']))
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(toastMock.info).not.toHaveBeenCalled()
    expect(invalidateSpy).not.toHaveBeenCalled()

    await advance(3_000)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['inbox-sources'] })
    expect(toastMock.info).not.toHaveBeenCalled()
    unmount()
  })

  it('HTTP 200 但 res.body 为空：同样进入静默退避并重连', async () => {
    fetchMock
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(sseResponse(['event: inbox\ndata: {"event":"sync_done"}\n\n']))
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(toastMock.info).not.toHaveBeenCalled()

    await advance(3_000)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['inbox-sources'] })
    unmount()
  })

  it('reader.read 抛错：静默退避，3s 后重连', async () => {
    const broken = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.error(new Error('stream broken'))
      },
    })
    fetchMock
      .mockResolvedValueOnce(new Response(broken, { status: 200 }))
      .mockResolvedValueOnce(sseResponse(['event: inbox\ndata: {"event":"sync_done"}\n\n']))
    const { invalidateSpy, unmount } = setup(true)
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(toastMock.info).not.toHaveBeenCalled()

    await advance(3_000)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['inbox-sources'] })
    unmount()
  })

  it('连续失败按指数退避（3s → 6s），连接成功后重置回 3s', async () => {
    fetchMock
      .mockResolvedValueOnce(new Response(null, { status: 500 }))
      .mockResolvedValueOnce(new Response(null, { status: 500 }))
      .mockResolvedValueOnce(sseResponse([]))
      .mockResolvedValueOnce(sseResponse([]))
    const { unmount } = setup(true)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    await advance(3_000)
    expect(fetchMock).toHaveBeenCalledTimes(2)

    // 第二次失败：退避翻倍到 6s，只过 3s 时不得重连
    await advance(3_000)
    expect(fetchMock).toHaveBeenCalledTimes(2)

    await advance(3_000)
    expect(fetchMock).toHaveBeenCalledTimes(3)

    // 第三次成功（流结束）：backoff 已重置为 3s
    await advance(3_000)
    expect(fetchMock).toHaveBeenCalledTimes(4)
    unmount()
  })
})

describe('use-inbox-events：卸载清理', () => {
  it('进行中的连接：卸载调用 abort，且不再安排重连', async () => {
    let aborted = false
    fetchMock.mockImplementation(async (_input, init) => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          init?.signal?.addEventListener('abort', () => {
            aborted = true
            controller.error(new DOMException('Aborted', 'AbortError'))
          })
        },
      })
      return new Response(body, { status: 200 })
    })

    const { unmount } = setup(true)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(aborted).toBe(false)

    unmount()
    expect(aborted).toBe(true)
    await flush()

    // 没有安排新的重连 timer
    await advance(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('已结束的流：卸载清掉重连 timer，推进时间不再发新 fetch', async () => {
    fetchMock.mockResolvedValueOnce(
      sseResponse(['event: inbox\ndata: {"event":"sync_done"}\n\n']),
    )
    const { unmount } = setup(true)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    unmount()
    await advance(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('卸载后迟到的一块数据：循环下一拍发现 disposed，不再重连', async () => {
    let streamCtrl!: ReadableStreamDefaultController<Uint8Array>
    fetchMock.mockImplementationOnce(async () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          streamCtrl = controller
        },
      })
      return new Response(body, { status: 200 })
    })

    const { unmount } = setup(true)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    unmount()
    // 流不响应 abort：卸载后迟到一块，read 返回后 while 检查 disposed 直接退出
    streamCtrl.enqueue(encoder.encode(': late\n\n'))
    await flush()

    await advance(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
