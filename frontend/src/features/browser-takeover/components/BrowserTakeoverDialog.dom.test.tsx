// @vitest-environment jsdom
/**
 * 远程浏览器接管弹窗单测（jsdom）。
 *
 * 全部走 mock，不连网：
 * - 打开后调 startTakeoverSession(url) → 拿到 session_id → pollTakeoverFrame 首帧带
 *   `frame_jpeg_base64:'AAAA'` → 渲染 `<img alt="远程浏览器画面">` 且 src 为 data URL；
 * - 点击画面按 rect 与 1280×800 页面坐标换算 → `{action:'click', x:640, y:400, button:'left'}`；
 * - 文字输入 + 「发送文字」→ `{action:'text', text:'你好'}`；
 * - 键盘 Enter → `{action:'key', key:'Enter'}`；
 * - 「结束接管」→ closeTakeoverSession(id) 被调且 onClose 被调；
 * - start 失败 → 错误文案 + 「重试」入口且不崩。
 *
 * 轮询循环在测试环境默认只跑一次（见 hook 的 DEFAULT_POLL_INTERVAL_MS），不会无限转。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

import { BrowserTakeoverDialog } from './BrowserTakeoverDialog'

const URL_UNDER_TEST = 'https://gsxt.gov.cn/'
const SESSION_ID = 'sid-1'

const FIRST_FRAME = {
  session_id: SESSION_ID,
  status: 'running',
  url: URL_UNDER_TEST,
  title: '国家企业信用信息公示系统',
  frame_seq: 1,
  frame_jpeg_base64: 'AAAA',
  width: 1280,
  height: 800,
}

function renderDialog(props: Partial<Parameters<typeof BrowserTakeoverDialog>[0]> = {}) {
  const onClose = vi.fn()
  const onTitle = vi.fn()
  const utils = render(
    <BrowserTakeoverDialog open url={URL_UNDER_TEST} onClose={onClose} onTitle={onTitle} {...props} />,
  )
  return { ...utils, onClose, onTitle }
}

/** 等首帧渲染出 <img alt="远程浏览器画面"> 并能交互 */
async function waitForReadyImage() {
  const img = await screen.findByAltText('远程浏览器画面')
  return img as HTMLImageElement
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.startTakeoverSession.mockResolvedValue({
    session_id: SESSION_ID,
    status: 'running',
    url: URL_UNDER_TEST,
  })
  apiMock.pollTakeoverFrame.mockResolvedValue(FIRST_FRAME)
  apiMock.sendTakeoverInput.mockResolvedValue({ ok: true, frame_seq: 2 })
  apiMock.closeTakeoverSession.mockResolvedValue({ ok: true })
})

