import { contractsApi } from './client'

/**
 * 「OA 案号回填机器人」的读取 / 开关 / 手动触发（`/api/v1/contracts/oa-backfill-bot`）。
 *
 * ═══ 它解决什么 ═══
 * 律师先在律所 OA 立卷、再回本系统补数据，合同上的 OA 案号长期是空的（见 `./oa-link`）。
 * 逐条点「从 OA 同步」是纯体力活：机器人按律师自己的 OA 会话定时扫一遍列表，
 * **唯一命中**的自动回填，多命中/没命中的留给人看。
 *
 * ═══ 类型为什么本地定义 ═══
 * 端点落地时 `types/api-schema.d.ts` 还没重生（生成物，不由前端手改）。
 * 这里按后端契约写一份最小形状；schema 重生后应改为引用生成类型，删掉这组接口。
 *
 * 三个动作：GET 读状态（含上一次摘要 / 正在跑的会话）→ PUT 改开关与节奏 → POST 立即跑一次。
 */

/** 上一轮的计数摘要（律师看的是「回填了几条、几条要人确认」） */
export interface OaBackfillBotSummary {
  /** 唯一命中并已写回合同的条数 */
  filled_count: number
  /** 唯一命中、案号已回填的候选数（filled_count 的上游口径） */
  matched_count: number
  /** 多命中 → 需要律师挑一个 */
  multiple_count: number
  /** OA 里查不到 */
  not_found_count: number
  /** 单条处理失败 */
  error_count: number
  processed_count: number
  total_count: number
}

/** 正在跑的那一轮（`null` = 空闲） */
export interface OaBackfillBotSession {
  session_id: number
  status: string
  /** 后端给律师看的一句话进度（「第 12/48 条：某某诉某某」） */
  progress_message: string
  processed_count: number
  total_count: number
  error_message: string
  summary: Record<string, number>
}

export interface OaBackfillBotState {
  /** 机器人记录是否已创建；false 时其余字段不可信，界面只给「创建」引导 */
  exists: boolean
  is_enabled: boolean
  /** 只回填该时间之后创建的项目（ISO / date 串） */
  watch_since: string
  interval_minutes: number
  schedule_name: string
  /** 上一轮开始 / 结束时间；没跑过时为空串 */
  last_run_at: string
  last_finished_at: string
  last_summary: OaBackfillBotSummary
  /** 连续失败次数（后端达到阈值会自己停用） */
  consecutive_failures: number
  /** 自动停用的原因（后端给的原文，可能为空串） */
  disabled_reason: string
  active_session: OaBackfillBotSession | null
}

/**
 * PUT 是**整份保存**，不是补丁。
 *
 * 后端 `OaBackfillBotIn` 的三个键都带默认值（`watch_since=""`→从现在起算、
 * `interval_minutes=1440`、`is_enabled=True`），被省略的键会被默认值覆盖，
 * 而不是「保持原值」。所以改一项也必须把三项一起发；`{}` 只在「创建」那一次用，
 * 语义正是「用后端默认值建一条」。
 */
export interface OaBackfillBotSettings {
  /** `YYYY-MM-DD`（`<input type="date">` 的原生值）或 ISO 串；空串 = 从现在开始（后端口径） */
  watch_since?: string
  interval_minutes?: number
  is_enabled?: boolean
}

export interface OaBackfillBotRunResult {
  session_id: number
  status: string
  /** 后端给的一句中文（「已开始扫描」/「已有任务在跑」），直接展示给律师 */
  message: string
}

/** 读状态：含上一次摘要与是否正有一轮在跑（面板靠它决定要不要禁用按钮） */
export async function getOaBackfillBot(): Promise<OaBackfillBotState> {
  return contractsApi.get('oa-backfill-bot').json<OaBackfillBotState>()
}

/**
 * 整份保存开关 / 时间起点 / 频率，返回保存后的完整状态（前端不必再 GET 一次）。
 *
 * 调用方必须把三项都带上（见 `OaBackfillBotSettings`）。唯一的例外是创建：
 * `exists === false` 时发 `{}`，由后端按默认值建记录（前端不猜默认值，
 * 否则前后端各有一份默认口径，迟早对不上）。
 */
export async function saveOaBackfillBot(settings: OaBackfillBotSettings): Promise<OaBackfillBotState> {
  return contractsApi.put('oa-backfill-bot', { json: settings }).json<OaBackfillBotState>()
}

/** 立即跑一次（异步起会话，结果靠 GET 轮询） */
export async function runOaBackfillBot(): Promise<OaBackfillBotRunResult> {
  return contractsApi.post('oa-backfill-bot/run').json<OaBackfillBotRunResult>()
}
