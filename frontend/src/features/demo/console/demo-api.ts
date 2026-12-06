/**
 * 诉讼线演示后端接口封装（对接 `/api/v1/demo/litigation/*`）。
 *
 * 内置 3 秒超时兜底：任意 `run` 动作超过 3s 或异常时自动返回 `timedOut: true`
 * 及对应预置兜底截图路径，确保比赛现场永不卡死。
 */

import { createApiClient } from '@/lib/api'

import type { DemoRunAction } from './stations'

const demoApi = createApiClient({ retry: 0, timeout: 10_000 })

export interface DemoArchiveFileItem {
  name: string
  size_bytes: number
  is_final_pdf: boolean
}

export interface DemoContext {
  db_name: string
  contract_id: number
  case_id: number
  pack_message_id: number
  court_source_id: number | null
  court_sms_id: number | null
  oa_case_number: string | null
  has_final_archive_pdf: boolean
  final_archive_pdf_name: string | null
  final_archive_pdf_url: string | null
  archive_files: DemoArchiveFileItem[]
}

export interface DemoRunResult {
  success: boolean
  action: DemoRunAction
  elapsed_ms: number
  summary: string
  timedOut?: boolean
  fallbackImage?: string
  case_number?: string | null
  stages?: string[] | null
  lanes?: Array<{ lane: string; agent: string; score: number; verdict: string }> | null
  synthesis?: string | null
  new_count?: number | null
  message_ids?: number[] | null
  source_id?: number | null
  steps?: string[] | null
  wechat_job_id?: string | null
  records?: Array<{ sms_id: number; original: string; renamed: string; status: string }> | null
  filename?: string | null
  folder_path?: string | null
  /** OA 归档提交的确定性回执号（同一案号重复点不换编号） */
  receipt?: string | null
  /** OA 归档要求把包内文件一个个列出来，与上面 court_sms_bridge 的 records 不同形状，
   *  刻意不复用同一个字段：一份记录里混两种形状，读代码的人得靠字段名猜。 */
  archive_records?: Array<{ name: string; size_kb: number; is_final_pdf: boolean }> | null
}

export const DEFAULT_DEMO_CONTEXT: DemoContext = {
  // 后端答上之前只用于展示（DemoLivePage 里的「库：…」那行），不参与任何闸门判断。
  // 真正的库名永远以后端返回为准；这里写现存默认栈（5095 / fachuan_match_demo）。
  db_name: 'fachuan_match_demo',
  contract_id: 1,
  case_id: 1,
  pack_message_id: 1,
  court_source_id: null,
  court_sms_id: null,
  oa_case_number: null,
  has_final_archive_pdf: false,
  final_archive_pdf_name: null,
  final_archive_pdf_url: null,
  archive_files: [],
}

// 六个动作各用自己那张图：之前 generate_contract 借用 oa-filing.png，超时那一刻屏幕上
// 会明文显示「BOT 已立案」，与主持人刚说的「正在生成合同」对不上。图片由
// `frontend/e2e/demo-capture-fallbacks.mjs` 真跑一遍再截，界面改了就重跑。
export const FALLBACK_SCREENSHOT_MAP: Record<DemoRunAction, string> = {
  generate_contract: '/demo-litigation/fallbacks/generate-contract.png',
  oa_filing: '/demo-litigation/fallbacks/oa-filing.png',
  multi_agent_score: '/demo-litigation/fallbacks/multi-agent-score.png',
  court_inbox_sync: '/demo-litigation/fallbacks/court-inbox-sync.png',
  court_sms_bridge: '/demo-litigation/fallbacks/court-sms-bridge.png',
  oa_archive_submit: '/demo-litigation/fallbacks/oa-archive-submit.png',
  // 一张网立案没有独立兜底图：它本来就要停在预览页，超时那一刻复用 oa-filing 那张
  // 「已立案回执」会与「还没提交」自相矛盾——这里指向一张网自己的终态（预览页）。
  court_filing_submit: '/demo-litigation/fallbacks/oa-filing.png',
  demo_restore_blocks: '/demo-litigation/fallbacks/generate-contract.png',
}

const RUN_TIMEOUT_MS = 3_000

/**
 * 演示数据没就绪时给主持人看的那一句。三个入口（放映单 / 控制台 / Live 展厅）
 * 共用这一处措辞：现场读到的必须就是修复动作，而不是各页自编一句。
 */
export const DEMO_CONTEXT_MISSING_MESSAGE =
  '演示数据未就绪：请在演示库跑 make match-demo-seed（fachuan_match_demo；老栈跑 make demo-seed）'

/**
 * 取演示上下文。**失败返回 `null`，不回退占位 ID。**
 *
 * 曾经这里 `catch` 后回 `DEFAULT_DEMO_CONTEXT`（contract/case/pack 全是 1）：演示库没 seed、
 * 或 token 失效时界面看起来完全正常，于是「进入真实产品页」会打开一个空包，主持人到台上
 * 才发现。现在把「没取到」交给调用方显式判断——它们先用 `isDemoContextReady()` 判定，
 * 不可用时用 `DEMO_CONTEXT_MISSING_MESSAGE` 报警。
 *
 * 旧调用方兼容：函数本身**不抛错**（`void fetchDemoContext().then(…)` 不会产生未捕获
 * rejection）；`DEFAULT_DEMO_CONTEXT` 仍导出，用作渲染前的占位状态与取不到时的 href 兜底，
 * 但不再冒充真实上下文。
 */
