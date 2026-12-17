/**
 * 「登录成功后回哪一页」—— 自动恢复登录与手动登录共用同一条判据。
 *
 * 来源是 `RequireAuth` 被拒时塞进 `state.from` 的原地址（含 query/hash）。
 * 没有它的话，从 `/projects/42` 掉登录的人登完会落回首页，还得自己再点两下。
 */
import { useLocation } from 'react-router'

import { ROUTES } from '@/app/paths'

/**
 * 「站内绝对路径」的唯一判据 —— **所有**把外部字符串丢给 navigate 的地方共用这一份。
 *
 * 为什么必须共用：`state.from`（`RequireAuth` 记录的地址）与社交回调页的 `?redirect=`
 * （直接取自 `window.location.search`，是真正外部可控的）是同一类输入。各写一份判据，
 * 弱的那份就是开放重定向：抽出来之前 `sanitizeRedirect` 只挡 `//`，漏了 `/\evil.com`。
 *
 * 只接受**站内绝对路径**：
 * - 必须以单个 `/` 开头：`//evil.com` 是协议相对 URL，浏览器会跳到站外；
 * - 反斜杠同理（部分浏览器把 `/\evil.com` 也解析成站外），`/\t` 这类控制字符也挡掉；
 * - 登录页自己不算目标（否则登完原地打转）。
 */
export function isSameOriginPath(path: unknown): path is string {
  if (typeof path !== 'string' || !path.startsWith('/')) return false
  // 浏览器解析 URL 前会剥除 tab/换行等控制字符：`/\t/evil.com` 等价 `//evil.com`
  for (let i = 0; i < path.length; i += 1) {
    const code = path.charCodeAt(i)
    if (code < 0x20 || code === 0x7f) return false
  }
  if (path.startsWith('//') || path.includes('\\')) return false
  if (path === ROUTES.login || path.startsWith(`${ROUTES.login}?`) || path.startsWith(`${ROUTES.login}#`)) {
    return false
  }
  return true
}

/** 校验 `state.from` 可用作跳转目标（纯函数，便于单测）；不可用一律回首页。 */
export function safePostLoginPath(from: unknown): string {
  return isSameOriginPath(from) ? from : ROUTES.home
}

/** 当前应跳转的登录后地址（`RequireAuth` 记录的原地址优先，否则首页） */
export function usePostLoginPath(): string {
  const location = useLocation()
  // react-router 把 `state` 声明成 any（history API 的万能槽）：显式收窄后再取值，
  // 既不把 any 漏进校验函数，也不用 `any` 逃过类型检查
  const state = location.state as { from?: unknown } | null
  return safePostLoginPath(state?.from)
}
