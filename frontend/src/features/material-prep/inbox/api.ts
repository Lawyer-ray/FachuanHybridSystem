import { createApiClient } from '@/lib/api'
import type { components } from '@/types/api-schema'
import type { InboxRow, InboxSourceFilter, ReadStateResult, ConvertResult, ReturnedFiling } from './types'
import { INBOX_ONLY_SOURCE_TYPES } from './types'

/**
 * 收件箱页对接的资源（/api/v1/inbox）。
 *
 * 与 material-prep 共用同一个后端域，但用途不同：material-prep 只读
 * manual_upload/client_upload 材料包；本页读**全部来源**（一张网、邮箱、
 * 短信、材料包），是「消息流入的总入口」。两个 feature 各自持有客户端，
 * 互不 import（前端规范：禁止 feature 互相引用内部文件）。
 *
 * 字段形状一律取生成物 InboxMessageOut，不手抄（见 types.ts 的投影说明）。
 */
export const inboxApi = createApiClient({ prefix: '/api/v1/inbox' })

/** 收件箱列表 query key（收件箱页订阅；材料包上传/转换后由各自 mutation invalidate） */
export const INBOX_LIST_KEY = ['inbox-list'] as const

/**
 * 每页条数：收件箱是持续增长的慢数据，首屏只拉一页（50 条约 29 KB），
 * 往下翻用「加载更多」按游标续取；不再是「一次拉 200 条」的截断窗口。
 */
export const INBOX_PAGE_SIZE = 50

/**
 * 档位 → 后端 source_type 参数。
 *
 * `all` 也必须显式给值（收件箱的全部 = 外来来源，不含材料包）：
 * 省略参数会让后端返回全表，把材料包一起捞进来。
 */
function sourceTypeParam(filter: InboxSourceFilter): string {
  return filter === 'all' ? INBOX_ONLY_SOURCE_TYPES : filter
}

export interface ListInboxParams {
  source?: InboxSourceFilter
  unreadOnly?: boolean
  search?: string
  limit?: number
  /** keyset 游标（上一页最后一条的 received_at|id，用 inboxCursorOf 生成） */
  cursor?: string
}

/**
 * 列表 queryKey：把 params 归一到**唯一一种写法**再拼 key。
 *
 * 为什么必须归一：同一份列表被页面多处引用（列表本体分页、材料包角标）；
 * 各处传的 params 写法可能不同：`{}` / `{source, search}` / `{source, unreadOnly, search}`。
 * react-query 按 key 的**结构**判等，`{}` 与 `{source:'all',unreadOnly:false,search:''}`
 * 是两个 key，于是进收件箱阶段会对同一份列表连发多次请求。
 *
 * **不含 cursor**：cursor 是 infinite query 的 pageParam，由 queryFn 追加，
 * 不能进入 key（否则每次翻页都会变成另一个缓存槽，已加载的前页会被丢掉）。
 *
 * 归一后的取值必须与 `listInbox` 实际发出的请求参数一一对应（默认 limit、
 * trim 过的 search），否则又会出现「请求相同、key 不同」的隐形重复。
 */
export function inboxListKey(params: ListInboxParams = {}): readonly unknown[] {
  return [
    ...INBOX_LIST_KEY,
    {
      source: params.source ?? 'all',
      unreadOnly: params.unreadOnly ?? false,
      search: params.search?.trim() ?? '',
      limit: params.limit ?? INBOX_PAGE_SIZE,
    },
  ]
}

/**
 * 从一页列表推出下一页游标：取最后一条的 received_at 原文 + id 拼成 `received_at|id`。
 *
 * 不在前端解析/重算时间：JS Date 会把微秒截成毫秒，回传后可能与原行错位；
 * 直接把后端给的字符串原样带回去，后端按同一个排序键 (received_at, id) 向后取。
 */
export function inboxCursorOf(rows: InboxRow[]): string | undefined {
  const last = rows[rows.length - 1]
  return last ? `${last.received_at}|${last.id}` : undefined
}

export interface InboxCounts {
  total: number
  unread: number
}

/** 收件箱计数 query key（页签角标与「未读」药丸共用；与 INBOX_LIST_KEY 分开缓存） */
export const INBOX_COUNTS_KEY = ['inbox-counts'] as const

export function inboxCountsKey(params: { source?: InboxSourceFilter; search?: string } = {}): readonly unknown[] {
  return [
    ...INBOX_COUNTS_KEY,
    { source: params.source ?? 'all', search: params.search?.trim() ?? '' },
  ]
}

