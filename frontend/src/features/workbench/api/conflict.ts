import { errMessage } from '@/lib/errors'

import { conflictFallbackAdvice } from '../conflict-domain'
import { contractsApi } from './client'

/**
 * 立项前的利益冲突预查（`POST /api/v1/contracts/conflicts/check`）。
 *
 * ═══ 为什么需要 ═══
 * 利冲是律所唯一「签错一次就算执业事故」的环节：接下与本所在办案件对立的当事人，
 * 轻则退案退费，重则被投诉到律协。靠律师自己记老客户名单，漏一次就够赔——所以把
 * OA 里的历史案件（本所客户 / 案中他方）拉回来，在新建项目当场给结论。
 *
 * ═══ 为什么失败也要给结论 ═══
 * 这条预查要在律师点「创建项目」之前跑完，而网络抖动、OA 未登录、后端 500 都会发生。
 * **失败绝不能返回 `none`**：把「没查成」显示成「无冲突」，等于把风险提示变成免责声明，
 * 律师会照着它放心立项。所以任何失败都降级成 `verdict:'unknown'` + `degraded_reason`
 * （原因照原样透出，不吞错，并冠以「没查成：」），advice 用 `conflict-domain` 里
 * unknown 档的兜底文案——那句「没查成不等于没有冲突…」只写在一处，界面和接口说的
 * 必须是同一句。
 *
 * ═══ 为什么单独放宽超时 ═══
 * 后端按名称变体逐个**精确**查 OA（最多 3 个变体、每个 httpx 超时 20s）——ky 默认
 * 10s 会把还在查的请求先掐掉，律师看到的就是「未查成」。故这里单独放宽，覆盖后端
 * 最坏路径。
 */
export const CONFLICT_CHECK_TIMEOUT_MS = 60_000

/** 后端判定引擎的五个档位（值域固定，多一档要回来同步 UI） */
export type ConflictVerdict = 'block' | 'approve' | 'review' | 'none' | 'unknown'

/** 本次交易里我方站在哪一边：委托人（PRINCIPAL）／对方的代理人（OPPOSING） */
export type ConflictSide = 'PRINCIPAL' | 'OPPOSING'

/** 命中主体相对本所的身份：本所客户（查到的就是我们要接的人）／案中他方（本所代理的是别人） */
export type ConflictHitRole = '本所客户' | '案中他方'

/** OA 里的一条历史案件（后端已把 OA 的 `sct_*` 短名翻成可读字段） */
export interface ConflictHit {
  role: ConflictHitRole
  project_name: string
  project_no: string
  customer_name: string
  status: string
  /** 在办 / 待提交 / 利冲* → true；已结案、归档、撤销等 → false（由后端判定，前端不重算） */
  status_open: boolean
  manager_name: string
  /** 冲突关系（OA 的 `sct_relationname`，如「原告」「被告」） */
  relation: string
  /** OA 的案件类型（`sct_typename` / `apptype`） */
  apptype: string
  /** OA 的冲突卡号；实测基本为空，**不能**当唯一依据，只作辅助线索展示 */
  card_no: string
  /**
   * OA 对该主体在那件案子里的标注（`sct_typename`）：`客户名称` / `委托方` / `对方当事人`。
   * 它是 `role` 的**判定依据原文**，界面上要和结论并排展示——一案多当事人时，客户字段
   * 只会写其中一部分，只看客户字段会把同案客户判成对立方（见后端 `verdict.py` 第 1 条）。
   * 老后端可能还没有这个字段。
   */
  party_type?: string
  /**
   * 那件案子的负责人是不是**查利冲的人本人**。同侧命中时它决定轻重：
   * 自己的在办案不算冲突（`verdict: none`），别人的在办案是撞单（`review` 要核）。
   * 老后端可能还没有这个字段（缺省按「别人的案子」理解）。
   */
  manager_is_me?: boolean
  /**
   * 那件案子的负责人是查看者同**律师团队**成员（同律师团队经手视同自己经手）。
   * 业务团队（业务组）不参与抵消：同业务组不同律师团队仍属撞单要核。
   * 老后端可能还没有这个字段。
   */
  manager_is_teammate?: boolean
}

export interface ConflictCheckResult {
  verdict: ConflictVerdict
  /** 后端给律师的建议；降级时是 unknown 档的兜底文案（见文件头） */
  advice: string
  /** 命中总条数（`hits` 的长度，单独给是因为界面要拿它做徽标上的条数） */
  total: number
  hits: ConflictHit[]
  /** 非 null 表示这次结论是降级来的（超时 / OA 未登录 / 后端报错），原因原样透出 */
  degraded_reason: string | null
}

export interface ConflictCheckInput {
  /** 要查的主体名称（当事人名，逐个精确查） */
  names: string[]
  side: ConflictSide
  /** 带上合同 ID 时后端可以排除该合同自身的案件 */
  contract_id?: number
}

/**
 * 查一批当事人名称有没有利冲。
 *
 * 失败不抛：调用方拿到的一定是一个可渲染的结论（`unknown` + `degraded_reason`）。
 */
export async function checkConflicts(input: ConflictCheckInput): Promise<ConflictCheckResult> {
  try {
    return await contractsApi
      .post('conflicts/check', { json: input, timeout: CONFLICT_CHECK_TIMEOUT_MS })
      .json<ConflictCheckResult>()
  } catch (e) {
    const reason = errMessage(e, '利冲预查请求失败', '利冲预查请求超时')
    return {
      verdict: 'unknown',
      advice: conflictFallbackAdvice('unknown'),
      total: 0,
      hits: [],
      // 前缀「没查成」不能省：没有它，界面把这行小字当成「查过了、没有」的说明
      degraded_reason: `没查成：${reason}`,
    }
  }
}

/**
 * OA 扫码登录（`POST|GET /contracts/conflicts/oa-login`）。
 *
 * 利冲预查用的是律师自己的 OA 登录态；cookie 过期时后端只能回「没查成：OA 登录态
 * 已失效」。这句话没有可执行性，所以把「拉起扫码窗口」做成动作：POST 让后端开一个
 * 有头浏览器（同进程并发点两次只会有一个窗口），GET 给前端轮询。
 */
export interface OaLoginStatus {
  state: 'idle' | 'running' | 'success' | 'failed'
  message: string
  updated_at: number
}

/** 拉起（或复用）一次扫码登录窗口 */
export function startOaLogin(): Promise<OaLoginStatus> {
  return contractsApi.post('conflicts/oa-login').json<OaLoginStatus>()
}

/** 查询登录进展 */
export function getOaLoginStatus(): Promise<OaLoginStatus> {
  return contractsApi.get('conflicts/oa-login').json<OaLoginStatus>()
}
