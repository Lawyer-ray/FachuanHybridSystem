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
}

const contractsApi = createApiClient({ prefix: '/api/v1/contracts' })

/** 拉起（或复用）一次扫码登录窗口 */
export function startOaLogin(): Promise<OaLoginStatus> {
  return contractsApi.post('conflicts/oa-login').json<OaLoginStatus>()
}

/** 查询登录进展 */
export function getOaLoginStatus(): Promise<OaLoginStatus> {
  return contractsApi.get('conflicts/oa-login').json<OaLoginStatus>()
}