/**
 * GET /inbox/messages —— 收件箱列表（后端按 (-received_at, -id) 倒序）。
 *
 * `slim=true`：收件箱行只用 12 个字段，而 `InboxMessageOut` 还有 15 个只服务
 * 材料包桌面（`listMaterialPacks`，它**不带** slim）与「已转 / 上传凭证」类徒标。
 * 实测 limit=200 响应 195.4 KB → 132.0 KB（-32.4%），SQL 仍 1 条。
 * 剔除集已逐个对过消费方：`InboxRowItem` / `InboxList` / `MessageDrawer` /
 * `MessageContent` 只读 id / source_name / source_type / subject / sender /
 * recipient / received_at / has_attachments / attachment_count / attachments /
 * is_read / converted_message_id，均在保留集内。
 * 注意：**详情**走另一个端点（`messages/{id}`，带 body_text/body_html），不受影响。
 */
export async function listInbox(params: ListInboxParams = {}, signal?: AbortSignal): Promise<InboxRow[]> {
  const searchParams: Record<string, string> = {
    limit: String(params.limit ?? INBOX_PAGE_SIZE),
    slim: 'true',
  }
  const sourceType = sourceTypeParam(params.source ?? 'all')
  if (sourceType) searchParams.source_type = sourceType
  if (params.unreadOnly) searchParams.unread_only = 'true'
  const search = params.search?.trim()
  if (search) searchParams.search = search
  if (params.cursor) searchParams.cursor = params.cursor
  return inboxApi.get('messages', { searchParams, signal }).json<InboxRow[]>()
}

/**
 * GET /inbox/messages/counts —— 收件箱计数（总数 + 未读）。
 *
 * 页签角标与工具栏「未读」药丸必须显示**全量**数字，不能从分页列表的当前页
 * 推导（分页后 `rows.length` 只是第一页 50 条）。与列表共用 source_type / search
 * 口径；**不传 unread_only**（未读数要回答「当前筛选下有多少未读」，带上开关会自我坍缩）。
 */
export async function listInboxCounts(
  params: { source?: InboxSourceFilter; search?: string } = {},
  signal?: AbortSignal,
): Promise<InboxCounts> {
  const searchParams: Record<string, string> = {}
  const sourceType = sourceTypeParam(params.source ?? 'all')
  if (sourceType) searchParams.source_type = sourceType
  const search = params.search?.trim()
  if (search) searchParams.search = search
  return inboxApi.get('messages/counts', { searchParams, signal }).json<InboxCounts>()
}

/** GET /inbox/messages/{id} —— 消息详情（含正文与附件清单） */
export async function getInboxMessage(id: number): Promise<components['schemas']['InboxMessageDetailOut']> {
  return inboxApi.get(`messages/${id}`).json<components['schemas']['InboxMessageDetailOut']>()
}

/** POST /inbox/messages/{id}/read —— 标记已读 / 未读（幂等） */
export async function setReadState(id: number, read: boolean): Promise<ReadStateResult> {
  return inboxApi.post(`messages/${id}/read`, { json: { read } }).json<ReadStateResult>()
}

/** POST /inbox/messages/{id}/convert —— 外部来源消息转材料包（幂等，返回 pack_id） */
export async function convertToPack(id: number): Promise<ConvertResult> {
  return inboxApi.post(`messages/${id}/convert`).json<ConvertResult>()
}

/**
 * 提交短信流程的返回。
 *
 * `created` 区分「这次真的建了短信记录」与「之前已经提交过」：后端做了三级幂等
 * （收件箱消息 ID / 一张网 sdbh / 内容指纹），重复提交同样返回 200，但新建与命中
 * 幂等的用户语义完全不同，文案不能混。
 * `skipped` 是逐附件失败清单（名字 + 原因）：部分附件取不到字节时消息照样进流程，
 * 只是那几份没带上。
 */
export interface SubmitToSmsResult {
  sms_id: number
  created: boolean
  attachment_count: number
  skipped: { name: string; reason: string }[]
}

/** POST /inbox/messages/{id}/submit-to-sms —— 把消息附件提交到法院短信处理流程（幂等，返回 sms_id） */
export async function submitMessageToSms(id: number): Promise<SubmitToSmsResult> {
  return inboxApi.post(`messages/${id}/submit-to-sms`).json<SubmitToSmsResult>()
}

