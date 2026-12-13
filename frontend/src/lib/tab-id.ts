/**
 * 浏览器标签页级稳定标识（sessionStorage 隔离，不跨标签页共享）。
 *
 * 供 `lib/api`（写入 X-Fachuan-Tab-Id 请求头）与 `features/insight`（焦点探针）
 * 共用，使服务端 API 事件与前端焦点事件能准确归并到同一个浏览器标签页。
 */

const TAB_ID_STORAGE_KEY = 'fachuan:insight:tab-id'

function generateTabId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `tab-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function getOrCreateTabId(): string {
  if (typeof sessionStorage === 'undefined') {
    return ''
  }
  try {
    const existing = sessionStorage.getItem(TAB_ID_STORAGE_KEY)
    if (existing) {
      return existing
    }
    const created = generateTabId()
    sessionStorage.setItem(TAB_ID_STORAGE_KEY, created)
    return created
  } catch {
    return ''
  }
}
