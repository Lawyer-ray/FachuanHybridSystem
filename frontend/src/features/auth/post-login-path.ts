/**
 * 「登录成功后回哪一页」—— 自动恢复登录与手动登录共用同一条判据。
 *
 * 来源是 `RequireAuth` 被拒时塞进 `state.from` 的原地址（含 query/hash）。
 * 没有它的话，从 `/projects/42` 掉登录的人登完会落回首页，还得自己再点两下。
 */
import { useLocation } from 'react-router'

import { ROUTES } from '@/app/paths'

/**
 * 校验 `state.from` 可用作跳转目标（纯函数，便于单测）。
 *
 * 只接受**站内绝对路径**：
 * - 必须以单个 `/` 开头：`//evil.com` 是协议相对 URL，浏览器会跳到站外；
 * - 反斜杠同理（部分浏览器把 `/\evil.com` 也解析成站外），`/\t` 这类控制字符也挡掉；
 * - 登录页自己不算目标（否则登完原地打转）。
 */
export function safePostLoginPath(from: unknown): string {
  if (typeof from !== 'string' || !from.startsWith('/')) return ROUTES.home
  if (from.startsWith('//') || from.includes('\\')) return ROUTES.home
  if (from === ROUTES.login || from.startsWith(`${ROUTES.login}?`) || from.startsWith(`${ROUTES.login}#`)) {
    return ROUTES.home
  }
  return from
}

/** 当前应跳转的登录后地址（`RequireAuth` 记录的原地址优先，否则首页） */
export function usePostLoginPath(): string {
  const location = useLocation()
  // react-router 把 `state` 声明成 any（history API 的万能槽）：显式收窄后再取值，
  // 既不把 any 漏进校验函数，也不用 `any` 逃过类型检查
  const state = location.state as { from?: unknown } | null
  return safePostLoginPath(state?.from)
}
