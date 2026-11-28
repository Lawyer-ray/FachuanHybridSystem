/**
 * JWT Token 管理
 * 处理 access token 和 refresh token 的存储、获取、刷新
 */

const ACCESS_TOKEN_KEY = 'access_token'
const REFRESH_TOKEN_KEY = 'refresh_token'

/**
 * Token 响应类型
 */
export interface TokenPair {
  access: string
  refresh: string
}

/**
 * 获取 access token
 */
export function getAccessToken(): string | null {
  return localStorage.getItem(ACCESS_TOKEN_KEY)
}

/**
 * 获取 refresh token
 */
export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_TOKEN_KEY)
}

/**
 * 保存 token pair
 */
export function setTokens(tokens: TokenPair): void {
  localStorage.setItem(ACCESS_TOKEN_KEY, tokens.access)
  localStorage.setItem(REFRESH_TOKEN_KEY, tokens.refresh)

  // 通知 macOS Native 应用（如果在 WebView 中运行）
  notifyNativeAuth(tokens)
}

/**
 * 通知 macOS Native 应用 Token 已更新
 * 仅在 macOS WebView 环境中生效
 */
function notifyNativeAuth(tokens: TokenPair): void {
  try {
    // 检查是否在 macOS WebView 环境中
    const webkit = (window as unknown as { webkit?: { messageHandlers?: { nativeAuth?: { postMessage: (msg: unknown) => void } } } }).webkit
    if (webkit?.messageHandlers?.nativeAuth) {
      webkit.messageHandlers.nativeAuth.postMessage({
        type: 'tokenUpdate',
        access: tokens.access,
        refresh: tokens.refresh,
      })
    }
  } catch {
    // 静默忽略错误（非 Native 环境）
  }
}

/**
 * 清除所有 token
 */
export function clearTokens(): void {
  localStorage.removeItem(ACCESS_TOKEN_KEY)
  localStorage.removeItem(REFRESH_TOKEN_KEY)

  // 通知 macOS Native 应用用户已登出
  notifyNativeLogout()
}

/**
 * 通知 macOS Native 应用用户已登出
 */
function notifyNativeLogout(): void {
  try {
    const webkit = (window as unknown as { webkit?: { messageHandlers?: { nativeAuth?: { postMessage: (msg: unknown) => void } } } }).webkit
    if (webkit?.messageHandlers?.nativeAuth) {
      webkit.messageHandlers.nativeAuth.postMessage({
        type: 'logout',
      })
    }
  } catch {
    // 静默忽略错误
  }
}

/**
 * 检查**是否有** token 字符串（不校验有效期、也不看 refresh）。
 *
 * 只做「存过没有」的粗判（宿主注入、测试桩）；**判断能不能进系统请用
 * `hasUsableSession()`**——只看存在性会把早就过期的字符串当成登录态。
 */
export function hasToken(): boolean {
  return !!getAccessToken()
}

/**
 * 解析 JWT token payload（不验证签名）
 */
function parseJwtPayload(token: string): Record<string, unknown> | null {
  try {
    const base64Url = token.split('.')[1]
    if (!base64Url) return null // 不是三段式 JWT，无需进 try 里的解码链
    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/')
    const jsonPayload = decodeURIComponent(
      atob(base64)
        .split('')
        .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
        .join('')
    )
    // JSON.parse 返回 any，收窄成本函数声明的 payload 类型
    return JSON.parse(jsonPayload) as Record<string, unknown>
  } catch {
    return null
  }
}

/**
 * 检查 token 是否过期
 */
export function isTokenExpired(token: string): boolean {
  const payload = parseJwtPayload(token)
  if (!payload || typeof payload.exp !== 'number') {
    return true
  }
  // 提前 30 秒认为过期，避免边界情况
  return Date.now() >= (payload.exp - 30) * 1000
}

/**
 * 取 JWT 的签发时间 `iat`（毫秒）。解析不出（非 JWT / 无 iat）时返回 null。
 *
 * 用途：同一浏览器先后登录过两个人时，两份 token 都各自有效，`iat` 更大的那份是
 * **最近一次登录**——「用最新的 token 直接登录」的判据就是它。
 */
export function getTokenIssuedAt(token: string): number | null {
  const payload = parseJwtPayload(token)
  const iat = payload?.iat
  return typeof iat === 'number' ? iat * 1000 : null
}

/**
 * refresh token 是否仍可用（存在且未过期）。
 *
 * refresh 也是 JWT（带 exp，默认 30 天），所以「access 过期」不等于「登录态过期」：
 * 只要它没到期，一次静默刷新就能拿回可用的 access。
 */
export function hasUsableRefreshToken(): boolean {
  const refresh = getRefreshToken()
  return !!refresh && !isTokenExpired(refresh)
}

/**
 * 是否持有「进得去系统」的登录态 —— 登录页免重登、路由守卫都用它做判据。
 *
 * - access 未过期 → 直接可用；
 * - access 过期但 refresh 未过期 → 静默续期后可用（api 层 `/token/refresh` 已实现）；
 * - 两者都没有/都已过期 → false（此时才该要求重新登录）。
 */
export function hasUsableSession(): boolean {
  const access = getAccessToken()
  if (access && !isTokenExpired(access)) return true
  return hasUsableRefreshToken()
}

/**
 * 检查 access token 是否需要刷新
 */
export function shouldRefreshToken(): boolean {
  const token = getAccessToken()
  if (!token) return false
  return isTokenExpired(token)
}

/**
 * 带鉴权的链接地址助手（<a href> / <img src> / iframe 等带不上请求头的场景）。
 *
 * **安全审计 M-2**：后端已不再接受 `?token=<JWT>`——完整 JWT 会落入 nginx
 * access log / 浏览器历史 / Referer 头，拿到即等于拿到身份。改为换取
 * **60 秒一次性下载票据**拼 `?ticket=`（实现见 lib/download-ticket.ts，
 * 单独成模块以避免 token → api → token 的循环依赖）。
 *
 * 因此本函数是**异步**的：需要一次带头请求去换票据，调用点必须先 await。
 */
export async function withAuthToken(path: string): Promise<string> {
  const { withDownloadTicket } = await import('./download-ticket')
  return withDownloadTicket(path)
}
