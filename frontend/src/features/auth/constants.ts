/**
 * auth 域常量：社交登录错误码与文案、外部资源地址、query key。
 * （此前常量散落在类型文件与组件里，按规范收敛到 constants.ts。）
 */

/** 登录方式的交互形态，后端 /social/providers 下发 */
export type LoginMode = 'redirect' | 'embedded_qr'

/** 扫码面板对外暴露的错误码（后端回调 error 参数的已知取值） */
export type SocialLoginErrorCode =
  | 'no_session'
  | 'invalid_session'
  | 'invalid_state'
  | 'state_expired'
  | 'provider_denied'
  | 'no_code'
  | 'unknown_provider'
  | 'exchange_failed'
  | 'network_error'
  | 'missing_code'
  | 'expired_code'
  // 绑定流程专用：登录只放行已绑定身份，绑定冲突也在这里反馈
  | 'unbound'
  | 'not_bound'
  | 'already_bound'
  | 'provider_occupied'

export const SOCIAL_LOGIN_ERROR_TEXT: Record<SocialLoginErrorCode, string> = {
  no_session: '登录会话已失效，请重新扫码',
  invalid_session: '登录会话异常，请重新扫码',
  invalid_state: '安全校验失败，请重新扫码',
  state_expired: '二维码已过期，请刷新后重试',
  provider_denied: '你取消了授权',
  no_code: '未获取到授权码，请重试',
  unknown_provider: '该登录方式暂不可用',
  exchange_failed: '登录失败，请稍后重试',
  network_error: '网络异常，请检查连接后重试',
  missing_code: '回调参数缺失，请重新扫码',
  expired_code: '授权码已过期，请重新扫码',
  unbound: '该社交账号尚未绑定律师，请先用账号密码登录，再到「账号绑定」完成绑定',
  not_bound: '绑定失败：登录状态已失效，请重新登录后再绑定',
  already_bound: '该社交账号已绑定其他律师，请先让其解绑',
  provider_occupied: '你已绑定该平台的另一个账号，请先解绑再绑定新账号',
}

/** 发起跳转型社交登录失败时的兜底文案（登录页按钮组与绑定页单 Provider 面板共用）。
 *  与 SOCIAL_LOGIN_ERROR_TEXT.unknown_provider 区分：那条是回调/授权码阶段的后端
 *  错误码文案，这条是「点按钮时连授权会话都拿不到」的本地兜底。 */
export const SOCIAL_REDIRECT_FAIL_TEXT = '该登录方式暂不可用，请稍后再试'

/**
 * 飞书扫二维码登录 SDK（官方固定 CDN 地址，版本号钉死在文件名里）。
 *
 * 安全要点：URL 的版本号与下方 SRI 哈希必须成对更新。该脚本从第三方 CDN
 * 动态注入并在页面内执行（可直读 localStorage 里的 JWT），没有 SRI 时 CDN/DNS/TLS
 * 任一环节被投毒即可窃取登录态。飞书若在原 URL 原地替换 1.0.3 文件，浏览器会
 * 按哈希校验直接拒绝执行（fail-closed，面板显示加载失败可重试），这是预期行为。
 * 升级 SDK：换 URL 版本号 → 重新下载核对 sha384 并更新 FEISHU_QR_SDK_SRI → 走 changelog。
 */
export const FEISHU_QR_SDK_URL =
  'https://lf-package-cn.feishucdn.com/obj/feishu-static/lark/passport/qrcode/LarkSSOSDKWebQRCode-1.0.3.js'

/**
 * 飞书 QR SDK 的 Subresource Integrity 摘要（2026-12-30 实测下载核对：
 * content-length 41953、`access-control-allow-origin: *`，可配 `crossOrigin="anonymous"`）。
 * 与 FEISHU_QR_SDK_URL 成对：改 URL 必须同步重算本值。
 */
export const FEISHU_QR_SDK_SRI =
  'sha384-cgHU8YSTJ/hj6owBq6pQekwkgTa+beNFQ7I5zWqs61hLt37lo743p3fzuKnn/nJ3'

/** 账号绑定页的 query key */
export const BINDINGS_KEY = ['social-bindings'] as const
export const CATALOG_KEY = ['social-provider-catalog'] as const

/** 开场动画「已播放过」的 localStorage 记忆键（清缓存即恢复播放） */
export const INTRO_PLAYED_KEY = 'fc.auth.intro-played.v1'