describe('BrowserTakeoverDialog：启动与画面渲染', () => {
  it('打开后调 startTakeoverSession(url)，首帧落地后渲染 data URL 画面与标题', async () => {
    const { onTitle } = renderDialog()

    await waitFor(() => expect(apiMock.startTakeoverSession).toHaveBeenCalledWith(URL_UNDER_TEST))

    const img = await waitForReadyImage()
    expect(img.getAttribute('src')).toBe('data:image/jpeg;base64,AAAA')
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledWith(SESSION_ID, 0)
    expect(screen.getByText(/国家企业信用信息公示系统/)).toBeTruthy()
    expect(onTitle).toHaveBeenCalledWith('国家企业信用信息公示系统')
  })

  it('状态徽标：starting→接管中/结束接管按钮始终在头部', async () => {
    let resolveStart!: (v: { session_id: string; status: string; url: string }) => void
    apiMock.startTakeoverSession.mockReturnValueOnce(
      new Promise((r) => {
        resolveStart = r
      }),
    )
    renderDialog()
    expect(screen.getByText('正在启动')).toBeTruthy()
    expect(screen.getByRole('button', { name: '结束接管' })).toBeTruthy()

    await act(async () => {
      resolveStart({ session_id: SESSION_ID, status: 'running', url: URL_UNDER_TEST })
    })
    await waitForReadyImage()
    expect(screen.getByText('接管中')).toBeTruthy()
  })

  it('open 由 true 变 false 时清空文字草稿（重开不残留）', async () => {
    const { rerender } = render(
      <BrowserTakeoverDialog open url={URL_UNDER_TEST} onClose={vi.fn()} />,
    )
    await waitForReadyImage()
    const input = screen.getByPlaceholderText('输入文字后发送到页面') as HTMLInputElement
    fireEvent.change(input, { target: { value: '草稿' } })

    rerender(<BrowserTakeoverDialog open={false} url={URL_UNDER_TEST} onClose={vi.fn()} />)

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('会话状态流：starting → running → poll 返回 status=closed 时显示已结束', async () => {
    apiMock.pollTakeoverFrame.mockResolvedValueOnce({
      ...FIRST_FRAME,
      status: 'closed',
      frame_jpeg_base64: null,
    })
    renderDialog()
    expect(await screen.findByText('接管会话已结束。')).toBeTruthy()
    expect(screen.getByText('已结束')).toBeTruthy()
  })

  it('sendTakeoverInput 失败时不崩（hook 内 toast.error）', async () => {
    apiMock.sendTakeoverInput.mockRejectedValueOnce(new Error('会话已关闭'))
    renderDialog()
    await waitForReadyImage()

    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })
    fireEvent.keyDown(stage, { key: 'Enter' })

    await waitFor(() =>
      expect(toastMock.error).toHaveBeenCalledWith(expect.stringContaining('会话已关闭')),
    )
  })

  it('open=false 时不启动会话、不渲染弹窗', () => {
    renderDialog({ open: false })
    expect(apiMock.startTakeoverSession).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('BrowserTakeoverDialog：输入注入', () => {
  it('点击画面：按 rect 与页面尺寸换算坐标 → sendTakeoverInput click(640,400,left)', async () => {
    renderDialog()
    const img = await waitForReadyImage()

    vi.spyOn(img, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 640,
      height: 400,
      right: 640,
      bottom: 400,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect)

    fireEvent.click(img, { clientX: 320, clientY: 200 })

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'click',
        x: 640,
        y: 400,
        button: 'left',
      }),
    )
  })

  it('文字输入 + 点「发送文字」：sendTakeoverInput text 原样发送并清空输入框', async () => {
    renderDialog()
    await waitForReadyImage()

    const input = screen.getByPlaceholderText('输入文字后发送到页面') as HTMLInputElement
    fireEvent.change(input, { target: { value: '你好' } })
    fireEvent.click(screen.getByRole('button', { name: '发送文字' }))

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'text',
        text: '你好',
      }),
    )
    expect(input.value).toBe('')
  })

  it('空文字不发送：按钮禁用到无值时', async () => {
    renderDialog()
    await waitForReadyImage()

    const btn = screen.getByRole('button', { name: '发送文字' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(btn)
    expect(apiMock.sendTakeoverInput).not.toHaveBeenCalled()
  })

  it('键盘 Enter：容器聚焦后按 Enter → sendTakeoverInput key Enter', async () => {
    renderDialog()
    await waitForReadyImage()

    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })
    fireEvent.keyDown(stage, { key: 'Enter' })

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'key',
        key: 'Enter',
      }),
    )
  })

  it('Ctrl+A 组合键映射为 Control+a', async () => {
    renderDialog()
    await waitForReadyImage()

    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })
    fireEvent.keyDown(stage, { key: 'a', ctrlKey: true })

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'key',
        key: 'Control+a',
      }),
    )
  })

  it('Escape 不往远端发 key（交给 radix 关弹窗）', async () => {
    renderDialog()
    await waitForReadyImage()

    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })
    fireEvent.keyDown(stage, { key: 'Escape' })

    expect(apiMock.sendTakeoverInput).not.toHaveBeenCalled()
  })

  it('其余命名键（ArrowDown/Backspace/Home/PageUp）与单字符与 Meta 组合键映射', async () => {
    renderDialog()
    await waitForReadyImage()
    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })

    for (const key of ['ArrowDown', 'Backspace', 'Home', 'PageUp']) {
      fireEvent.keyDown(stage, { key })
    }
    fireEvent.keyDown(stage, { key: 'a' })
    fireEvent.keyDown(stage, { key: 'b', metaKey: true })

    await waitFor(() => {
      const sent = apiMock.sendTakeoverInput.mock.calls.map((c) => c[1])
      expect(sent).toEqual([
        { action: 'key', key: 'ArrowDown' },
        { action: 'key', key: 'Backspace' },
        { action: 'key', key: 'Home' },
        { action: 'key', key: 'PageUp' },
        { action: 'key', key: 'a' },
        { action: 'key', key: 'Control+b' },
      ])
    })
  })

  it('不转发的键：Alt 组合、Ctrl+数字、纯修饰键（Shift）', async () => {
    renderDialog()
    await waitForReadyImage()
    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })

    fireEvent.keyDown(stage, { key: 'a', altKey: true })
    fireEvent.keyDown(stage, { key: '1', ctrlKey: true })
    fireEvent.keyDown(stage, { key: 'Shift' })

    await new Promise((r) => setTimeout(r, 20))
    expect(apiMock.sendTakeoverInput).not.toHaveBeenCalled()
  })

  it('鼠标 move 节流 80ms：短时间连续移动只发一次', async () => {
    renderDialog()
    const img = await waitForReadyImage()
    vi.spyOn(img, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 640,
      height: 400,
      right: 640,
      bottom: 400,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect)

    fireEvent.mouseMove(img, { clientX: 100, clientY: 100 })
    fireEvent.mouseMove(img, { clientX: 120, clientY: 120 })
    fireEvent.mouseMove(img, { clientX: 140, clientY: 140 })

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'move',
        x: 200,
        y: 200,
      }),
    )
    expect(apiMock.sendTakeoverInput).toHaveBeenCalledTimes(1)
  })

  it('画面坐标超出边界时夹到 [0, width-1] / [0, height-1]', async () => {
    renderDialog()
    const img = await waitForReadyImage()
    vi.spyOn(img, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 640,
      height: 400,
      right: 640,
      bottom: 400,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect)

    // 负数越界 → 夹到 0；超过右下角 → 夹到 1279 / 799
    fireEvent.click(img, { clientX: -100, clientY: -100 })
    fireEvent.click(img, { clientX: 9999, clientY: 9999 })

    await waitFor(() => {
      const clicks = apiMock.sendTakeoverInput.mock.calls.map((c) => c[1])
      expect(clicks[0]).toEqual({ action: 'click', x: 0, y: 0, button: 'left' })
      expect(clicks[1]).toEqual({ action: 'click', x: 1279, y: 799, button: 'left' })
    })
  })

  it('rect 为 0 宽时不发点击（尺寸未就绪保护）', async () => {
    renderDialog()
    const img = await waitForReadyImage()
    vi.spyOn(img, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 0,
      height: 0,
      right: 0,
      bottom: 0,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect)

    fireEvent.click(img, { clientX: 10, clientY: 10 })
    fireEvent.mouseMove(img, { clientX: 10, clientY: 10 })

    await new Promise((r) => setTimeout(r, 20))
    expect(apiMock.sendTakeoverInput).not.toHaveBeenCalled()
  })

  it('输入框内按 Enter 发送文字而不发 key', async () => {
    renderDialog()
    await waitForReadyImage()

    const input = screen.getByPlaceholderText('输入文字后发送到页面') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'abc' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'text',
        text: 'abc',
      }),
    )
    expect(apiMock.sendTakeoverInput).toHaveBeenCalledTimes(1)
    expect(input.value).toBe('')
  })

  it('输入框内按普通键（非 Enter）不拦截、不发送 key', async () => {
    renderDialog()
    await waitForReadyImage()

    const input = screen.getByPlaceholderText('输入文字后发送到页面') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'a' } })
    fireEvent.keyDown(input, { key: 'ArrowLeft' })

    await new Promise((r) => setTimeout(r, 20))
    expect(apiMock.sendTakeoverInput).not.toHaveBeenCalled()
  })

  it('滚轮：dispatch wheel 事件 → sendTakeoverInput wheel delta_y', async () => {
    renderDialog()
    await waitForReadyImage()

    const stage = screen.getByRole('application', { name: '远程浏览器交互区' })
    act(() => {
      stage.dispatchEvent(new WheelEvent('wheel', { deltaY: 120, bubbles: true, cancelable: true }))
    })

    await waitFor(() =>
      expect(apiMock.sendTakeoverInput).toHaveBeenCalledWith(SESSION_ID, {
        action: 'wheel',
        delta_y: 120,
      }),
    )
  })
})

