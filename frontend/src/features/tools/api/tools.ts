import { createApiClient, UPLOAD_TIMEOUT_MS } from '@/lib/api'
import { filenameFromDisposition } from '@/lib/download'
import type { components } from '@/types/api-schema'
import { API_BASE_URL, withAuthToken } from './download'

/** 快捷工具资源：法院短信、要素式转换、DOC→DOCX。 */

export const automationApi = createApiClient({ prefix: '/api/v1/automation' })
export const docConvertApi = createApiClient({ prefix: '/api/v1/doc-convert' })
export const docConverterApi = createApiClient({ prefix: '/api/v1/doc-converter' })

/** 收法院短信：POST /automation/court-sms（响应为生成物 CourtSMSSubmitOut）。
 *  后端已为 data 补了嵌套 Schema（此前是裸 dict，{id} 结构 schema 未覆盖）；
 *  message 为 schema 未声明的业务失败文案字段，交联补充。 */
export async function submitCourtSms(content: string): Promise<number> {
  const res = await automationApi
    .post('court-sms', { json: { content } })
    .json<components['schemas']['CourtSMSSubmitOut'] & { message?: string }>()
  // 业务失败兜底：后端 200 + success:false 或缺 id 时，别拿 undefined 去轮询
  if (res.success === false || typeof res.data.id !== 'number') {
    throw new Error(res.message || '短信提交失败')
  }
  return res.data.id
}

/** 模板分类组（GET /doc-convert/mbid-list 的行，生成物 MbidCategoryOut；items 行即 ConvertTemplate） */
export type ConvertTemplateGroup = components['schemas']['MbidCategoryOut']

/** 模板列表 query key（DocConvertBody 订阅，外壳是 DocToolCard） */
export const CONVERT_TEMPLATES_KEY = ['doc-convert-templates'] as const

/** DOC→DOCX 历史列表/任务详情 key（ConverterHistoryDialog 订阅） */
export const converterHistoryKeys = {
  all: ['doc-converter-history'] as const,
  page: (page: number) => [...converterHistoryKeys.all, page] as const,
  job: (jobId: string | null) => [...converterHistoryKeys.all, 'job', jobId] as const,
}

/** 要素式转换历史 key（ConvertHistoryDialog 订阅；删除后按 all 前缀失效） */
export const convertHistoryKeys = {
  all: ['doc-convert-history'] as const,
  page: (group: string, page: number) => [...convertHistoryKeys.all, group, page] as const,
}

/** 文档解析历史/详情 key（ParseHistoryDialog 订阅） */
export const parseHistoryKeys = {
  all: ['doc-parse-history'] as const,
  page: (group: string, page: number) => [...parseHistoryKeys.all, group, page] as const,
  record: (id: number | null) => [...parseHistoryKeys.all, 'record', id] as const,
}

/** 法院短信处理历史 key（CourtSmsHistoryDialog 订阅） */
export const courtSmsHistoryKeys = {
  all: ['court-sms-history'] as const,
  page: (group: string, page: number) => [...courtSmsHistoryKeys.all, group, page] as const,
}

/** 要素式转换：取文书模板（按分类分组，GET /doc-convert/mbid-list，生成物 MbidListResponse），替代原型里写死的下拉 */
export async function listConvertTemplates(): Promise<ConvertTemplateGroup[]> {
  const res = await docConvertApi.get('mbid-list').json<components['schemas']['MbidListResponse']>()
  return res.categories ?? []
}

export interface ConvertResult {
  /** 转换产物（docx 二进制）。存 blob 而不是 objectURL：弹窗里可反复生成链接重下，不会过期失效 */
  blob: Blob
  filename: string
}

/** 要素式转换超时：后端 httpx 客户端是 60s，前端多等一会儿再放弃，别抢在后端前面断 */
export const DOC_CONVERT_TIMEOUT_MS = 90_000

/**
 * 要素式转换：multipart 传 file + mbid，返回转换后文书。
 * 注意：响应是二进制（docx），以 blob 取回，由调用方在点击下载时再生成 objectURL。
 */
export async function convertDocument(mbid: string, file: File): Promise<ConvertResult> {
  const body = new FormData()
  body.append('file', file, file.name)
  body.append('mbid', mbid)
  const res = await docConvertApi.post('convert', { body, timeout: DOC_CONVERT_TIMEOUT_MS })
  const blob = await res.blob()
  // 文件名由后端按卷宗命名约定给（序号-要素式文书名（案名）V1_日期.docx），
  // 头缺失时才回退「原名去后缀-要素式.docx」
  const filename = filenameFromDisposition(
    res.headers.get('content-disposition'),
    `${file.name.replace(/\.[^.]+$/, '')}-要素式.docx`,
  )
  return { blob, filename }
}

/**
 * DOC 转 DOCX 任务快照。
 * 对应后端 JobProgressOut：{ job: JobOut, items: ItemOut[] }——items 供完成弹窗
 * 展示文件明细（单件复制/下载）。
 */
export interface ConverterItem {
  id: string
  /** 展示名（原始文件名换成 .docx 后缀，与下载产物一致） */
  name: string
  /** 转换成功才有下载地址 */
  ok: boolean
  downloadUrl: string
}

export interface ConverterJob {
  jobId: string
  status: string
  total: number
  done: number
  failed: number
  items: ConverterItem[]
}

/** DOC 转 DOCX：提交 multipart files[]，返回任务 id（进度需轮询 getConverterJob）。
 *  响应为生成物 JobSubmitOut；success / message 是 schema 未声明的业务失败字段，交联补充 */
