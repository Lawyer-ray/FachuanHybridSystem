// @vitest-environment jsdom
/**
 * useTakeoverSession 状态机单测（jsdom）。
 *
 * 覆盖弹窗测试碰不到的生命周期分支：
 * - 多轮长轮询：pollIntervalMs=0 时 poll → poll → status='closed' 停循环；
 * - 轮询失败 → state='failed'；
 * - sendInput 失败 → toast.error(errMessage) 兜底；
 * - close() 调 closeTakeoverSession 并清空状态；
 * - open→false 时关闭已建立会话；
 * - restart() 重新 startTakeoverSession；
 * - StrictMode 双挂载：同一 url 只起一次会话（in-flight 复用）。
 */
import { StrictMode, type ReactNode } from 'react'
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  startTakeoverSession: vi.fn(),
  pollTakeoverFrame: vi.fn(),
  sendTakeoverInput: vi.fn(),
  closeTakeoverSession: vi.fn(),
  getTakeoverSession: vi.fn(),
  listTakeoverSessions: vi.fn(),
  getBrowserCapabilities: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() }))

vi.mock('../api', () => apiMock)
vi.mock('sonner', () => ({ toast: toastMock }))

import { useTakeoverSession } from './use-takeover-session'

const URL_UNDER_TEST = 'https://gsxt.gov.cn/'
const SESSION_ID = 'sid-1'

function frame(over: Record<string, unknown> = {}) {
  return {
    session_id: SESSION_ID,
    status: 'running',
    url: URL_UNDER_TEST,
    title: '公示系统',
    frame_seq: 1,
    frame_jpeg_base64: 'AAAA',
    width: 1280,
    height: 800,
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.startTakeoverSession.mockResolvedValue({
    session_id: SESSION_ID,
    status: 'running',
    url: URL_UNDER_TEST,
  })
  apiMock.pollTakeoverFrame.mockResolvedValue(frame())
  apiMock.sendTakeoverInput.mockResolvedValue({ ok: true, frame_seq: 2 })
  apiMock.closeTakeoverSession.mockResolvedValue({ ok: true })
})

describe('useTakeoverSession：启动与轮询', () => {
  it('open && url 时启动会话；pollIntervalMs=-1 只轮询一次后停（不会无限续）', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.state).toBe('running'))
    await waitFor(() => expect(result.current.frameSrc).toBe('data:image/jpeg;base64,AAAA'))
    expect(result.current.width).toBe(1280)
    expect(result.current.height).toBe(800)
    expect(result.current.title).toBe('公示系统')
    expect(result.current.sessionId).toBe(SESSION_ID)
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledTimes(1)
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledWith(SESSION_ID, 0)
  })

  it('pollIntervalMs=0 时链式续轮询：新帧更新 seq 并在 status=closed 停下', async () => {
    apiMock.pollTakeoverFrame
      .mockResolvedValueOnce(frame({ frame_seq: 1, frame_jpeg_base64: 'AAAA', title: '' }))
      .mockResolvedValueOnce(frame({ frame_seq: 2, frame_jpeg_base64: 'BBBB' }))
      .mockResolvedValueOnce(
        frame({ session_id: SESSION_ID, status: 'closed', frame_seq: 3, frame_jpeg_base64: null }),
      )

    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: 0 }),
    )

    await waitFor(() => expect(result.current.state).toBe('closed'))
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledTimes(3)
    expect(apiMock.pollTakeoverFrame.mock.calls[0]?.[1]).toBe(0)
    expect(apiMock.pollTakeoverFrame.mock.calls[1]?.[1]).toBe(1)
    expect(apiMock.pollTakeoverFrame.mock.calls[2]?.[1]).toBe(2)
    await waitFor(() => expect(result.current.frameSrc).toBe('data:image/jpeg;base64,BBBB'))
  })

  it('轮询抛错 → state=failed 且带错误文案', async () => {
    apiMock.pollTakeoverFrame.mockRejectedValueOnce(new Error('网络异常，取帧失败'))
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.state).toBe('failed'))
    expect(result.current.error).toBe('网络异常，取帧失败')
  })

  it('onTitle 仅在标题变化时调一次（空标题不调）', async () => {
    const onTitle = vi.fn()
    apiMock.pollTakeoverFrame
      .mockResolvedValueOnce(frame({ title: '', frame_seq: 1 }))
      .mockResolvedValueOnce(frame({ title: '新标题', frame_seq: 2 }))
      .mockResolvedValueOnce(frame({ title: '新标题', frame_seq: 3 }))
      .mockResolvedValueOnce(frame({ status: 'closed', title: '新标题', frame_seq: 4 }))

    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: 0, onTitle }),
    )
    await waitFor(() => expect(result.current.state).toBe('closed'))
    expect(onTitle).toHaveBeenCalledTimes(1)
    expect(onTitle).toHaveBeenCalledWith('新标题')
  })
})

