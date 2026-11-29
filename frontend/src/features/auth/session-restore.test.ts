/**
 * 登录态静默恢复单测（node 环境）。
 *
 * 守的是「不该让人重复登录、也不该把失效凭证当成已登录」这两条：
 * - 没有可用凭证 → anonymous（并把残留的半截 pair 清掉）；
 * - access 过期但 refresh 还活着 → 刷新成功后 restored；
 * - 刷新失败 / 服务端 401 → anonymous 且清 token（表单间不留「假已登录」）；
 * - 拿不到 access 但本地登录态仍可用（别的标签页正持租约刷新）→ **不清** token，只回 anonymous；
 * - 清 token / 写用户态抛错 → 也是 anonymous（不把异常抛给调用方）；
 * - 网络抖动（非 401）→ restored 放行（断网不该逼人重输密码）。
 *
 * mock 边界：@/lib/token（存储）、@/lib/api（单飞刷新）、./api（me）、./store（用户态）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { FakeHTTPError } = vi.hoisted(() => {
  class FakeHTTPError extends Error {
    response: { status: number }
    constructor(status: number) {
      super(`Request failed with status code ${status}`)
      this.name = 'HTTPError'
      this.response = { status }
    }
  }
  return { FakeHTTPError }
})

const { tokenState, hasUsableSessionMock, clearTokensMock, getUsableTokenMock, fetchMeMock, setUserMock } =
  vi.hoisted(() => ({
    tokenState: { access: null as string | null, refresh: null as string | null },
    hasUsableSessionMock: vi.fn(),
    clearTokensMock: vi.fn(),
    getUsableTokenMock: vi.fn(),
    fetchMeMock: vi.fn(),
    setUserMock: vi.fn(),
  }))

vi.mock('ky', () => ({ HTTPError: FakeHTTPError }))
vi.mock('@/lib/token', () => ({
  hasUsableSession: hasUsableSessionMock,
  getAccessToken: () => tokenState.access,
  getRefreshToken: () => tokenState.refresh,
  clearTokens: clearTokensMock,
}))
vi.mock('@/lib/api', () => ({ getUsableAccessToken: getUsableTokenMock }))
vi.mock('./api', () => ({ authApi: { fetchMe: fetchMeMock } }))
vi.mock('./store', () => ({ useAuth: { getState: () => ({ setUser: setUserMock }) } }))

import { restoreSession, restoreSessionOnce } from './session-restore'

beforeEach(() => {
  vi.clearAllMocks()
  tokenState.access = null
  tokenState.refresh = null
})

describe('restoreSession：没有可用登录态', () => {
  it('干净匿名态：直接 anonymous，不去清任何东西', async () => {
    hasUsableSessionMock.mockReturnValue(false)
    await expect(restoreSession()).resolves.toBe('anonymous')
    expect(clearTokensMock).not.toHaveBeenCalled()
    expect(fetchMeMock).not.toHaveBeenCalled()
  })

  it('有残渣（半截 pair / 双双过期）：anonymous，且把 token 清干净', async () => {
    hasUsableSessionMock.mockReturnValue(false)
    tokenState.access = 'expired-access'
    tokenState.refresh = 'expired-refresh'
    await expect(restoreSession()).resolves.toBe('anonymous')
    expect(clearTokensMock).toHaveBeenCalledTimes(1)
  })
})

describe('restoreSession：有可用登录态', () => {
  it('续期/取到 access 后探活成功：restored 并回填用户', async () => {
    hasUsableSessionMock.mockReturnValue(true)
    getUsableTokenMock.mockResolvedValue('fresh-access')
    fetchMeMock.mockResolvedValue({ id: 7, username: 'wang' })

    await expect(restoreSession()).resolves.toBe('restored')
    expect(getUsableTokenMock).toHaveBeenCalledTimes(1)
    expect(fetchMeMock).toHaveBeenCalledWith('fresh-access')
    expect(setUserMock).toHaveBeenCalledWith({ id: 7, username: 'wang' })
    expect(clearTokensMock).not.toHaveBeenCalled()
  })

  it('刷新失败（拿不到 access）：anonymous 且清掉残留的 refresh', async () => {
    // 真实链路里刷新失败时 lib/api 已经 clearTokens()，所以「清残渣前」的第二次判定为 false；
    // 桩按这个顺序给：入口判定 true → 刷新失败后 false
    hasUsableSessionMock.mockReturnValueOnce(true).mockReturnValue(false)
    tokenState.refresh = 'blacklisted-refresh'
    getUsableTokenMock.mockResolvedValue(null)

    await expect(restoreSession()).resolves.toBe('anonymous')
    expect(clearTokensMock).toHaveBeenCalledTimes(1)
    expect(fetchMeMock).not.toHaveBeenCalled()
  })

  it('别的标签页正持租约刷新、本 tab 等超时：拿不到 access 但本地登录态仍可用 → 不清 token', async () => {
    // lib/api 的跨 tab 租约分支返回 null 且**不动 token**：那份 pair 可能刚由服务端签发、
    // 仍然有效。按「返 null 就清」处理，两个标签页会被一起静默登出（轮换已开启回不来）
    hasUsableSessionMock.mockReturnValue(true)
    tokenState.refresh = 'just-rotated-refresh'
    getUsableTokenMock.mockResolvedValue(null)

    await expect(restoreSession()).resolves.toBe('anonymous')
    expect(clearTokensMock).not.toHaveBeenCalled()
    expect(fetchMeMock).not.toHaveBeenCalled()
  })

  it('服务端 401：判定失效 → anonymous + 清 token（不当成已登录）', async () => {
    hasUsableSessionMock.mockReturnValue(true)
    getUsableTokenMock.mockResolvedValue('revoked-access')
    fetchMeMock.mockRejectedValue(new FakeHTTPError(401))

    await expect(restoreSession()).resolves.toBe('anonymous')
    expect(clearTokensMock).toHaveBeenCalledTimes(1)
  })

  it('网络抖动/5xx：本地凭证仍有效 → restored（断网不逼人重输密码）', async () => {
    hasUsableSessionMock.mockReturnValue(true)
    getUsableTokenMock.mockResolvedValue('valid-access')
    fetchMeMock.mockRejectedValue(new FakeHTTPError(503))

    await expect(restoreSession()).resolves.toBe('restored')
    expect(setUserMock).toHaveBeenCalledWith({ id: 0, username: '' })
    expect(clearTokensMock).not.toHaveBeenCalled()
  })
})

describe('restoreSession：异常不外抛（reject 会把人钉在「正在恢复登录态…」上）', () => {
  it('清 token 抛错（宿主禁用 localStorage）：anonymous 而不是抛出', async () => {
    hasUsableSessionMock.mockReturnValue(false)
    tokenState.access = 'expired-access'
    clearTokensMock.mockImplementationOnce(() => {
      throw new Error('SecurityError: storage denied')
    })

    await expect(restoreSession()).resolves.toBe('anonymous')
  })

  it('写用户态抛错（store 订阅方崩）：anonymous 而不是抛出', async () => {
    hasUsableSessionMock.mockReturnValue(true)
    getUsableTokenMock.mockResolvedValue('valid-access')
    fetchMeMock.mockRejectedValue(new FakeHTTPError(503))
    setUserMock.mockImplementationOnce(() => {
      throw new Error('subscriber boom')
    })

    await expect(restoreSession()).resolves.toBe('anonymous')
  })
})

describe('restoreSessionOnce：并发/StrictMode 双挂载只跑一次', () => {
  it('同时调用两次共享同一个 Promise，me 只请求一次', async () => {
    hasUsableSessionMock.mockReturnValue(true)
    getUsableTokenMock.mockResolvedValue('fresh-access')
    fetchMeMock.mockResolvedValue({ id: 1, username: 'a' })

    const [a, b] = await Promise.all([restoreSessionOnce(), restoreSessionOnce()])
    expect([a, b]).toEqual(['restored', 'restored'])
    expect(fetchMeMock).toHaveBeenCalledTimes(1)
  })
})