/** 附件下载 / 预览 URL。
 *
 *  ⚠️ **不能直接当 `<a href>` 用**：本应用的 JWT 在 localStorage，只有 ky 发
 *  请求时才带 `Authorization`；浏览器导航带不上它，后端 JWTOrSessionAuth 也
 *  不收 `?token=`（安全审计 2026Q4 M-2）。直接打开此 URL 会得到 401。
 *
 *  正确用法：经 `withDownloadTicket()` 换一次性票据后拼 `?ticket=` 再打开
 *  （见 MessageDrawer 的 openAttachment，以及办案文档的 preview/download）。
 */
export function attachmentUrl(messageId: number, partIndex: number, inline: boolean): string {
  const kind = inline ? 'preview' : 'download'
  return `/api/v1/inbox/messages/${messageId}/attachments/${partIndex}/${kind}`
}

/** 附件的服务端缩略图（PDF 首页 / 位图本身，JPEG）。
 *
 *  ⚠️ **不走 `attachmentUrl + withDownloadTicket`**，与上面的预览/下载不同：
 *
 *  - 缩略图要的是 **blob**（交给 `<img>` / `<canvas>` 画），不是让浏览器导航；
 *  - 票据是**单次使用**的，同一张缩略图每次都要现换一张，URL 每次都变，
 *    浏览器的 HTTP 缓存永远命中不了；
 *  - 这里用带鉴权的 ky 请求，URL 稳定，后端又给了
 *    `Cache-Control: private, max-age=604800`，同一附件在同一会话里只付一次流量。
 *
 *  失败语义与 ``fetchAttachmentBytes`` 一致：抛错由调用方（hook）落到「占位」态，
 *  不在这里静默返回空 blob（空 blob 会让 `<img>` 显示破图图标）。
 */
export async function fetchAttachmentThumbnail(
  messageId: number,
  partIndex: number,
  opts: { page?: number; width?: number } = {},
): Promise<Blob> {
  return inboxApi
    .get(`messages/${messageId}/attachments/${partIndex}/thumbnail`, {
      searchParams: {
        page: String(opts.page ?? 1),
        width: String(opts.width ?? 320),
      },
    })
    .blob()
}

// ── 来源同步 ──────────────────────────────────────────────
//
// 接口在同一个 /api/v1/inbox 域下（sources / sources/sync-all / sources/{id}/sync），
// 挂载前缀已按后端 openapi.json 核对，不猜。

type MessageSourceOut = components['schemas']['MessageSourceOut']

/** GET /inbox/sources —— 消息来源列表（后端已按可见性收敛） */
export async function listSources(): Promise<MessageSourceOut[]> {
  return inboxApi.get('sources').json<MessageSourceOut[]>()
}

/**
 * 前端手动同步的默认窗口（天）。
 *
 * 手动同步的预期是「点一下立刻看到最近的新消息」，不是「把邮箱历史翻一遍」。
 * 实测某邮箱半年 290 封里只有 2 封是真正关心的到账通知，全量拉取既慢又污染收件箱。
 *
 * **只影响手动同步**：后台定时任务与首次建源不走这个值（后端传 None 时按来源的
 * sync_since 全量回填），所以「从历史时期完整同步」仍会发生在初次回填。
 *
 * 3 天：用户日常节奏是「昨天/前天的通知今天处理」，3 天覆盖周末断档；
 * 再看更早的用下拉里的 1 天/3 天重跑即可。
 */
export const DEFAULT_SYNC_WINDOW_DAYS = 3

/**
 * 手动同步可选的时间范围（天数）。3 = 默认。
 *
 * 只留 1 与 3：发票/到账通知是「当天或隔天就要处理」的时效件，30/90 天
 * 既慢又灌入大量无关注销邮件，已被用户明确要求去掉。
 */
export const SYNC_WINDOW_OPTIONS = [1, 3] as const
export type SyncWindowDays = (typeof SYNC_WINDOW_OPTIONS)[number]

/** POST /inbox/sources/sync-all —— 提交全部可见来源的同步任务 */
export async function syncAllSources(days: SyncWindowDays = DEFAULT_SYNC_WINDOW_DAYS): Promise<{ success: boolean; message: string }> {
  return inboxApi
    .post('sources/sync-all', { searchParams: { days: String(days) } })
    .json<{ success: boolean; message: string }>()
}

/** POST /inbox/sources/{id}/sync —— 提交单个来源的同步任务 */
export async function syncSource(
  id: number,
  days: SyncWindowDays = DEFAULT_SYNC_WINDOW_DAYS,
): Promise<{ success: boolean; message: string }> {
  return inboxApi.post(`sources/${id}/sync`, { searchParams: { days: String(days) } }).json<{ success: boolean; message: string }>()
}

