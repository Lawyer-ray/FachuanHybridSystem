/** 续封申请书 API 客户端（/api/v1/documents/preservation-renewal）。
 *
 * `prefix` 用 `API_BASE_URL` 拼而不是写死 `/api/v1`：`API_BASE_URL` 允许被原生壳或本地
 * 调试写进 localStorage 覆盖，写死会让续封这条链路在换 base 时单独失效。
 */

import { API_BASE_URL, createApiClient } from '@/lib/api'
import { withDownloadTicket } from '@/lib/download-ticket'

import type { PartyDiff, PartySyncItem, RenewalDraft, RenewalRecordList } from './types'

export const preservationRenewalApi = createApiClient({
  prefix: `${API_BASE_URL}/documents/preservation-renewal`,
})

/** 抽取要读完所有文书（扫描件还要过 OCR），比普通请求宽得多；生成只做模板渲染。 */
export const EXTRACT_TIMEOUT_MS = 180_000

/** 流式抽取的**首个字节**超时：连上之后进度会一直来，但排队/OCR 起步可能要等几十秒。 */
export const STREAM_TIMEOUT_MS = 240_000

export interface RenewalProgress {
  stage: string
  percent: number
}
export const RENDER_TIMEOUT_MS = 120_000

/**
 * 上传一批法院文书，返回识别出的要素（多份一起识别，跨文书合并同一账户）。
 *
 * `caseId` 可选：带上后端会去案件档案取该案的书记员/法官/执行员写进 `court_contacts`
 * （续封书要寄回法院，收件人与电话得跟着案件走）；不带就是「没关联案件」，
 * 联系人只能律师手工核对。表单字段名是 `case_id`（后端 `Form(default=None)`）。
 */
export async function extractDraft(files: File[], caseId?: number | null): Promise<RenewalDraft> {
  const body = draftFormData(files, caseId)
  return preservationRenewalApi
    .post('extract', { body, timeout: EXTRACT_TIMEOUT_MS })
    .json<RenewalDraft>()
}

/** `/extract` 与 `/extract/stream` 共用的 multipart 体：文件 + 可选 `case_id`。 */
function draftFormData(files: File[], caseId?: number | null): FormData {
  const body = new FormData()
  for (const file of files) body.append('files', file)
  if (caseId != null) body.append('case_id', String(caseId))
  return body
}

/**
 * 流式抽取：边跑边回报阶段，最终一行给 draft。
 *
 * 为什么不用普通的 `/extract`：扫描件要过 OCR，一次几十秒。没有阶段回报时律师只能盯着
 * 转圈猜"是不是卡死了"，而假的进度条比没有更糟——这里报的每一句都来自后端的真实阶段。
 * 事件格式是 NDJSON（一行一个 JSON），所以按行切、按 `\n` 缓存半行。
 */
export interface ExtractedDraft {
  draft: RenewalDraft
  /** 识别留痕的行 id；生成时回传，让这条记录从「已识别」升级成「已生成」而不是新开一行 */
  recordId: number | null
}

/** 流式版的 `/extract`；`caseId` 口径与它完全一致（带了才去查案件联系人）。 */
export async function extractDraftStream(
  files: File[],
  onProgress: (progress: RenewalProgress) => void,
  caseId?: number | null,
): Promise<ExtractedDraft> {
  const body = draftFormData(files, caseId)
  const response = await preservationRenewalApi.post('extract/stream', {
    body,
    timeout: STREAM_TIMEOUT_MS,
  })
  if (!response.body) throw new Error('当前浏览器不支持流式读取')
  return readDraftStream(response.body, onProgress)
}

/**
 * 把 NDJSON 流读成 draft（**纯函数，可单测**）。
 *
 * 单独抽出来是因为"按行切 + 缓存半行"这段最容易写错：网络分片会从任意字节处切开，
 * 一个 `{"stage":"已读完 1/2 份"}` 可能被劈成两次 read。这里只做拼行，不管网络。
 */
export async function readDraftStream(
  stream: ReadableStream<Uint8Array>,
  onProgress: (progress: RenewalProgress) => void,
): Promise<ExtractedDraft> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let draft: RenewalDraft | null = null
  let recordId: number | null = null

  const consume = (line: string) => {
    const trimmed = line.trim()
    if (!trimmed) return
    const event = JSON.parse(trimmed) as {
      stage?: string
      percent?: number
      draft?: RenewalDraft
      record_id?: number
      error?: string
    }
    if (event.error) throw new Error(event.error)
    if (event.draft) {
      draft = event.draft
      recordId = event.record_id ?? null
    } else if (event.stage) onProgress({ stage: event.stage, percent: event.percent ?? 0 })
  }

  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) consume(line)
  }
  if (buffer.trim()) consume(buffer)

  if (!draft) throw new Error('识别没有返回结果，请重试')
  return { draft, recordId }
}

