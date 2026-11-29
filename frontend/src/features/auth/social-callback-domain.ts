/**
 * 社交登录回调页的纯逻辑。
 *
 * 从 SocialCallbackPage 抽出来便于单测：纯函数用 node 环境直接测；页面本身的
 * 组件测试见 SocialCallbackPage.dom.test.tsx（文件头 `// @vitest-environment jsdom`
 * + @testing-library/react，本仓 *.dom.test.tsx 的通用写法）。
 */

import { SOCIAL_LOGIN_ERROR_TEXT, type SocialLoginErrorCode } from './constants'
import { isSameOriginPath } from './post-login-path'

/**
 * 只允许站内路径，否则回落首页。
 *
 * `redirect` 直接来自 `window.location.search`（外部真正可控），判据必须与登录后落点
 * 完全一致 —— 否则两处口径一宽一窄，宽的那处就是开放重定向漏洞。
 */
export function sanitizeRedirect(raw: string | null): string {
  return isSameOriginPath(raw) ? raw : '/'
}

/** 把后端回调的 error 参数映射为可读文案；未知错误码统一归一，避免把后端细节透给用户 */
export function resolveCallbackError(error: string | null): string {
  if (!error) return ''
  // hasOwnProperty 而非 in：error 来自 URL 参数，'toString'/'constructor' 这类
  // 原型链键会被 in 误判为已知错误码，透出 undefined 文案
  const code = (
    Object.prototype.hasOwnProperty.call(SOCIAL_LOGIN_ERROR_TEXT, error) ? error : 'exchange_failed'
  ) as SocialLoginErrorCode
  return SOCIAL_LOGIN_ERROR_TEXT[code]
}

/**
 * 在站内路径上追加查询参数，保留原有 query。
 *
 * 回调页拿到的是 redirect=/settings，而绑定成功的标记（bound=feishu）
 * 得一起带给落地页，否则落地页无法区分「刚绑定成功」和「直接进来看看」。
 */
export function withQuery(path: string, params: Record<string, string>): string {
  const [base, search = ''] = path.split('?')
  const query = new URLSearchParams(search)
  for (const [key, value] of Object.entries(params)) {
    query.set(key, value)
  }
  return `${base}?${query.toString()}`
}
