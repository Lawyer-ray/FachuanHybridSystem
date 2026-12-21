import { saveBlob, filenameFromDisposition } from '@/lib/download'

import type { components } from '@/types/api-schema'

import type { CaseListItem, CaseNumberOut, ReminderOut } from '../types'
import { casesApi, remindersApi } from './client'

type Schemas = components['schemas']

/** 案件独立页（`/cases/:id`）的写操作与就绪度接口。 */

export type CaseReadiness = Schemas['CaseReadinessOut']
export type CaseMaterialStatus = Schemas['MaterialStatusOut']
export type CaseConflictCheck = Schemas['ConflictCheckOut']
export type CaseTemplateBinding = Schemas['TemplateBindingSchema']
export type CaseBindingsResponse = Schemas['BindingsResponseSchema']
export type AvailableCaseTemplate = Schemas['AvailableTemplateSchema']
export type CasePartyRow = Schemas['CasePartyOut']
export type CaseAssignmentRow = Schemas['CaseAssignmentOut']

export interface CaseUpdatePayload {
  name?: string
  status?: 'active' | 'closed'
  is_filed?: boolean
  case_type?: string
  target_amount?: number | null
  preservation_amount?: number | null
  cause_of_action?: string
  current_stage?: string
  effective_date?: string | null
  previous_case_id?: number | null
  group_key?: string
  group_name?: string
}

/** 改案件基本信息 / 状态 / 阶段（PUT /cases/cases/{id}，裸 CaseUpdate；不传的键不动） */
export async function updateCase(caseId: number, payload: CaseUpdatePayload): Promise<CaseListItem> {
  return casesApi.put('cases/' + caseId, { json: payload }).json<CaseListItem>()
}

/** 案件就绪度（起诉条件 / 答辩条件；按 current_stage 自动分流） */
export async function getCaseReadiness(caseId: number): Promise<CaseReadiness> {
  return casesApi.get(`${caseId}/readiness`).json<CaseReadiness>()
}

/** 案件材料齐备度（按阶段自动选槽位：一审 / 二审两套） */
export async function getCaseMaterialStatus(caseId: number): Promise<CaseMaterialStatus> {
  return casesApi.get(`${caseId}/material-status`).json<CaseMaterialStatus>()
}

/** 案件利冲预检（POST，只读判断） */
export async function checkCaseConflict(caseId: number): Promise<CaseConflictCheck> {
  return casesApi.post(`${caseId}/conflict-check`).json<CaseConflictCheck>()
}

/* ---- 案号 ---- */
export async function listCaseNumbers(caseId: number): Promise<CaseNumberOut[]> {
  return casesApi.get('case-numbers', { searchParams: { case_id: String(caseId) } }).json<CaseNumberOut[]>()
}

export async function createCaseNumber(caseId: number, number: string, remarks = ''): Promise<CaseNumberOut> {
  return casesApi.post('case-numbers', { json: { case_id: caseId, number, remarks } }).json<CaseNumberOut>()
}

export async function deleteCaseNumber(numberId: number): Promise<void> {
  await casesApi.delete('case-numbers/' + numberId)
}

/* ---- 案件当事人 ---- */
export async function listCaseParties(caseId: number): Promise<CasePartyRow[]> {
  return casesApi.get('parties', { searchParams: { case_id: String(caseId) } }).json<CasePartyRow[]>()
}

export async function createCaseParty(
  caseId: number,
  clientId: number,
  legalStatus: string,
): Promise<CasePartyRow> {
  return casesApi
    .post('parties', { json: { case_id: caseId, client_id: clientId, legal_status: legalStatus || null } })
    .json<CasePartyRow>()
}

export async function updateCaseParty(partyId: number, legalStatus: string): Promise<CasePartyRow> {
  return casesApi.put('parties/' + partyId, { json: { legal_status: legalStatus } }).json<CasePartyRow>()
}

export async function deleteCaseParty(partyId: number): Promise<void> {
  await casesApi.delete('parties/' + partyId)
}

/* ---- 指派律师 ---- */
export async function deleteCaseAssignment(assignmentId: number): Promise<void> {
  await casesApi.delete('assignments/' + assignmentId)
}

/* ---- 案件模板绑定 / 生成 ---- */
export async function listCaseTemplateBindings(caseId: number): Promise<CaseBindingsResponse> {
  return casesApi.get(`${caseId}/template-bindings`).json<CaseBindingsResponse>()
}

export async function listAvailableCaseTemplates(caseId: number): Promise<AvailableCaseTemplate[]> {
  return casesApi.get(`${caseId}/available-templates`).json<AvailableCaseTemplate[]>()
}

export async function bindCaseTemplate(caseId: number, templateId: number): Promise<CaseTemplateBinding> {
  return casesApi.post(`${caseId}/template-bindings`, { json: { template_id: templateId } }).json<CaseTemplateBinding>()
}

export async function unbindCaseTemplate(caseId: number, bindingId: number): Promise<void> {
  await casesApi.delete(`${caseId}/template-bindings/${bindingId}`)
}

/**
 * 生成模板文书并下载（POST `/{case_id}/generate-template` 返回 docx 字节流）。
 * 需要指定当事人的模板（如法定代表人身份证明书）传 `clientId`；合并授权传 `clientIds`。
 */
export async function generateCaseTemplateDoc(
  caseId: number,
  input: { templateId: number; clientId?: number | null; clientIds?: number[] | null; mode?: string },
): Promise<void> {
  const res = await casesApi.post(`${caseId}/generate-template`, {
    json: {
      template_id: input.templateId,
      ...(input.clientId != null ? { client_id: input.clientId } : {}),
      ...(input.clientIds != null ? { client_ids: input.clientIds } : {}),
      ...(input.mode ? { mode: input.mode } : {}),
    },
    timeout: 120_000,
  })
  const blob = await res.blob()
  const name =
    filenameFromDisposition(res.headers.get('content-disposition'), `案件文书-${input.templateId}.docx`) ||
    `案件文书-${input.templateId}.docx`
  saveBlob(blob, name)
}

/* ---- 日志改 / 删 ---- */
export async function updateCaseLog(logId: number, content: string): Promise<void> {
  await casesApi.put('logs/' + logId, { json: { content } })
}

export async function deleteCaseLog(logId: number): Promise<void> {
  await casesApi.delete('logs/' + logId)
}

/* ---- 提醒完成 / 删除（案件页期限栏用） ---- */
export async function completeCaseReminder(reminderId: number, completed = true): Promise<number> {
  const res = await remindersApi
    .post('complete', { json: { reminder_ids: [reminderId], is_completed: completed } })
    .json<{ updated: number }>()
  return res.updated
}

export async function deleteCaseReminder(reminderId: number): Promise<number> {
  const res = await remindersApi
    .post('delete', { json: { reminder_ids: [reminderId] } })
    .json<{ deleted: number }>()
  return res.deleted
}

export type { ReminderOut }