/** 用（可能已被律师改过的）要素渲染 docx，直接拿二进制。 */
export async function renderDraft(draft: RenewalDraft): Promise<Blob> {
  return preservationRenewalApi
    .post('render', { json: draft, timeout: RENDER_TIMEOUT_MS })
    .blob()
}

export async function listRecords(status?: string): Promise<RenewalRecordList> {
  return preservationRenewalApi
    .get('records', {
      searchParams: status ? { status } : {},
    })
    .json<RenewalRecordList>()
}

/**
 * 渲染并**把原始文书逐页附在文末**（法官打印后能直接翻到原裁定）。
 *
 * 附件必须是二进制，所以这条走 multipart：`draft` 当 JSON 字符串塞进表单，
 * `files` 是原件。`/render` 那条纯 JSON 的路留给 MCP 与脚本。
 */
export async function renderDraftAttached(
  draft: RenewalDraft,
  files: File[],
  recordId?: number | null,
): Promise<Blob> {
  const body = new FormData()
  body.append('draft', JSON.stringify(draft))
  if (recordId != null) body.append('record_id', String(recordId))
  for (const file of files) body.append('files', file)
  return preservationRenewalApi.post('render/attached', { body, timeout: RENDER_TIMEOUT_MS }).blob()
}

/** 比对识别出的当事人与系统档案（只读，不改任何数据）。 */
export async function fetchPartyDiff(draft: RenewalDraft): Promise<PartyDiff[]> {
  const result = await preservationRenewalApi
    .post('party-diff', { json: draft, timeout: 30_000 })
    .json<{ items: PartyDiff[] }>()
  return result.items
}

/** 把律师确认过的字段写回系统当事人档案，返回实际改动的条目数。 */
export async function syncParties(items: PartySyncItem[]): Promise<number> {
  const result = await preservationRenewalApi
    .post('party-sync', { json: { items }, timeout: 30_000 })
    .json<{ updated: number }>()
  return result.updated
}

/**
 * 取回某条留痕的要素，供接着改、重新生成。
 *
 * `status=draft` 的记录只有识别没有产物——没有这条端点，律师识别完关掉弹窗就回不去了。
 */
export async function loadRecordDraft(recordId: number): Promise<RenewalDraft> {
  return preservationRenewalApi.get(`records/${recordId}/draft`).json<RenewalDraft>()
}

/** 留痕产物下载地址（走一次性票据，不能直接 window.open 带 JWT）。 */
export async function recordDownloadUrl(recordId: number): Promise<string> {
  return withDownloadTicket(`${API_BASE_URL}/documents/preservation-renewal/records/${recordId}/download`)
}

export async function deleteRecord(recordId: number): Promise<void> {
  await preservationRenewalApi.delete(`records/${recordId}`)
}

/** 发到律师本机微信「文件传输助手」的回执。
 *
 * `chat_id` / `file_count` 写成可选：后端这条端点与前端并行落地，回执字段可能晚一步
 * 出现（或旧部署里根本没有）。前端只用它们做提示文案，缺了也得能报成功。
 */
export interface SendRenewalWechatResult {
  success: boolean
  message: string
  /** 投递目标会话标识（后端回执原文，通常是「文件传输助手」） */
  chat_id?: string
  /** 本次实际投递的文件数 */
  file_count?: number
}

/** 投递要把 docx 真的写进本机微信，比普通请求慢得多，给 60s。 */
export const WECHAT_SEND_TIMEOUT_MS = 60_000

/**
 * 把某条留痕的产物推到律师本机的微信「文件传输助手」。
 *
 * 业务失败是 HTTP 200 + `{ success: false, message }`（与本域其它端点同一套信封），
 * 这里直接 throw 掉：调用方只需要一条 `catch → toast.error(errMessage(...))` 的路，
 * 后端文案会经 `Error.message` 原样透出去。
 */
export async function sendRenewalToWechat(recordId: number): Promise<SendRenewalWechatResult> {
  const result = await preservationRenewalApi
    .post(`records/${recordId}/send-wechat`, { timeout: WECHAT_SEND_TIMEOUT_MS })
    .json<SendRenewalWechatResult>()
  if (!result.success) throw new Error(result.message || '发到传输助手失败')
  return result
}

/** 触发浏览器下载并释放 object URL。抽成函数是为了让「用完必须 revoke」只有一处。 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}
