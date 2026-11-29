import type { components } from '@/types/api-schema'

import { contractFolderApi } from './client'

type Schemas = components['schemas']

/**
 * 「从合同文件夹同步」—— 合同文件夹自动捕获（扫描 → 分类 → 确认导入）。
 *
 * ═══ 这套接口是现成的，前端一直没接 ═══
 * admin 那边用 `static/contracts/js/folder_scan.js`（Alpine）实现了同一件事；
 * 这里把端点原样搬到 REST（`apps/contracts/api/folder_scan_api.py`）。
 * 路径同样挂在 `/api/v1/contracts/{id}/folder-scan…`（没有第二个 contracts 段）。
 *
 * ═══ 生命周期（照后端 session 模型）═══
 * 1. `GET latest` 拿最近一次会话：**这是恢复入口**——上一次扫到一半关掉浏览器，
 *    重开弹窗能接着看结果，不会白扫一遍。
 * 2. `POST /folder-scan` 起一次异步扫描（Django-Q 后台跑），返回 session_id。
 * 3. 轮询 `GET /{session_id}` 直到 `status` 不是 `running`（`progress` 0~100）。
 * 4. 可选：`POST /{session_id}/ai-classify` 让 LLM 重判未匹配项的归档归类（又一个异步）。
 * 5. `POST /{session_id}/confirm` 只导入勾选的（`items[].selected`），每条带
 *    `archive_item_code` —— 落到哪个归档清单项由这里决定。
 * 6. `DELETE /sessions` 清空扫描结果（**不影响已导入的材料**）。
 */

export type FolderScanStatus = Schemas['ContractFolderScanStatusOut']
export type FolderScanCandidate = Schemas['ContractFolderScanCandidateOut']
export type FolderScanSubfolders = Schemas['ContractFolderScanSubfolderListOut']
export type FolderScanConfirmItem = Schemas['ContractFolderScanConfirmItemIn']
export type FolderScanWorkLog = Schemas['WorkLogSuggestionOut']

/**
 * 扫描是否还在跑（轮询判据）。
 *
 * 取值照后端 `ContractFolderScanStatus`：pending / running / classifying 是过程中的三种，
 * completed / failed / imported / cancelled 是终态。**别猜词**——少包一个就会让弹窗
 * 在「分类中」那一刻停止轮询，看起来永远转圈。
 */
export function isScanRunning(status: string | undefined): boolean {
  return status === 'pending' || status === 'running' || status === 'classifying'
}

/** 最近一次会话（无会话时后端返回空壳，不是 404） */
export async function getLatestFolderScan(contractId: number): Promise<FolderScanStatus> {
  return contractFolderApi.get(`${contractId}/folder-scan/latest`).json<FolderScanStatus>()
}

/** 可选的扫描范围（合同文件夹下一层子目录；`root_path` 是绑定目录的绝对路径） */
export async function listFolderScanSubfolders(contractId: number): Promise<FolderScanSubfolders> {
  return contractFolderApi.get(`${contractId}/folder-scan/subfolders`).json<FolderScanSubfolders>()
}

/** 起一次扫描。`rescan=false` 复用已有结果，`true` 重新扫盘 */
export async function startFolderScan(
  contractId: number,
  input: { rescan?: boolean; scanSubfolder?: string } = {},
): Promise<{ session_id: string; status: string; task_id: string }> {
  return contractFolderApi
    .post(`${contractId}/folder-scan`, {
      json: { rescan: input.rescan ?? false, scan_subfolder: input.scanSubfolder ?? '' },
    })
    .json<{ session_id: string; status: string; task_id: string }>()
}

/** 轮询一次扫描会话状态（含候选文件、归档项选项、工作日志建议） */
export async function getFolderScanStatus(contractId: number, sessionId: string): Promise<FolderScanStatus> {
  return contractFolderApi.get(`${contractId}/folder-scan/${sessionId}`).json<FolderScanStatus>()
}

/** 对会话里的候选发起 LLM 归类（异步；`scope='all'` 时所有未导入项都重判） */
export async function aiClassifyFolderScan(
  contractId: number,
  sessionId: string,
  input: { modelId?: string; scope?: string } = {},
): Promise<{ session_id: string; status: string; task_id: string }> {
  return contractFolderApi
    .post(`${contractId}/folder-scan/${sessionId}/ai-classify`, {
      json: { model_id: input.modelId ?? '', scope: input.scope ?? 'unmatched' },
    })
    .json<{ session_id: string; status: string; task_id: string }>()
}

/** 确认导入：只处理 `selected=true` 的候选，按其 `archive_item_code` 落进归档清单项 */
export async function confirmFolderScanImport(
  contractId: number,
  sessionId: string,
  items: FolderScanConfirmItem[],
  workLogSuggestions: FolderScanWorkLog[] = [],
): Promise<{ session_id: string; status: string; imported_count: number }> {
  return contractFolderApi
    .post(`${contractId}/folder-scan/${sessionId}/confirm`, {
      json: { items, work_log_suggestions: workLogSuggestions },
    })
    .json<{ session_id: string; status: string; imported_count: number }>()
}

/** 清空扫描会话（「清空结果」）。已导入材料不受影响，后端返回清掉的会话数 */
export async function clearFolderScanSessions(contractId: number): Promise<{ cleared: number }> {
  return contractFolderApi.delete(`${contractId}/folder-scan/sessions`).json<{ cleared: number }>()
}