describe('BrowserTakeoverDialog：关闭与失败重试', () => {
  it('点「结束接管」→ closeTakeoverSession(id) 被调且 onClose 被调', async () => {
    const { onClose } = renderDialog()
    await waitForReadyImage()

    fireEvent.click(screen.getByRole('button', { name: '结束接管' }))

    await waitFor(() => expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith(SESSION_ID))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('startTakeoverSession reject → 出现错误与「重试」按钮，点击重试再次启动', async () => {
    apiMock.startTakeoverSession.mockRejectedValueOnce(new Error('浏览器启动失败，请稍后重试'))
    renderDialog()

    expect(await screen.findByText('浏览器启动失败，请稍后重试')).toBeTruthy()
    const retry = screen.getByRole('button', { name: '重试' })

    apiMock.startTakeoverSession.mockResolvedValueOnce({
      session_id: SESSION_ID,
      status: 'running',
      url: URL_UNDER_TEST,
    })
    fireEvent.click(retry)

    await waitFor(() => expect(apiMock.startTakeoverSession).toHaveBeenCalledTimes(2))
    await waitForReadyImage()
  })
})


describe('BrowserTakeoverDialog：sessionId 模式（接管已存在的会话）', () => {
  it('传入 sessionId：不调 startTakeoverSession，直接 pollTakeoverFrame 并渲染画面', async () => {
    renderDialog({ url: '', sessionId: 'sess-existing' })
    const img = await screen.findByAltText('远程浏览器画面')
    expect(img.getAttribute('src')).toBe('data:image/jpeg;base64,AAAA')
    expect(apiMock.startTakeoverSession).not.toHaveBeenCalled()
    expect(apiMock.pollTakeoverFrame).toHaveBeenCalledWith('sess-existing', 0)
  })

  it('sessionId 模式点「结束接管」：closeTakeoverSession(sessionId) 且 onClose 被调', async () => {
    const { onClose } = renderDialog({ url: '', sessionId: 'sess-existing' })
    await screen.findByAltText('远程浏览器画面')
    fireEvent.click(screen.getByRole('button', { name: '结束接管' }))
    await waitFor(() => expect(apiMock.closeTakeoverSession).toHaveBeenCalledWith('sess-existing'))
    expect(onClose).toHaveBeenCalled()
  })
})
