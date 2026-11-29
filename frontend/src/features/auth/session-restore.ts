/**
 * 登录态静默恢复 —— 「进 /login 还是直接进系统」的唯一判据实现。
 *
 * ## 为什么需要它
 *
 * 浏览器里只要还留着**有效凭证**，把用户丢回登录表单就是在让人重复劳动：
 * 打开书签里的 `/login`、从 Native 壳重新进来、或者另开一个标签页手打地址，
 * 都会看到「欢迎回来」，还得再输一遍账号密码。而 /login 这条路由本身**不经过**
 * `RequireAuth`，所以在这次改造之前没有任何东西会把已登录的人送进系统。
 *
 * ## 判定顺序（每一步都有它挡的那种真实故障）
 *
 * 1. `hasUsableSession()` —— access 未过期，或 refresh 未过期（30 天）就算有登录态。
 *    只有「两份都过期 / 根本没有」才回表单，顺手把残留的半截凭证清掉。
 * 2. `getUsableAccessToken()` —— access 过期就走共享的**单飞**刷新（/token/refresh，
 *    轮换 + 黑名单语义都在 lib/api 里；这里不另写一份，否则并发刷新会把 refresh 撞黑名单）。
 * 3. `/organization/me` 探活 —— 本地能解出 `exp` 不等于服务端还认（改密码会让 token
 *    失效、账号可能被停用、refresh 可能已进黑名单）。401 才判定失效；网络抖动 / 5xx
 *    一律按「本地凭证有效」放行——断个网就要求重新登录是不可接受的。
 *
 * 「两个人同时有两份有效 token」：同一浏览器只有一份存储槽（`access_token` /
 * `refresh_token` 两个 key），后登录的人把它覆盖掉 ⇒ 槽里躺着的**天然就是最新一次
 * 登录写入的那份**；本模块从不要求用户二选一，也不会因为旧会话的存在而拦下新会话。
 */
import { HTTPError } from 'ky'

import { getUsableAccessToken } from '@/lib/api'
import { clearTokens, getAccessToken, getRefreshToken, hasUsableSession } from '@/lib/token'

import { authApi } from './api'
import { useAuth } from './store'

export type SessionRestoreResult = 'restored' | 'anonymous'

/** 清掉不可用的残留凭证（半截 pair / 双双过期）：否则下次进来又被当成「已登录」 */
function dropStalePair(): void {
  if (getAccessToken() || getRefreshToken()) clearTokens()
}

/**
 * 进入 /login 且省定为匿名时调一次：把「已经进不去系统」的残留凭证清干净。
 *
 * 不清的代价：过期的半截凭证永远躺在 localStorage 里——Native 壳/其它读 token 的
 * 宿主、以及排查问题的人都以为还登录着，下次进 /login 又白跑一轮判定。
 */
export function discardUnusableSession(): void {
  if (!hasUsableSession()) dropStalePair()
}

/**
 * 尝试用本地凭证恢复登录态。
 *
 * `restored` = 已经可以进系统（用户信息尽量补齐）；`anonymous` = 只能走登录表单。
 */
export async function restoreSession(): Promise<SessionRestoreResult> {
  // 整条链路都可能因为**写存储 / 写用户态**抛错（宿主禁用 localStorage、store 订阅方
  // 抛异常）。恢复失败必须是「有结果」而不是 rejected Promise：调用方（LoginRoute）
  // 只等一次落定，reject 会把人永远钉在「正在恢复登录态…」上。
  try {
    if (!hasUsableSession()) {
      dropStalePair()
      return 'anonymous'
    }

    const accessToken = await getUsableAccessToken()
    if (!accessToken) {
      // 拿不到 access 有两种来源，不能一律清：
      // ① 刷新失败 —— lib/api 已 clearTokens()，这里补清「只有 access、没有 refresh」的半截态；
      // ② 跨 tab 租约分支 —— 别的标签页正持租约刷新、本 tab 等 3s 没等到信号，该分支
      //    **明确不动 token**（见 lib/api.ts refreshAccessToken）。那份 pair 可能刚由服务端
      //    签发、仍然有效，清掉会让两个标签页一起静默登出（轮换已开启时再也回不来）。
      // 所以只有「本地确实已无可用登录态」才清。
      if (!hasUsableSession()) dropStalePair()
      return 'anonymous'
    }

    try {
      useAuth.getState().setUser(await authApi.fetchMe(accessToken))
    } catch (error) {
      if (error instanceof HTTPError && error.response.status === 401) {
        // 服务端明确不认这份 token：清干净，表单间不留一个「假已登录」
        clearTokens()
        return 'anonymous'
      }
      // 网络抖动 / 后端 5xx：本地凭证仍然有效，先让人进系统（首个业务请求会照常重试）
      useAuth.getState().setUser({ id: 0, username: '' })
    }
    return 'restored'
  } catch {
    // clearTokens / setUser 自身抛错（存储被宿主禁用、订阅方崩）：按匿名收场，异常不外抛
    return 'anonymous'
  }
}

/**
 * 同一份恢复只跑一次（StrictMode 双挂载 / 并发渲染下不会打两遍 me 请求）。
 *
 * 关键点：in-flight 期间复用同一个 Promise；落定后置空，下次进 /login 才会重新判定。
 */
let inflight: Promise<SessionRestoreResult> | null = null

export function restoreSessionOnce(): Promise<SessionRestoreResult> {
  if (!inflight) {
    inflight = restoreSession().finally(() => {
      inflight = null
    })
  }
  return inflight
}
