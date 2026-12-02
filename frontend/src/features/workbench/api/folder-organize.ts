/**
 * 合同文件夹「预处理 + AI 整理」（`/api/v1/contracts/{id}/folder-organize/*`）。
 *
 * 两段式，和 `ContractScanAIClassifyService` 同一套路：
 * - `plan`**只读**：后端读文件、取正文（docx/pdf 本地解析）、问模型，回一列建议；
 * - `apply` 才落盘：只执行律师勾过的那几条（改名 / 建子目录 / 移动）。
 *
 * 为什么不在前端拼提示词、直接调模型：正文解析在服务端（PyMuPDF / OOXML），
 * 模型凭证也在服务端；前端只负责让人**看见并勾选**，不做业务判断。
 */

import type { FolderOrganizeApplyOut, FolderOrganizePlanOut } from '../types'
import { contractFolderApi } from './client'

export type OrganizeItem = FolderOrganizePlanOut['items'][number]

/** 一条整理建议的交回形态（律师可能改过名字或改了归档目录） */
export interface OrganizeApplyItem {
  subpath: string
  new_name: string
  target_subpath: string
}

export async function planFolderOrganize(
  contractId: number,
  subpath: string,
  maxFiles = 30,
): Promise<FolderOrganizePlanOut> {
  return contractFolderApi
    .post(`${contractId}/folder-organize/plan`, { json: { subpath, max_files: maxFiles } })
    .json<FolderOrganizePlanOut>()
}

export async function applyFolderOrganize(
  contractId: number,
  items: OrganizeApplyItem[],
  /** 同时写同名 `.md` 旁注（界面上默认勾选；正文由服务端重新从原件提取） */
  writeMarkdown = true,
): Promise<FolderOrganizeApplyOut> {
  return contractFolderApi
    .post(`${contractId}/folder-organize/apply`, { json: { items, write_markdown: writeMarkdown } })
    .json<FolderOrganizeApplyOut>()
}
