/**
 * 项目级客户上传链接（/api/v1/inbox/upload-links）。
 *
 * 与材料预处理页的链接共用同一后端端点；本文件是 workbench 侧的轻封装，
 * 不跨 feature 深引 material-prep 的内部 API 文件。新增 `folder_mode` 后，
 * 项目页生成的链接会把文件直接写进合同文件夹（可选子目录），不进收件箱。
 */

import { createApiClient } from '@/lib/api'
import type { components } from '@/types/api-schema'

export type UploadLinkRow = components['schemas']['UploadLinkOut']
export type UploadLinkCreated = components['schemas']['UploadLinkCreatedOut']

let _api: ReturnType<typeof createApiClient> | null = null
function inboxApi() {
  _api ??= createApiClient({ prefix: '/api/v1/inbox' })
  return _api
}

export async function createProjectUploadLink(payload: {
  title: string
  note?: string
  client_name?: string
  contract_id: number
  expires_days?: number
  target_subpath?: string
}): Promise<UploadLinkCreated> {
  return inboxApi()
    .post('upload-links', {
      json: { ...payload, folder_mode: true },
    })
    .json<UploadLinkCreated>()
}

/** 该项目的项目文件夹链接（列表端点返回本人全部；这里按合同 + folder_mode 过滤） */
export async function listProjectUploadLinks(contractId: number): Promise<UploadLinkRow[]> {
  const rows = await inboxApi().get('upload-links').json<UploadLinkRow[]>()
  return rows.filter((r) => r.contract_id === contractId && r.folder_mode)
}

export async function revokeProjectUploadLink(id: number): Promise<UploadLinkRow> {
  return inboxApi().post(`upload-links/${id}/revoke`).json<UploadLinkRow>()
}

/** 客户分享 URL：公开页 /u/:token（公网/内网各自成立） */
export function buildUploadShareUrl(token: string): string {
  return `${window.location.origin}/u/${token}`
}
