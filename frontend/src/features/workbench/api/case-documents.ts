import { createApiClient } from '@/lib/api'

/**
 * **案件级**文书生成（所函 / 授权委托书 / 全套委托材料）。
 *
 * ═══ 为什么是「案件级」而不是合同级 ═══
 * 所函上写的是「本所接受 XXX 委托，指派 XXX 律师，担任贵院受理的（案号）…一案的代理人」——
 * 案号、法院、审级都是**案件**属性。所以一审、二审、执行各自出一份，不能共用。
 * 对应地，合同级的是「委托合同 / 收费协议」那类，见 `api/archive-preview.ts` 的归档模板。
 *
 * ═══ 端点 ═══
 * 全在 `/api/v1/documents/cases/{case_id}/authorization/…`（`apps/documents/api/`）：
 * 生成即下载（`Content-Disposition: attachment`），前端拿到的是**站点内相对路径**，
 * 必须经 `withDownloadTicket()` 换 60 秒一次性票据再 `window.open`（路由要 JWT，
 * 直接开新标签带不上 Authorization）。
 *
 * 未在界面上启用但已就绪的三个：`package/download`（全套）、`power-of-attorney/{client_id}/download`、
 * `legal-rep-certificate/{client_id}/download`——它们各自需要「选哪个法人」的弹窗，
 * 等有人要再接线，路径留在这里免得下次又去翻后端。
 */
export const documentsApi = createApiClient({ prefix: '/api/v1/documents' })

/** 所函（律师事务所函）：按本案当事人 + 法院 + 案号套模板生成 docx */
export function authorityLetterUrl(caseId: number): string {
  return `/api/v1/documents/cases/${caseId}/authorization/letter/download`
}

/** 全套委托材料（所函 + 授权委托书 + 法定代表人身份证明书…） */
export function authorizationPackageUrl(caseId: number): string {
  return `/api/v1/documents/cases/${caseId}/authorization/package/download`
}

/** 单个当事人的授权委托书 */
export function powerOfAttorneyUrl(caseId: number, clientId: number): string {
  return `/api/v1/documents/cases/${caseId}/authorization/power-of-attorney/${clientId}/download`
}

/** 某个法人当事人的法定代表人身份证明书 */
export function legalRepCertificateUrl(caseId: number, clientId: number): string {
  return `/api/v1/documents/cases/${caseId}/authorization/legal-rep-certificate/${clientId}/download`
}