export async function fetchDemoContext(): Promise<DemoContext | null> {
  try {
    return await demoApi.get('demo/litigation/context').json<DemoContext>()
  } catch {
    return null
  }
}

/**
 * 上下文是否**真的可用**。两种「不可用」都要拦：
 *
 * 1. `null` —— 请求失败（后端没起 / 没 token / 库里没有主案）；
 * 2. 后端自己也没找到主案时，`/context` 依旧回 200 + `contract_id: 1 / pack_message_id: 1`
 *    （`demo_litigation_service.get_context` 的 `contract.id if contract else 1`）——
 *    那不是真 ID，拿它渲染出去就是空包。
 *
 * 判据与放映单原先的「占位 ID（1,1,1）」逐字一致，只是收到了一处：三个入口
 * （放映单 / 控制台 / Live 展厅）不再各写一遍。
 */
export function isDemoContextReady(ctx: DemoContext | null): ctx is DemoContext {
  if (!ctx) return false
  const placeholder =
    ctx.contract_id === DEFAULT_DEMO_CONTEXT.contract_id && ctx.pack_message_id === DEFAULT_DEMO_CONTEXT.pack_message_id
  return !placeholder
}

export interface DemoResetResult {
  db_name: string
  pack_message_id: number
  reset_draft: boolean
  purged_uploads: number
  purged_files: number
  /** 彩排真提交攒下的法院短信（行 / 落盘文书 / 它建的案件日志） */
  purged_sms: number
  purged_sms_files: number
  purged_case_logs: number
  /** 基线短信被修回的字段名（空数组 = 本来就是最佳状态） */
  baseline_sms_repaired: string[]
}

/**
 * 把演示**起跑线**复位（幂等、毫秒级；开场页进入演示、胶囊 ↻、第一幕开演前各调一次）。
 *
 * 三件事：种子包的 `draft_state` 清回空占位（前端 `isEmptyDraft()` 的唯一判据，
 * 否则第二场开场就是"已经切完了"）+ 清掉彩排真上传攒的一次性材料包 +
 * **清掉彩排真提交攒的法院短信**（连同它建出的「收到法院短信：…」案件日志与落盘文书），
 * 并把**基线短信**修回「最佳状态」（案号 / 正文 / 当事人 / 类型 / 通知结果）。
 * seed 铺的基线一行不动（认幂等键不认正文，见 `demo_litigation_service.reset_show_state`）。
 * 刻意**不碰 `pdf_splitting` 任务表**：「自动分段」靠它命中复用、秒出结果。
 *
 * 失败一律吞掉：复位失败最多是开场画面变脏（还能演），不能因此卡住「进入演示」/「↺」。
 */
export async function resetDemoShowState(): Promise<DemoResetResult | null> {
  try {
    return await demoApi.post('demo/litigation/reset').json<DemoResetResult>()
  } catch {
    return null
  }
}

export async function runDemoActionWithFallback(
  action: DemoRunAction,
  timeoutMs = RUN_TIMEOUT_MS,
): Promise<DemoRunResult> {
  const started = Date.now()
  const fallback: DemoRunResult = {
    success: true,
    action,
    elapsed_ms: timeoutMs,
    summary: '响应超过 3 秒，已自动切换预置终态截图',
    timedOut: true,
    fallbackImage: FALLBACK_SCREENSHOT_MAP[action],
  }
  try {
    const res = await Promise.race([
      demoApi.post(`demo/litigation/run/${action}`).json<DemoRunResult>(),
      new Promise<DemoRunResult>((resolve) => {
        window.setTimeout(() => resolve(fallback), timeoutMs)
      }),
    ])
    return res
  } catch {
    return {
      ...fallback,
      elapsed_ms: Date.now() - started,
      summary: '演示接口暂不可达，已切换预置终态截图',
    }
  }
}

export interface DemoCalcRow {
  batch: string
  principal: string
  start: string
  end: string
  days: number
  daily: string
  interest: string
}

export interface DemoCalcTotals {
  principal: string
  penalty: string
  claim: string
  segments: number
  rule: string
  basis: string
}

export interface DemoCalcTableData {
  rows: DemoCalcRow[]
  totals: DemoCalcTotals
}

/**
 * 违约金分段计算表——**真引擎算的**，不是写死的（测试集 V2 把那份 4 页计算表换成了载荷，
 * 所以这 5 段必须由系统自己产出、能逐段回溯）。
 *
 * 后端 `run/calc_table` 走 `InterestCalculator.calculate_with_principal_changes`
 * （5 段独立基数、半开区间 = 算到截止日前一天），合计 26,928.87、标的 374,928.87。
 * 取不到就回 `null`：调用方保留自己的兜底表，绝不让这一屏变空白。
 */
export async function fetchDemoCalcTable(): Promise<DemoCalcTableData | null> {
  try {
    const res = await demoApi
      .post('demo/litigation/run/calc_table')
      .json<{ calc_rows?: DemoCalcRow[]; calc_totals?: DemoCalcTotals }>()
    if (!res?.calc_rows?.length || !res.calc_totals) return null
    return { rows: res.calc_rows, totals: res.calc_totals }
  } catch {
    return null
  }
}

export async function fetchFinalArchivePdfUrl(): Promise<string | null> {
  try {
    const blob = await demoApi.get('demo/litigation/archive-pdf').blob()
    return URL.createObjectURL(blob)
  } catch {
    return null
  }
}
