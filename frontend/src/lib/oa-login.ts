/**
 * 律所 OA 扫码登录：两个端点 + 状态类型。
 *
 * 为什么放在 `lib/`：workbench（新建项目 / 项目编辑的利冲预查）与 party（当事人 360
 * 的利冲检查）都要「登录态失效 → 拉起扫码 → 登完自动重查」这一条链。放在任一 feature
 * 里都必然要被另一个 feature 深层 import，而 party 与 workbench 之间已存在反向依赖
 * （PartiesSection 用 PartyLink），互相 import 会成环。
 *
 * 后端契约不变：`POST /conflicts/oa-login` 拉起（或复用）一次有头浏览器窗口，
 * `GET` 轮询进展。
 */

import { createApiClient } from '@/lib/api'

export interface OaLoginStatus {
  state: 'idle' | 'running' | 'success' | 'failed'
  message: string
  updated_at: number
  /**
   * 二维码截帧的 base64（无 `data:` 前缀）。
   *
   * 后端跑的是**无头**浏览器：二维码从页面里截出来，由前端直接渲染，律师在网页上
   * 扫码即可。走状态轮询而不是单开一个图片 URL，是因为 `<img src>` 带不上
   * Authorization 头——免鉴权的图片端点等于把 OA 登录入口公开。
   */
  qr_png?: string | null
}

/** 拼成可以直接塞进 `<img src>` 的 data URL；没有二维码时返回 null */
export function qrDataUrl(status: OaLoginStatus | null): string | null {
  const raw = status?.qr_png
  return raw ? `data:image/png;base64,${raw}` : null
}

const contractsApi = createApiClient({ prefix: '/api/v1/contracts' })

/**
 * 拉起（或复用）一次扫码登录。
 *
 * - `refresh`：二维码看不清时重截一张（后端不重启浏览器）；
 * - `restart`：**放弃当前会话重来**。卡在「一直在转圈、二维码没出来」时用它。
 */
export function startOaLogin(
  opts: { refresh?: boolean; restart?: boolean } = {},
): Promise<OaLoginStatus> {
  const searchParams: Record<string, string> = {}
  if (opts.refresh) searchParams.refresh = 'true'
  if (opts.restart) searchParams.restart = 'true'
  return contractsApi
    .post('conflicts/oa-login', Object.keys(searchParams).length ? { searchParams } : undefined)
    .json<OaLoginStatus>()
}

/** 查询登录进展 */
export function getOaLoginStatus(): Promise<OaLoginStatus> {
  return contractsApi.get('conflicts/oa-login').json<OaLoginStatus>()
}