/** 邮箱自动发现结果（协议 / 主机 / 端口 / EWS 可用性 / 提示） */
export type DiscoverMailResult = components['schemas']['DiscoverMailOut']

/** 邮箱连接测试入参（可选覆盖当前表单草稿，未保存前即可测连） */
export type TestConnectionPayload = components['schemas']['TestConnectionIn']

/** 邮箱连接测试结果（连通性 / 延迟 / 能力 / 文件夹列表） */
export type TestConnectionResult = components['schemas']['TestConnectionOut']

/** POST /inbox/sources/discover —— 根据邮箱地址或域名自动识别协议与服务器参数 */
export async function discoverMailSource(emailOrHost: string): Promise<DiscoverMailResult> {
  return inboxApi
    .post('sources/discover', { json: { email_or_host: emailOrHost }, timeout: 15_000 })
    .json<DiscoverMailResult>()
}

/** POST /inbox/sources/{id}/test —— 测试邮箱来源连通性与服务端能力（不修改任何邮件状态） */
export async function testMailSourceConnection(
  id: number,
  body?: TestConnectionPayload,
): Promise<TestConnectionResult> {
  return inboxApi
    .post(`sources/${id}/test`, { json: body ?? {}, timeout: 25_000 })
    .json<TestConnectionResult>()
}

// ── 邮件自动归档 ──────────────────────────────────────────
//
// 三个接口同属 /api/v1/inbox 域：来源上的 auto_archive_* 配置（PUT sources/{id}）、
// 选根目录用的目录浏览（GET folder-browse）、单条消息把附件复制到本地文件夹
// （POST messages/{id}/archive）。挂载前缀已按后端 openapi.json 核对，不猜。

/** 消息来源列表 query key（归档设置弹窗订阅；保存成功由 mutation invalidate） */
export const INBOX_SOURCES_KEY = ['inbox-sources'] as const

/** 归档根目录浏览的 queryKey：按「哪个来源 + 哪一层」区分，换层就是另一份缓存 */
export function inboxArchiveFolderKey(sourceId: number, path: string): readonly unknown[] {
  return ['inbox-archive-folder', sourceId, path]
}

/**
 * PUT /inbox/sources/{id} —— 更新来源。
 *
 * 只传要改的字段：后端用 `model_fields_set` 区分「显式传 null = 清空」与
 * 「压根没传 = 保持原值」，所以调用方不要把整个表单铺进 body（传 undefined 的
 * 字段在 JSON.stringify 里会消失，等于没传）。
 */
export async function updateInboxSource(
  id: number,
  body: components['schemas']['MessageSourceUpdateIn'],
): Promise<MessageSourceOut> {
  return inboxApi.put(`sources/${id}`, { json: body }).json<MessageSourceOut>()
}

/** 归档根目录浏览的一层（生成物 FolderBrowseOut：path / parent / dirs） */
export type ArchiveFolderLevel = components['schemas']['FolderBrowseOut']

/**
 * GET /inbox/folder-browse —— 逐层浏览可选的本地目录。
 *
 * `path` 为空 → 先给允许浏览的根目录列表；`source_id` 必填（后端按「这个来源归我管」
 * 授权：改归档根目录等于指定往哪写文件）。越界 / 不存在都是 400，不是空列表。
 */
export async function browseArchiveFolders(sourceId: number, path: string): Promise<ArchiveFolderLevel> {
  return inboxApi
    .get('folder-browse', { searchParams: { source_id: String(sourceId), path } })
    .json<ArchiveFolderLevel>()
}

/** 单条消息归档到本地文件夹的结果（生成物 ArchiveMessageOut） */
export type ArchiveMessageResult = components['schemas']['ArchiveMessageOut']

/**
 * POST /inbox/messages/{id}/archive —— 把附件**复制**到来源根目录下新建的「日期-事由」文件夹。
 *
 * **同步返回**，可能耗时 30–110 秒（后端要先 OCR 前两页，再问模型定文件夹名；
 * 模型带推理，单次命名实测能到 100 秒）：
 * 调用方必须自己给 pending 态，不能当「点一下立刻回来」的按钮用。
 * 幂等：已有成功归档时 `created=false` 并回报既有位置，不重复搬字节。
 *
 * `timeout: 180_000` 不能省：ky 默认 10 秒就掐响应，而这个接口正常就要跑到
 * 100 秒——不显式放大，用户每次都会先看到「请求超时」（后端其实还在跑，
 * 再点一次还会命中幂等）。后端模型时限是 60 秒、OCR 前两页另算，180 秒留够余量。
 */
