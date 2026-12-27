/**
 * material-prep 对外出口单测（node 环境）。
 *
 * 出口只承诺三件事，都写在同一处：
 * 1. resetMaterialPrepState 调用后阅读器状态真的被清空（且先把待存草稿落盘）；
 *    「不进首屏」靠调用方 `lib/reset-client-state` 的动态 import，不靠本桶内部；
 * 2. 收件箱消息内容仍然经出口对外；
 * 3. 首屏专用小出口 `./message-content` 与桶出口是**同一个**组件（首页收件箱卡
 *    走它——桶静态带 DeskPage→pdf.js，会把 pdf 436K 拖进首页 chunk）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const tokenMock = vi.hoisted(() => ({ hasToken: vi.fn(() => true) }))
const persistenceMock = vi.hoisted(() => ({
  flushPendingSave: vi.fn((): Promise<void> | null => null),
  scheduleSave: vi.fn(() => null),
  discardPendingSave: vi.fn(),
}))
vi.mock('@/lib/token', () => tokenMock)
vi.mock('./draft-persistence', () => persistenceMock)

import { InboxMessageContent, resetMaterialPrepState } from './index'
// 首屏专用小出口（首页收件箱卡只能走它，不得走桶：桶静态带 DeskPage→pdf.js）
import { InboxMessageContent as InboxMessageContentEntry } from './message-content'
import { useReader } from './store'

describe('material-prep index 出口', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    tokenMock.hasToken.mockReturnValue(true)
    useReader.getState().resetAll()
    vi.clearAllMocks()
  })

  it('resetMaterialPrepState 清空阅读器会话状态（登出换账号不得残留上一位的材料）', async () => {
    useReader.setState({ openId: 42, assignOpen: true, selPages: [{ mi: 0, p: 0 }] })
    expect(useReader.getState().openId).toBe(42)

    await resetMaterialPrepState()

    expect(useReader.getState().openId).toBeNull()
    expect(useReader.getState().assignOpen).toBe(false)
    expect(useReader.getState().selPages).toEqual([])
    expect(useReader.getState().status).toBe('idle')
  })

  it('复用收件箱消息内容组件（home 不穿透内部目录）', () => {
    expect(typeof InboxMessageContent).toBe('function')
  })

  it('首屏小出口与桶出口是同一个组件（两处各维护一份就会漂移）', () => {
    expect(InboxMessageContentEntry).toBe(InboxMessageContent)
  })

  it('resetMaterialPrepState 返回 Promise（调用方可 await，不阻塞渲染）', async () => {
    await expect(resetMaterialPrepState()).resolves.toBeUndefined()
  })

  /**
   * P3-5：登出前必须先把防抖窗口（450ms）内的最后一次编辑落盘，再丢弃/重置。
   * 顺序反了就是把律师刚改完的字直接丢掉。
   */
  it('凭证仍在时：先 flush 待存草稿，再重置阅读器', async () => {
    await resetMaterialPrepState()
    expect(persistenceMock.flushPendingSave).toHaveBeenCalledTimes(1)
    expect(persistenceMock.discardPendingSave).toHaveBeenCalledTimes(1)
    expect(persistenceMock.flushPendingSave.mock.invocationCallOrder[0]).toBeLessThan(
      persistenceMock.discardPendingSave.mock.invocationCallOrder[0]!,
    )
  })

  it('凭证已清时不发注定 401 的保存（调用方先清了 token 的兜底）', async () => {
    tokenMock.hasToken.mockReturnValue(false)
    await resetMaterialPrepState()
    expect(persistenceMock.flushPendingSave).not.toHaveBeenCalled()
    expect(useReader.getState().openId).toBeNull()
  })

  it('flush 失败不阻断登出清理', async () => {
    persistenceMock.flushPendingSave.mockReturnValueOnce(Promise.reject(new Error('backend down')))
    await expect(resetMaterialPrepState()).resolves.toBeUndefined()
    expect(useReader.getState().status).toBe('idle')
  })
})
