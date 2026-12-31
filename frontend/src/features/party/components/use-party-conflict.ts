/**
 * 当事人 360 的利冲检查入口。
 *
 * 为什么不复用 `features/workbench/api/conflict.ts`：本批次的 `party/api.ts` 是
 * 只读契约，而 `contractsApi` 属于 workbench 的私有客户端；跨 feature 引它会把
 * 两个域的请求层绑在一起。这里用同一份 `createApiClient` 前缀就地发一次，
 * 入参与 workbench 那份保持一致（`names` + `side` + 可选 `contract_id`）。
 *
 * 失败**绝不返回 none**：没查成把「没查成」显示成「无冲突」，等于把风险提示
 * 变成免责声明。任何失败都降级为 `unknown`，由界面写明「无法判定 ≠ 无冲突」。
 */

import { useCallback, useState } from 'react'

import { createApiClient } from '@/lib/api'
import { errMessage } from '@/lib/errors'
import type { Tone } from '@/lib/tone'

/** 后端判定引擎的五档（多一档要回来同步这里的文案与色） */
export type ConflictVerdict = 'block' | 'approve' | 'review' | 'none' | 'unknown'

/** 本次检查站哪一边：当事人是我方 → 委托人；对方 → 对方的代理人 */
export type ConflictSide = 'PRINCIPAL' | 'OPPOSING'

/** OA 里的一条历史案件（字段与后端返回同形，前端不重算归属） */
export interface ConflictHit {
  role: string
  project_name: string
  project_no: string
  customer_name: string
  status: string
  status_open: boolean
  manager_name: string
  relation: string
  apptype: string
  card_no: string
  /** 负责人就是查利冲的人本人（老后端没有这个字段） */
  manager_is_me?: boolean
  /** 负责人是查看者同律师团队成员（业务团队不参与；老后端没有这个字段） */
  manager_is_teammate?: boolean
}

export interface PartyConflictResult {
  verdict: ConflictVerdict
  advice: string
  total: number
  hits: ConflictHit[]
  /** 非 null = 这次是降级结论（超时 / OA 未登录 / 后端报错），原因原样透出 */
  degraded_reason: string | null
  /**
   * 失败原因是「OA 登录态失效」：界面别只给一句说明，要给可执行动作
   * （拉起扫码登录 → 登完自动重查）。律师看到「请重新扫码登录」却找不到扫码入口，
   * 等于把结论变成了死胡同。
   */
  needs_oa_login: boolean
}

interface VerdictView {
  label: string
  tone: Tone
  advice: string
}

/** 五档唯一映射：徽标文案、颜色、兜底建议都从这里取，页面不再写第二份 */
export const CONFLICT_VERDICT: Record<ConflictVerdict, VerdictView> = {
  block: {
    label: '冲突',
    tone: 'red',
    advice: '有在办冲突，不能接：先走 OA 利冲审批，通过前不要接触对方当事人。',
  },
  approve: {
    label: '需审批',
    tone: 'purple',
    advice: '命中已结案案件，仍需审批：提交利冲审批通过后再推进。',
  },
  review: {
    label: '待核对',
    tone: 'yellow',
    advice: '命中同名或关联记录，逐条核对与本所既有客户/案件是否真的对立。',
  },
  none: {
    label: '无冲突',
    tone: 'green',
    advice: '未发现冲突。正式结论仍以 OA 立项申请里的利冲审批为准。',
  },
  unknown: {
    label: '无法判定',
    tone: 'neutral',
    advice: '无法判定 ≠ 无冲突：这次没查成，不代表没有冲突，请到 OA 人工核对后再决定。',
  },
}

/** 客户端超时单独放宽：后端要逐个名称变体查 OA，最坏路径会超过 ky 默认 10s */
const CONFLICT_TIMEOUT_MS = 60_000

const contractsApi = createApiClient({ prefix: '/api/v1/contracts' })

/**
 * 后端登录态失效的信号：**只认 degraded_reason**（内部错误码 / 登录态字样）。
 *
 * 不扫 advice：后端 `degraded_result()` 给任何外部失败的固定建议（`verdict.py` 的
 * UNKNOWN 文案）本身就含「OA 登录态」，扫它会把超时 / HTTP 错 / 返回码异常一并误判成
 * 登录失效——真实原因（degraded_reason）被藏掉，还把律师推向扫码这个修不好的动作。
 */
const OA_LOGIN_MISSING = /JTN_OA_COOKIE_MISSING|OA_COOKIE_MISSING|OA 登录态/

/** 内部错误码对律师没有意义，展示前剥掉（判定已经做完了，不靠它） */
function stripCode(text: string | null | undefined): string | null {
  if (!text) return null
  return text.replace(/(?:JTN_OA_COOKIE_MISSING|OA_COOKIE_MISSING):\s*/g, '').trim()
}

/**
 * 统一收口「这次失败能不能自己修」：
 * - 登录态失效 → `needs_oa_login`，界面给扫码按钮，且把文案换成一句人话；
 * - 其它失败（超时/500）→ 原样透出原因，只删内部错误码。
 */
function withOaHint(result: PartyConflictResult): PartyConflictResult {
  const needsOaLogin = OA_LOGIN_MISSING.test(result.degraded_reason ?? '')
  return {
    ...result,
    // 登录态失效这一段，界面已经有二维码面板了，结论区只留一句最短的话，
    // 不再复述「请重新扫码登录后再查利冲…请到 OA 手动检索…」（三句同义）
    advice: needsOaLogin ? '没查成 ≠ 没有冲突。扫码登录后自动重查。' : (stripCode(result.advice) ?? result.advice),
    degraded_reason: needsOaLogin ? null : stripCode(result.degraded_reason),
    needs_oa_login: needsOaLogin,
  }
}

export function usePartyConflict() {
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<PartyConflictResult | null>(null)

  const check = useCallback(async (input: { name: string; side: ConflictSide }) => {
    const name = input.name.trim()
    setLoading(true)
    setResult(null)
    try {
      const next = await contractsApi
        .post('conflicts/check', {
          json: { names: [name], side: input.side },
          timeout: CONFLICT_TIMEOUT_MS,
        })
        .json<PartyConflictResult>()
      // 登录态失效走的是**200 + verdict:unknown**，不是抛错：后端故意把「没查成」
      // 包成与正常结论同形的结构（见 contracts/api/conflict_api.py 的降级说明）。
      // 所以两条路径都要过一遍同一个判定，否则只有网络层失败才出得来扫码按钮。
      setResult(withOaHint(next))
    } catch (e) {
      const reason = errMessage(e, '利冲预查请求失败', '利冲预查请求超时')
      setResult(
        withOaHint({
          verdict: 'unknown',
          advice: CONFLICT_VERDICT.unknown.advice,
          total: 0,
          hits: [],
          // 前缀「没查成」不能省：没有它，界面会把这行当成「查过了、没有」的说明
          degraded_reason: `没查成：${reason}`,
          needs_oa_login: false,
        }),
      )
    } finally {
      setLoading(false)
    }
  }, [])

  return { loading, result, check }
}
