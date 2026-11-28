/**
 * 登录态静默恢复单测（node 环境）。
 *
 * 守的是「不该让人重复登录、也不该把失效凭证当成已登录」这两条：
 * - 没有可用凭证 → anonymous（并把残留的半截 pair 清掉）；
 * - access 过期但 refresh 还活着 → 刷新成功后 restored；
 * - 刷新失败 / 服务端 401 → anonymous 且清 token（表单间不留「假已登录」）；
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

  it('刷新失败（拿不到 access）：anonymous 且清 token', async () => {
    hasUsableSessionMock.mockReturnValue(true)
    tokenState.refresh = 'blacklisted-refresh'
    getUsableTokenMock.mockResolvedValue(null)

    await expect(restoreSession()).resolves.toBe('anonymous')
    expect(clearTokensMock).toHaveBeenCalledTimes(1)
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
