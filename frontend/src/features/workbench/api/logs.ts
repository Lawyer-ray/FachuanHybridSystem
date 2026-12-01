/**
 * 项目事项日志（常法「服务事项」）：`/contracts/contracts/{id}/logs` 的前端契约。
 *
 * **事项 = 一条记录，不是目录**：诉讼那边是同构的 `CaseLog`（挂案件、由「邮件往来」
 * 目录扫成日志）。常法没有案件，所以挂到合同上。往来素材统一进合同根下的
 * 「邮件往来」目录（第一次记事项时按根层最大序号 +1 自动建），产物仍由律师
 * 自己建在办案下——不因为"记了一笔"就多出一个空夹。
 */

import { contractsApi } from './client'

export interface ContractLogRow {
  id: number
  event_date: string
  title: string
  content: string
  /** 邮件往来导入时记录的来源子目录（手填为空串） */
  source_subfolder: string
  actor_name: string
  created_at: string
}

export interface ContractLogInput {
  event_date: string
  title: string
  content?: string
  source_subfolder?: string
}

export async function listContractLogs(contractId: number, limit = 200): Promise<ContractLogRow[]> {
  const res = await contractsApi
    .get(`contracts/${contractId}/logs`, { searchParams: { limit } })
    .json<{ logs: ContractLogRow[] }>()
  return res.logs ?? []
}

export async function createContractLog(contractId: number, input: ContractLogInput): Promise<ContractLogRow> {
  return contractsApi
    .post(`contracts/${contractId}/logs`, {
      json: { content: '', source_subfolder: '', ...input },
    })
    .json<ContractLogRow>()
}

/** 改一条：日期 / 事项 / 内容（来源子目录不跟改——那是磁盘事实） */
export async function updateContractLog(
  contractId: number,
  logId: number,
  input: Omit<ContractLogInput, 'source_subfolder'>,
): Promise<ContractLogRow> {
  return contractsApi.put(`contracts/${contractId}/logs/${logId}`, { json: input }).json<ContractLogRow>()
}

/** 删一条：只删记录，不动磁盘上的往来素材 */
export async function deleteContractLog(contractId: number, logId: number): Promise<void> {
  await contractsApi.delete(`contracts/${contractId}/logs/${logId}`)
}
