/**
 * 演示页允许调用的**两个**真实接口，仅此而已。
 *
 * 1. `createDemoSession` / `fetchDemoEvidence`：只作用于 OnlyOffice 的 demo 业务域
 *    （服务端把 docx 复制到 `MEDIA_ROOT/demo-sessions/<sid>/`，不碰任何真实合同）；
 * 2. `verifyForeignLaw`：语义只读的法条核验（POST 但无写库副作用），失败/超时由 UI
 *    显示「离线样例」，绝不假装查到了。
 *
 * 演示数据本身（项目/团队/修订/动态）全部来自 `fixtures.ts`，不走网络。
 */

import { createApiClient } from '@/lib/api'

import type { EvidenceItem } from './types'

let _oo: ReturnType<typeof createApiClient> | null = null
function ooApi() {
  _oo ??= createApiClient({ prefix: '/api/v1/onlyoffice' })
  return _oo
}

let _law: ReturnType<typeof createApiClient> | null = null
function lawApi() {
  _law ??= createApiClient({ prefix: '/api/v1/legal-research/foreign-law' })
  return _law
}

export interface DemoSessionOut {
  sid: string
  file_url: string
  file_name: string
  expires_at: string
}

export async function createDemoSession(): Promise<DemoSessionOut> {
  return ooApi().post('demo-session').json<DemoSessionOut>()
}

export async function fetchDemoEvidence(sid: string): Promise<EvidenceItem[]> {
  if (!sid) return []
  try {
    const res = await ooApi().get(`demo/${encodeURIComponent(sid)}/evidence`).json<{ items: EvidenceItem[] }>()
    return res.items ?? []
  } catch {
    return []
  }
}

export interface ForeignLawTraceStep {
  name: string
  detail?: string
  ok?: boolean
  ms?: number
}

export interface ForeignLawResult {
  ok: boolean
  verdict?: string
  law_title?: string
  section_number?: string
  section_text?: string
  reason?: string
  needs_human?: boolean
  review_reasons?: string[]
  source_url?: string
  /** MCP 调用轨迹（接入 → 登录 → 检索 → 取正文 → 切条款），证明这次是真调 */
  trace?: ForeignLawTraceStep[]
  cached?: boolean
  jury_tokens?: number
}

export const BARLC_THAILAND = 'LAWCOUNTRYTG'

/**
 * 泰国法条核验（真 BARLC）。8 秒超时：演示不能为了等境外站点把节奏拖死；
 * 超时返回 null，由舞台显示「离线样例 · 预置原文」。
 */
export async function verifyForeignLaw(body: {
  law_name: string
  section_number: string
  claim?: string
}): Promise<ForeignLawResult | null> {
  try {
    return await lawApi()
      .post('verify', {
        json: { ...body, country_code: BARLC_THAILAND },
        timeout: 12_000,
      })
      .json<ForeignLawResult>()
  } catch {
    return null
  }
}
