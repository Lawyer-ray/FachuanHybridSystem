/**
 * Auth Feature API：简单的用户名/密码登录，拿 JWT。
 */
import { HTTPError } from 'ky'
import { api, API_BASE_URL, createAnonymousClient } from '@/lib/api'
import { errMessage } from '@/lib/errors'
import { setTokens, type TokenPair } from '@/lib/token'
import type { components } from '@/types/api-schema'
import type { LoginRequest, RegisterRequest, RegisterResponse, User } from './types'

/** POST /token/pair 的响应（生成物）；含 username 冗余字段，存侧只取 access/refresh（TokenPair） */
type TokenPairResponse = components['schemas']['TokenObtainPairOutputSchema']

/** 登录端点用的匿名客户端（登录前没有 JWT，也别让 401 处理把用户甩进重定向环） */
const anonymousClient = createAnonymousClient()

export const authApi = {
  /**
   * 拉当前登录用户（GET /organization/me）。
   *
   * 显式传 accessToken 并走**匿名客户端**：登录页恢复登录态时手里那份 token 还在
   * 校验中，若用 `api` 默认客户端，401 会命中全局兜底（`resetAllClientState` +
   * `kickToLogin`，在 /login 上表现为整页 reload）——而这里只想拿到「失效」这个
   * 事实，好在原地退回登录表单。失败抛错，语义由调用方决定。
   */
  async fetchMe(accessToken: string): Promise<User> {
    return anonymousClient
      .get(`${API_BASE_URL}/organization/me`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      })
      .json<User>()
  },

  /**
   * 注册账号（POST /organization/register，匿名 + 后端限流）。
   *
   * 响应是业务信封：`requires_approval=true` 表示后续用户待管理员审批；
   * 首位用户会直接激活（`requires_approval=false`），由注册页接着走登录。
   * 网络 / HTTP 错误统一收敛成 `success:false`，文案口径与登录一致。
   */
  async register(data: RegisterRequest): Promise<RegisterResponse> {
    try {
      return await anonymousClient
        .post(`${API_BASE_URL}/organization/register`, { json: data })
        .json<RegisterResponse>()
    } catch (e) {
      return {
        success: false,
        requires_approval: true,
        setup_in_progress: false,
        message: errMessage(e, '注册失败，请检查网络后重试'),
      }
    }
  },

  async login(data: LoginRequest): Promise<{ success: boolean; user?: User; message?: string }> {
    let tokenPair: TokenPairResponse
    try {
      tokenPair = await anonymousClient.post(`${API_BASE_URL}/token/pair`, { json: data }).json<TokenPairResponse>()
    } catch (e) {
      // 401 才是「账号密码不对」；500 / 断网 / 超时另给文案，别一概说成密码错
      if (e instanceof HTTPError && e.response.status === 401) {
        return { success: false, message: '用户名或密码错误' }
      }
      return { success: false, message: errMessage(e, '登录失败，请检查网络后重试') }
    }
    setTokens(tokenPair satisfies TokenPair)
    try {
      // 走带鉴权的 api 客户端：刚落的 token 若已临近过期，它会在请求头前静默续期
      const user = await api.get('organization/me').json<User>()
      return { success: true, user }
    } catch {
      // 有 token 即已登录；me 接口偶发失败不阻塞登录，用户名由 AppNavbar 稍后补拉
      return { success: true }
    }
  },
}
