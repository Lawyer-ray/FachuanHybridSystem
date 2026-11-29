import { documentsApi } from './case-documents'

/**
 * 归档文书的**替换词预览**（模板项点「眼睛」时看的那一屏）。
 *
 * ═══ 这是第三种预览，别和另外两种混 ═══
 * 归档清单里一项可能有两种完全不同的「预览」：
 * 1. **替换词预览**（本文件）：用于 ⚡ 模板项。读模板 docx 里的 jinja 占位符，
 *    把当前合同/案件上下文套进去，逐条列出「占位符 → 替换后的值」。它预览的是
 *    **将要生成的那份文书的内容**，文件还不存在。
 * 2. **合并件预览**（`api/archive.ts` 的 `archiveItemUrl(..., preview=true)`）：
 *    用于已经有材料的清单项。后端把该项下多个文件合并成一份 PDF 返回。
 * 3. **原件预览**（`archiveMaterialUrl`）：看单份材料本身。
 *
 * 端点挂在 `/api/v1/documents/contracts/{id}/…`（`apps/documents/api/generation_api.py`），
 * 注意前缀是 **documents**、路径段里又有一个 **contracts** —— 与 `/api/v1/contracts/…`
 * 那套归档端点不是同一棵路由树。
 */
/** 一行占位符：`status='empty'` 表示上下文里没有值（模板里会渲染成空） */
export interface ArchivePreviewRow {
  key: string
  value: string
  status: 'ok' | 'empty'
}

export interface ArchivePreviewResult {
  success: boolean
  data?: ArchivePreviewRow[]
  has_overrides?: boolean
  error?: string
}

/**
 * 取某个归档模板的替换词预览。
 *
 * `template_subtype` 就是清单项的 `template` 字段（`case_cover` / `closing_archive_register`
 * / `inner_catalog` / `lawyer_work_log` …），不是清单项的 `code`。
 */
export async function getArchiveTemplatePreview(
  contractId: number,
  templateSubtype: string,
): Promise<ArchivePreviewResult> {
  return documentsApi
    .get(`contracts/${contractId}/archive-preview`, { searchParams: { template_subtype: templateSubtype } })
    .json<ArchivePreviewResult>()
}

/** 该模板是否被人工改过替换词（弹窗里决定要不要显示「撤销修改」） */
export async function getArchiveOverrides(
  contractId: number,
  templateSubtype: string,
): Promise<{ overrides: Record<string, string>; has_overrides: boolean }> {
  const r = await documentsApi
    .get(`contracts/${contractId}/archive-placeholder-overrides`, {
      searchParams: { template_subtype: templateSubtype },
    })
    .json<{ success: boolean; data: { overrides: Record<string, string>; has_overrides: boolean } }>()
  return r.data ?? { overrides: {}, has_overrides: false }
}

/**
 * 保存人工改过的替换词。
 *
 * 只提交**改过的键**：后端 `save_override` 是整份覆盖表落库，把没动的键也写进去
 * 等于把「跟着合同自动变」的那部分钉死成当时的值。
 */
export async function saveArchiveOverrides(
  contractId: number,
  templateSubtype: string,
  overrides: Record<string, string>,
): Promise<void> {
  await documentsApi.post(
    `contracts/${contractId}/archive-placeholder-overrides`,
    { json: { overrides }, searchParams: { template_subtype: templateSubtype } },
  )
}

/** 撤销人工修改，恢复为自动提取的值 */
export async function deleteArchiveOverrides(contractId: number, templateSubtype: string): Promise<void> {
  await documentsApi.delete(`contracts/${contractId}/archive-placeholder-overrides`, {
    searchParams: { template_subtype: templateSubtype },
  })
}