export async function createConverterJob(files: File[]): Promise<string> {
  const body = new FormData()
  for (const f of files) body.append('files', f, f.name)
  const res = await docConverterApi
    .post('jobs', { body, timeout: UPLOAD_TIMEOUT_MS })
    .json<components['schemas']['JobSubmitOut'] & { success?: boolean; message?: string }>()
  // 业务失败兜底：后端若返回 200 + success:false（或异常缺 job_id），别拿 undefined 去轮询
  if (res.success === false || !res.job_id) {
    throw new Error(res.message || '创建转换任务失败')
  }
  return res.job_id
}

/** 查转换进度（GET /doc-converter/jobs/{id}，生成物 JobProgressOut：{ job: JobOut, items: ItemOut[] }） */
export async function getConverterJob(jobId: string): Promise<ConverterJob> {
  const res = await docConverterApi.get(`jobs/${jobId}`).json<components['schemas']['JobProgressOut']>()
  // job / items 生成物声明为必有；字段级仍留缺省兜底，防后端异常路径
  const j = res.job
  const items: ConverterItem[] = (res.items ?? []).map((raw) => {
    const original = typeof raw.original_name === 'string' ? raw.original_name : '未命名'
    const url = typeof raw.download_url === 'string' ? raw.download_url : ''
    return {
      id: String(raw.id ?? ''),
      name: `${original.replace(/\.[^.]+$/, '')}.docx`,
      ok: url !== '',
      downloadUrl: url,
    }
  })
  return {
    jobId,
    status: j.status || 'pending',
    total: Number(j.total_files ?? 0),
    done: Number(j.converted_files ?? 0),
    failed: Number(j.failed_files ?? 0),
    items,
  }
}

/** 转换完成后的 ZIP 下载地址（带下载票据供 <a> 直链下载）。
 *  必须拼 API_BASE_URL：宿主注入绝对地址时（VITE_API_BASE_URL），裸 /api/v1 会打到宿主页面域上 404。 */
export async function converterDownloadUrl(jobId: string): Promise<string> {
  return withAuthToken(`${API_BASE_URL}/doc-converter/jobs/${jobId}/download`)
}

/** 单件转换产物下载地址（带下载票据） */
export async function converterItemDownloadUrl(jobId: string, itemId: string): Promise<string> {
  return withAuthToken(`${API_BASE_URL}/doc-converter/jobs/${jobId}/items/${itemId}/download`)
}

// ---------------------------------------------------------------------------
// 历史记录（DOC 转 DOCX 任务 / 要素式转换记录）
// ---------------------------------------------------------------------------

/** DOC 转 DOCX 历史任务列表分页（GET /doc-converter/jobs，生成物 JobListOut：{items: JobOut[], count, page, num_pages}） */
export type ConverterJobsPage = components['schemas']['JobListOut']

/** DOC 转 DOCX 历史任务列表项（前端域投影：total_files→total、converted_files→done 等改名）。
 *  行形状来自生成物 JobOut（ConverterJobsPage['items'][number]）。 */
export interface ConverterJobItem {
  id: string
  status: string
  total: number
  done: number
  failed: number
  hasZip: boolean
  createdAt: string
}

/** 分页列出历史转换任务（最新在前）；解析用生成物 JobListOut，再投影为 ConverterJobItem */
export async function listConverterJobs(
  page = 1,
): Promise<{ items: ConverterJobItem[]; count: number; page: number; num_pages: number }> {
  const res = await docConverterApi
    .get('jobs', { searchParams: { page: String(page) } })
    .json<ConverterJobsPage>()
  return {
    items: res.items.map((j) => ({
      id: j.id,
      status: j.status,
      total: j.total_files,
      done: j.converted_files,
      failed: j.failed_files,
      hasZip: j.download_url !== '',
      createdAt: j.created_at ?? '',
    })),
    count: res.count,
    page: res.page,
    num_pages: res.num_pages,
  }
}

/** 要素式转换历史记录项（GET /doc-convert/records 的行，生成物 DocConvertRecordOut） */
export type ConvertRecordItem = components['schemas']['DocConvertRecordOut']

/** 分页列出要素式转换历史（最新在前；status 可筛 success/failed；响应为生成物 DocConvertRecordListOut） */
export async function listConvertRecords(
  status?: string,
  page = 1,
): Promise<{ items: ConvertRecordItem[]; count: number; page: number; num_pages: number }> {
  return docConvertApi
    .get('records', { searchParams: { ...(status ? { status } : {}), page: String(page) } })
    .json<components['schemas']['DocConvertRecordListOut']>()
}

/** 要素式历史产物下载地址（带下载票据；同上必须拼 API_BASE_URL） */
export async function convertRecordDownloadUrl(recordId: number): Promise<string> {
  return withAuthToken(`${API_BASE_URL}/doc-convert/records/${recordId}/download`)
}

/** 删除一条要素式转换记录（产物文件随之后端清理） */
export async function deleteConvertRecord(recordId: number): Promise<void> {
  await docConvertApi.delete(`records/${recordId}`)
}

/**
 * 复制转换产物到**系统**剪贴板（后端 NSPasteboard 写 file-url，同 Finder ⌘C）。
 * 响应为生成物 ClipboardCopyOut（{success, copied, reason}）；后端非 macOS 时
 * 返回 reason=unsupported，调用方降级复制文件名。
 */
export async function copyConverterItemsToClipboard(
  jobId: string,
  itemIds: string[],
): Promise<components['schemas']['ClipboardCopyOut']> {
  return docConverterApi
    .post(`jobs/${jobId}/items/copy-to-clipboard`, { json: { item_ids: itemIds } })
    .json<components['schemas']['ClipboardCopyOut']>()
}