/** 手动触发「回传件归位」：入队跑 OCR + 分段 + 认案 + 落案件文件夹（不阻塞请求）。 */
export async function fileInboxMessageToCase(id: number): Promise<{ success: boolean; queued: boolean }> {
  return inboxApi.post(`messages/${id}/file-to-case`).json<{ success: boolean; queued: boolean }>()
}

// ── 回传件归位台账 ──────────────────────────────────
//
// 端点：GET /inbox/returned-filings（可按消息 id 集合过滤）与
// POST /inbox/returned-filings/{id}/confirm（人工指定案件）。
// 挂载前缀已按后端路由核对，不猜。

/** 归位台账 query key 前缀（收件箱行徽标与抽屉共用；确认成功后由 mutation 失效） */
export const RETURNED_FILINGS_KEY = ['inbox-returned-filings'] as const

/**
 * GET /inbox/returned-filings —— 回传件归位台账。
 *
 * 只按**当前页消息**取：收件箱行上的徽标要的就是这一页每条的结论，而全量台账会随
 * 回传邮件一直增长。后端按 message_id 去重（已归位优先于待确认、再优先于失败），
 * 所以 limit 的单位是「消息数」而非「历史行数」——直接按本次消息条数要，
 * 加载多页后也不会被单条消息的失败历史吃光。
 */
export async function listReturnedFilings({ messageIds }: { messageIds: number[] }): Promise<ReturnedFiling[]> {
  // 空集合 = 没有任何消息要看：不能把空 `message_ids` 发下去，后端会当「不按消息过滤」
  // 把整本台账回回来（与 hook 的 enabled 一个口径，这里是最后一道闸）。
  if (messageIds.length === 0) return []
  const limit = String(Math.min(Math.max(messageIds.length, 1), 500))
  const res = await inboxApi
    .get('returned-filings', {
      searchParams: { message_ids: messageIds.join(','), limit },
    })
    .json<components['schemas']['ReturnedFilingListOut']>()
  return res.items
}

/**
 * POST /inbox/returned-filings/{id}/confirm —— 按台账里存的分段人工归位（**同步**）。
 *
 * 目标二选一：`caseId`（案件）或 `contractId`（委托合同 = 项目）。后端
 * `ReturnedFilingConfirmIn` 两个字段都可选、但**必须且只能给一个**，所以 body 只发
 * **有值的那个键**：同时带两个会被拒，带 `null` 也不算「没给」。
 *
 * ``timeout`` 不能沿默认 10s：确认要重放切份并把 N 份 PDF 写进案件卷宗，
 * 卷宗绑定到网络盘时十几秒是常态；超时后后端仍在写，用户重试反而容易叠副本。
 */
export async function confirmReturnedFiling(
  filingId: number,
  target: { caseId?: number; contractId?: number },
): Promise<ReturnedFiling> {
  const body = target.contractId == null ? { case_id: target.caseId } : { contract_id: target.contractId }
  return inboxApi
    .post(`returned-filings/${filingId}/confirm`, { json: body, timeout: 120_000 })
    .json<ReturnedFiling>()
}

export async function archiveInboxMessage(id: number): Promise<ArchiveMessageResult> {
  return inboxApi
    .post(`messages/${id}/archive`, { timeout: 180_000 })
    .json<ArchiveMessageResult>()
}

// ── 邮件 → 在办合同 自动关联候选 ──────────────────────────
//
// 一期只读：只给候选与理由，不写任何财务数据。律师看过后自己去合同里关联。

export interface ContractMatchCandidate {
  contract_id: number
  contract_name: string
  score: number
  reasons: string[]
  outstanding_amount: string | null
  fee_mode: string
  caveat: string
}

export interface ContractMatchResult {
  /** confident=有确定匹配（仍需求律师确认）/ suggested=弱候选 / none=无候选 */
  status: 'confident' | 'suggested' | 'none'
  candidates: ContractMatchCandidate[]
  extracted_amounts: string[]
  extracted_case_numbers: string[]
}

/** GET /inbox/messages/{id}/contract-match —— 这条邮件可能关联的在办合同 */
export async function getContractMatch(messageId: number): Promise<ContractMatchResult> {
  return inboxApi.get(`messages/${messageId}/contract-match`).json<ContractMatchResult>()
}