describe('useTakeoverSession：关闭 / 重启 / 输入', () => {
  it('close()：调 closeTakeoverSession 并清空帧与状态', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.frameSrc).toBeTruthy())

    await act(async () => {
      await result.current.close()
    })

    expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith(SESSION_ID)
    expect(result.current.state).toBe('closed')
    expect(result.current.sessionId).toBeNull()
    expect(result.current.frameSrc).toBeNull()
  })

  it('close() 无会话时不调 API，仅置状态 closed', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: false, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await act(async () => {
      await result.current.close()
    })
    expect(apiMock.closeTakeoverSession).not.toHaveBeenCalled()
    expect(result.current.state).toBe('closed')
  })

  it('close() 的 API 失败时静默（不抛、不弹 toast）', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.sessionId).toBe(SESSION_ID))
    apiMock.closeTakeoverSession.mockRejectedValueOnce(new Error('boom'))
    await act(async () => {
      await result.current.close()
    })
    expect(toastMock.error).not.toHaveBeenCalled()
  })

  it('open 变 false：清理并关闭已建立的会话', async () => {
    const { result, rerender } = renderHook(
      ({ open }) => useTakeoverSession({ open, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
      { initialProps: { open: true } },
    )
    await waitFor(() => expect(result.current.sessionId).toBe(SESSION_ID))

    rerender({ open: false })

    await waitFor(() => expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith(SESSION_ID))
    expect(result.current.state).toBe('idle')
    expect(result.current.sessionId).toBeNull()
  })

  it('restart()：重新启动会话（第二次 startTakeoverSession）', async () => {
    apiMock.startTakeoverSession
      .mockResolvedValueOnce({ session_id: SESSION_ID, status: 'running', url: URL_UNDER_TEST })
      .mockResolvedValueOnce({ session_id: 'sid-2', status: 'running', url: URL_UNDER_TEST })
    apiMock.pollTakeoverFrame.mockImplementation(async (sid: string) =>
      frame({ session_id: sid, frame_jpeg_base64: 'AAAA' }),
    )

    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.sessionId).toBe(SESSION_ID))

    act(() => {
      result.current.restart()
    })

    await waitFor(() => expect(result.current.sessionId).toBe('sid-2'))
    expect(apiMock.startTakeoverSession).toHaveBeenCalledTimes(2)
    // 旧会话被关闭（由 effect cleanup 触发）
    await waitFor(() => expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith(SESSION_ID))
  })

  it('sendInput 成功透传，失败 toast.error(errMessage)', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.sessionId).toBe(SESSION_ID))

    await act(async () => {
      await result.current.sendInput({ action: 'click', x: 1, y: 2, button: 'left' })
    })
    expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
      action: 'click',
      x: 1,
      y: 2,
      button: 'left',
    })

    apiMock.sendTakeoverInput.mockRejectedValueOnce(new Error('会话已关闭'))
    await act(async () => {
      await result.current.sendInput({ action: 'key', key: 'Enter' })
    })
    expect(toastMock.error).toHaveBeenCalledWith('会话已关闭')
  })

  it('无会话时 sendInput 直接返回，不调 API', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: false, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await act(async () => {
      await result.current.sendInput({ action: 'key', key: 'Enter' })
    })
    expect(apiMock.sendTakeoverInput).not.toHaveBeenCalled()
  })

  it('启动失败 → state=failed 且 error 文案来自 errMessage', async () => {
    apiMock.startTakeoverSession.mockRejectedValueOnce(new Error('启动失败原因'))
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.state).toBe('failed'))
    expect(result.current.error).toBe('启动失败原因')
  })

  it('StrictMode 双挂载：同一 url 只 POST 一次 startTakeoverSession', async () => {
    const wrapper = ({ children }: { children: ReactNode }) => <StrictMode>{children}</StrictMode>
    const { result } = renderHook(
      () => useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
      { wrapper },
    )
    await waitFor(() => expect(result.current.sessionId).toBe(SESSION_ID))
    expect(apiMock.startTakeoverSession).toHaveBeenCalledTimes(1)
  })
})

describe('useTakeoverSession：边界分支', () => {
  it('不传 pollIntervalMs 时测试环境默认只轮询一次（DEFAULT_POLL_INTERVAL_MS=-1）', async () => {
    const { result } = renderHook(() => useTakeoverSession({ open: true, url: URL_UNDER_TEST }))
    await waitFor(() => expect(result.current.frameSrc).toBeTruthy())
    // 给潜在的第二轮一点时间，确认没有自动续
    await new Promise((r) => setTimeout(r, 20))
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledTimes(1)
  })

  it('pollIntervalMs>0 时按间隔续轮询，并在 status=closed 后停', async () => {
    apiMock.pollTakeoverFrame
      .mockResolvedValueOnce(frame({ frame_seq: 1 }))
      .mockResolvedValueOnce(frame({ frame_seq: 2, status: 'closed', frame_jpeg_base64: null }))
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: 5 }),
    )
    await waitFor(() => expect(result.current.state).toBe('closed'))
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledTimes(2)
    expect(apiMock.pollTakeoverFrame.mock.calls[1]?.[1]).toBe(1)
  })

  it('open=true 但 url 为空：不启动，保持 idle', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: '', pollIntervalMs: -1 }),
    )
    expect(apiMock.startTakeoverSession).not.toHaveBeenCalled()
    expect(result.current.state).toBe('idle')
  })

  it('空帧（无 frame_jpeg_base64 / width / height）不覆盖已有字段', async () => {
    apiMock.pollTakeoverFrame
      .mockResolvedValueOnce(frame({ frame_seq: 1 }))
      .mockResolvedValueOnce({
        session_id: SESSION_ID,
        status: 'running',
        url: URL_UNDER_TEST,
        title: '',
        frame_seq: 1,
        frame_jpeg_base64: null,
        width: null,
        height: null,
      })
      .mockResolvedValueOnce(frame({ status: 'closed', frame_seq: 2, frame_jpeg_base64: null }))
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: 0 }),
    )
    await waitFor(() => expect(result.current.state).toBe('closed'))
    expect(result.current.frameSrc).toBe('data:image/jpeg;base64,AAAA')
    expect(result.current.width).toBe(1280)
    expect(result.current.height).toBe(800)
  })

  it('启动在飞时 open→false：落地后自动关闭刚建的会话（不留孤儿）', async () => {
    let resolveStart!: (v: { session_id: string; status: string; url: string }) => void
    apiMock.startTakeoverSession.mockReturnValueOnce(
      new Promise((r) => {
        resolveStart = r
      }),
    )
    const { rerender } = renderHook(
      ({ open }) => useTakeoverSession({ open, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
      { initialProps: { open: true } },
    )
    rerender({ open: false })
    await act(async () => {
      resolveStart({ session_id: 'sid-orphan', status: 'running', url: URL_UNDER_TEST })
    })
    await waitFor(() => expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith('sid-orphan'))
  })

  it('启动在飞时 open→false 且随后 reject：不置 failed、不抛', async () => {
    let rejectStart!: (e: unknown) => void
    apiMock.startTakeoverSession.mockReturnValueOnce(
      new Promise((_r, rej) => {
        rejectStart = rej
      }),
    )
    const { result, rerender } = renderHook(
      ({ open }) => useTakeoverSession({ open, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
      { initialProps: { open: true } },
    )
    rerender({ open: false })
    await act(async () => {
      rejectStart(new Error('late failure'))
    })
    expect(result.current.state).toBe('idle')
  })

  it('close() 在启动在飞时调用：不调 close API（尚未有 id）并置 closed', async () => {
    apiMock.startTakeoverSession.mockReturnValueOnce(new Promise(() => {}))
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await act(async () => {
      await result.current.close()
    })
    expect(apiMock.closeTakeoverSession).not.toHaveBeenCalled()
    expect(result.current.state).toBe('closed')
  })

  it('轮询在飞时卸载：不再 setState（无未处理 rejection）', async () => {
    apiMock.pollTakeoverFrame.mockReturnValueOnce(new Promise(() => {}))
    const { unmount } = renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(apiMock.pollTakeoverFrame).toHaveBeenCalled())
    unmount()
  })
})


describe('useTakeoverSession：sessionId 模式（接已存在的后端会话）', () => {
  it('传入 sessionId 时不调 startTakeoverSession，直接 pollTakeoverFrame 渲染帧', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: '', sessionId: SESSION_ID, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.state).toBe('running'))
    await waitFor(() => expect(result.current.frameSrc).toBe('data:image/jpeg;base64,AAAA'))
    expect(result.current.sessionId).toBe(SESSION_ID)
    expect(apiMock.startTakeoverSession).not.toHaveBeenCalled()
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledWith(SESSION_ID, 0)
  })

  it('sessionId 优先于 url（两者都给也不新建会话）', async () => {
    renderHook(() =>
      useTakeoverSession({ open: true, url: URL_UNDER_TEST, sessionId: SESSION_ID, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(apiMock.pollTakeoverFrame).toHaveBeenCalledWith(SESSION_ID, 0))
    expect(apiMock.startTakeoverSession).not.toHaveBeenCalled()
  })

  it('关闭 / open→false 时调 closeTakeoverSession(sessionId)', async () => {
    const { result, rerender } = renderHook(
      ({ open }) =>
        useTakeoverSession({ open, url: '', sessionId: SESSION_ID, pollIntervalMs: -1 }),
      { initialProps: { open: true } },
    )
    await waitFor(() => expect(result.current.state).toBe('running'))

    rerender({ open: false })
    await waitFor(() => expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith(SESSION_ID))
    expect(result.current.sessionId).toBeNull()
  })

  it('sessionId 模式 sendInput 直接发到该会话', async () => {
    const { result } = renderHook(() =>
      useTakeoverSession({ open: true, url: '', sessionId: SESSION_ID, pollIntervalMs: -1 }),
    )
    await waitFor(() => expect(result.current.state).toBe('running'))
    await act(async () => {
      await result.current.sendInput({ action: 'key', key: 'Enter' })
    })
    expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, { action: 'key', key: 'Enter' })
  })
})
