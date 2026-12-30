import { createApiClient, UPLOAD_TIMEOUT_MS } from '@/lib/api'
import type { components } from '@/types/api-schema'

import { contractFolderApi } from './client'

/** 律所 OA 的「打开归档页」半自动入口（服务端开浏览器，本机地址，不是前端跳转） */
const oaArchiveApi = createApiClient({ prefix: '/api/v1/oa-archive' })

/**
 * 归档整备动作的超时（ky 默认 10s，会被后端**正在做的事**活活掐断）。
 *
 * 生成归档文件夹要逐份走 LibreOffice 把 docx 转 PDF（后端单次上限 60s）再合并，
 * 同步案件材料、整批 A4 缩放同样是逐文件 IO；180s = 三次转换 + 合并的余量。
 * 超时在界面上只表现为「请求超时」，而后端其实还在落盘——律师会以为没生成，再点一次。
 */
const ARCHIVE_LONG_ACTION_TIMEOUT_MS = 180_000

type Schemas = components['schemas']

/**
 * 归档（**项目级**，不是案件级）的那一整套后端能力。
 *
 * ═══ 与 Django admin 的关系 ═══
 * admin 的「归档检查清单」（`admin/contracts/contract/partials/finalized_materials.html`
 * + `admin/mixins/archive_mixin.py`）是这条链路的原型实现；本文件把它的端点逐条
 * 对齐到 REST（全部在 `apps/contracts/api/archive_api.py`），路径口径见各函数注释。
 * 两边读的是同一套 `ARCHIVE_CHECKLIST` 常量（`services/archive/constants.py`，
 * 非诉 12 项 / 诉讼 20 项 / 刑事 18 项），所以清单内容天然一致。
 *
 * ═══ 前缀陷阱（实测踩过）═══
 * 归档端点的 router 写在 `/{contract_id}/…` 上，挂在 `/contracts` 下 ⇒
 *   ✅ `/api/v1/contracts/448/archive/checklist`
 *   ❌ `/api/v1/contracts/contracts/448/archive/checklist`（多一个 contracts 段，404）
 * 所以这里用 `contractFolderApi` 而不是 `contractsApi`。
 */

/**
 * 一条归档材料。
 *
 * 后端 schema 里 `materials` 声明为 `list[dict[str, Any]]`（生成物是
 * `{[key: string]: unknown}[]`），这里收窄成本页真正渲染的字段——多出来的键
 * （`source` / `order` / `file_path`）运行时都在，但界面不读。
 */
export interface ArchiveMaterial {
  id: number
  original_filename: string
  /** MaterialCategory 代码值（contract_original / archive_document / case_material…） */
  category: string
  /** 来源标识（contract / template / case / manual…） */
  source: string
  /** 来源中文标签：「合同正本」「自动生成」「案件同步」「手动上传」「监督卡」… */
  source_label: string
  order: number
}

export type ArchiveChecklistItem = Omit<Schemas['ChecklistItemOut'], 'materials'> & {
  materials: ArchiveMaterial[]
}

export type ArchiveChecklist = Omit<Schemas['ChecklistOut'], 'items'> & {
  items: ArchiveChecklistItem[]
}

export type ArchiveFolderResult = Schemas['GenerateArchiveFolderOut']
export type ArchiveSyncResult = Schemas['SyncCaseMaterialsOut']
export type ArchiveScaleResult = Schemas['ScaleToA4Out']
export type ArchiveUploadResult = Schemas['UploadArchiveItemOut']

/**
 * 归档检查清单 + 完成度。
 *
 * `items[].source` 决定这一项的材料从哪来，界面要据此换说法：
 * `template`（系统生成）/ `contract`（合同正本）/ `case`（从案件材料同步）/ `manual`（手动传）。
 *
 * ⚠️ `items` 永远是**全量**（含模板项），`compact_archive` 只影响统计口径：
 * 后端把 `total_count` / `completed_count` 算在「非模板项」上（精简模式下再剔掉
 * 未完成的），但返回的 `items` 不做过滤。所以**精简视图的过滤在前端做**，
 * 判据与 admin 的 `x-show="!compactMode || isTemplate || completed"` 完全一致。
 */
export async function getArchiveChecklist(contractId: number): Promise<ArchiveChecklist> {
  return contractFolderApi.get(`${contractId}/archive/checklist`).json<ArchiveChecklist>()
}

/** 生成归档文件夹：模板文书 + 合并 PDF（需要先绑定文件夹，否则后端回 errors） */
export async function generateArchiveFolder(contractId: number): Promise<ArchiveFolderResult> {
  return contractFolderApi
    .post(`${contractId}/archive/generate-folder`, { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<ArchiveFolderResult>()
}

/**
 * 归档文件夹里**已经生成**的一份产物（1-封面 / 2-登记表 / 3-目录 / 4-案卷材料 / 5-Final…）。
 *
 * 后端按「前缀 + 最新修改时间」去重后才返回：同一个前缀会有多份日期变体
 * （`_20261202` / `_20261202_1` / `_20261203`），列表里只留每类最新的一份。
 */
export interface ArchiveProductFile {
  name: string
  size_bytes: number
  /** 是不是「5-Final案卷材料」整卷 PDF */
  is_final_pdf: boolean
  /** ISO 时间串（服务端时区）；后端读不到时为 null */
  modified_at: string | null
}

/**
 * 归档文件夹里已经生成的产物（**读盘，不生成**）。
 *
 * 为什么不能只靠 `generateArchiveFolder` 的回包：那份回包只活在这一次请求里，
 * 组件状态一刷新就没了——盘上的 5-Final 明明在，界面却写着「还没有生成归档文件夹」。
 * 工作台打开时用这个接口把「上次生成了什么」读回来，才谈得上「查看完整卷宗」。
 */
export interface ArchiveProducts {
  has_folder: boolean
  /** 本地存储是磁盘绝对路径；云存储是 provider 路径 */
  archive_dir: string
  is_cloud: boolean
  files: ArchiveProductFile[]
  final_pdf_name: string | null
  /** 整卷页数（只有本地存储才算得出来；云端为 null） */
  final_pdf_page_count: number | null
  final_pdf_size_bytes: number | null
  final_pdf_modified_at: string | null
}

/** 读归档文件夹里已经生成的产物（只读盘，不触发生成；没绑定/没生成时 has_folder=false） */
export async function getArchiveProducts(contractId: number): Promise<ArchiveProducts> {
  return contractFolderApi.get(`${contractId}/archive/products`).json<ArchiveProducts>()
}

/** 一份「不是 A4」的材料（A4 体检结果） */
export interface ArchiveA4Miss {
  material_id: number
  filename: string
  /** `pdf` = 逐页量出来的；`docx` = 读文档页面设置（`sectPr/pgSz`） */
  kind: string
  /** PDF 总页数；docx 恒为 0（不渲染数不出页数） */
  pages: number
  /** PDF 里非 A4 的页数；docx 恒为 0 */
  non_a4_pages: number
  /** 出现过的非 A4 尺寸，如 `612×792` */
  sizes: string[]
}

/**
 * 归档材料的 A4 体检（**只读**：打开数页面尺寸 / 读 docx 的页面设置，不改文件、不写库）。
 *
 * 用途是「让律师在生成之前就看见」：上传/同步进来的 Letter 扫描件、按 Letter 排版的 Word，
 * 清单上当场就该有小签。生成卷宗时这些页会被自动缩进 A4 画布（回包 `a4_normalized_pages` 报页数）。
 */
export interface ArchiveA4Report {
  /** 体检过几份材料（PDF + DOCX） */
  checked: number
  /** 打不开/路径失效的份数（不算成非 A4，也不让整份体检失败） */
  unreadable: number
  /** PDF 总页数（docx 不渲染，数不出页数） */
  total_pages: number
  non_a4_pages: number
  non_a4: ArchiveA4Miss[]
}

/** 读归档材料的 A4 体检结果 */
export async function getArchiveA4Report(contractId: number): Promise<ArchiveA4Report> {
  return contractFolderApi.get(`${contractId}/archive/a4-report`).json<ArchiveA4Report>()
}

/** 从案件材料同步归档（把案件中已有的起诉状/证据等拷进归档项） */
export async function syncCaseMaterials(contractId: number): Promise<ArchiveSyncResult> {
  return contractFolderApi
    .post(`${contractId}/archive/sync-case-materials`, { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<ArchiveSyncResult>()
}

/** 单项生成归档文书的回执（模板项单独重出一份） */
export interface GenerateSingleDocResult {
  success: boolean
  template_subtype: string | null
  filename: string | null
  material_id: number | null
  error: string | null
}

/** 单独重出某一个模板项的归档文书（admin 行内「生成」的同名动作） */
export async function generateArchiveItemDoc(
  contractId: number,
  itemCode: string,
): Promise<GenerateSingleDocResult> {
  return contractFolderApi
    .post(`${contractId}/archive/generate-doc/${encodeURIComponent(itemCode)}`, {
      timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS,
    })
    .json<GenerateSingleDocResult>()
}

/**
 * 案件材料 → 归档项 的映射预览：同步之前先看会落到哪一项。
 *
 * 后端回的是 `CaseMaterialMatchMapOut{success, data}` 信封，映射本体在 `data` 里
 * （`summary` / `unmatched_case_materials` / …）；直返整个响应体的话调用方读
 * `map.summary` 恒为 undefined，预览会一直显示「没有能匹配上的材料」。
 */
export async function getCaseMaterialMatchMap(contractId: number): Promise<Record<string, unknown>> {
  const res = await contractFolderApi
    .get(`${contractId}/archive/case-material-match-map`)
    .json<Schemas['CaseMaterialMatchMapOut']>()
  return res.data
}

/** 生成「律师办案工作日记」正文（落成替换词覆盖；仅常法顾问合同） */
export async function generateWorkLogContent(
  contractId: number,
): Promise<{ success: boolean; content_preview: string; is_real: boolean }> {
  return contractFolderApi
    .post(`${contractId}/archive/generate-work-log`, { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<{ success: boolean; content_preview: string; is_real: boolean }>()
}

/** 把学到的分类规则导出成数据文件（全局 + 仅管理员） */
export async function exportArchiveRulesCode(): Promise<{
  success: boolean
  message: string
  rule_count: number
  category_count: number
  path: string | null
}> {
  return contractFolderApi
    .post('archive/export-rules-code', { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<{
      success: boolean
      message: string
      rule_count: number
      category_count: number
      path: string | null
    }>()
}

/**
 * 重置并重新同步案件材料（admin「重置并重新同步案件材料」的同名端点）。
 *
 * 与 `syncCaseMaterials` 的差别：它先清掉按案件材料同步进来的旧条目再整批重建，
 * 用来收拾「同步规则改过 / 案件材料删过」之后堆出来的僵尸条目。代价是重扫一遍，
 * 所以放在「更多」菜单里，不做成常驻按钮。
 */
export async function resetAndResyncCaseMaterials(contractId: number): Promise<ArchiveSyncResult> {
  return contractFolderApi
    .post(`${contractId}/archive/reset-and-resync`, { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<ArchiveSyncResult>()
}

/** 监督卡自动检测的回执：`found` 才是判据，`error` 只是原因 */
export interface SupervisionCardResult {
  success: boolean
  found: boolean
  page_number: number | null
  material_id: number | null
  error: string | null
}

/**
 * 检测并提取「办案质量监督卡」（与 admin 的同名动作同一个服务）。
 *
 * 这一项在清单里是**必填**、且只能从合同 PDF 末页里认出来——没有这个入口，
 * 律师就得回后台点一下再刷新，而工作台本身已经能做完其余全部步骤。
 */
export async function detectSupervisionCard(contractId: number): Promise<SupervisionCardResult> {
  return contractFolderApi
    .post(`${contractId}/archive/detect-supervision-card`, { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<SupervisionCardResult>()
}

/** 把所有非 A4 的 PDF 页面缩放到 A4（打印/入卷规范） */
export async function scaleArchiveToA4(contractId: number): Promise<ArchiveScaleResult> {
  return contractFolderApi
    .post(`${contractId}/archive/scale-to-a4`, { timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS })
    .json<ArchiveScaleResult>()
}

/** 精简视图开关（只显示模板项与已完成项）。返回落库后的新值，不要用本地状态猜 */
export async function toggleCompactArchive(contractId: number): Promise<{ compact_archive: boolean }> {
  return contractFolderApi.post(`${contractId}/archive/toggle-compact`).json<{ compact_archive: boolean }>()
}

/** 给某一个清单项上传材料（`category` 就是清单项的 `code`） */
export async function uploadArchiveItem(
  contractId: number,
  itemCode: string,
  file: File,
): Promise<ArchiveUploadResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('category', itemCode)
  return contractFolderApi
    .post(`${contractId}/archive/upload`, { body: form, timeout: UPLOAD_TIMEOUT_MS })
    .json<ArchiveUploadResult>()
}

/** 删除一条归档材料（只删这条，不动清单项本身） */
export async function deleteArchiveMaterial(contractId: number, materialId: number): Promise<void> {
  await contractFolderApi.delete(`${contractId}/archive/materials/${materialId}`)
}

/**
 * 确认归档 —— **用这个端点，不要用 `PUT /contracts/{id}` 改 status**。
 *
 * `POST /archive/confirm` 走 `archive_query_service.confirm_archive`：改项目状态
 * **并**把名下所有在办案件一并结案（与 admin 的「确认归档」同一个 service）。
 * 直接 PUT 状态只会改到合同那一行，案件还挂在「在办」。
 */
export async function confirmArchive(contractId: number): Promise<{ success: boolean; message: string }> {
  return contractFolderApi.post(`${contractId}/archive/confirm`).json<{ success: boolean; message: string }>()
}

/* 下载 / 预览地址搬到 `archive-urls.ts`：三个纯字符串拼接连同注释要 40 行，把本文件顶过
   ESLint 的 `max-lines: 450`。这里原样 re-export，调用方的 import 路径不用改。 */
export { archiveFinalPdfUrl, archiveItemUrl, archiveMaterialUrl } from './archive-urls'

/* ============ 材料排序 / 移动 / 批量动作（对标 admin 的拖拽与工具栏） ============ */

/**
 * 保存某一清单项内子项的顺序。
 *
 * 后端 `ReorderIn.orders` 是 `{清单项 code: [材料 id, …]}`，**一次可提交多项**；
 * 界面只拖一项，所以这里总只带一条键。顺序要在前端先算好（拖拽时的乐观更新），
 * 后端不做排序推断。
 */
export async function reorderArchiveMaterials(contractId: number, orders: Record<string, number[]>): Promise<void> {
  await contractFolderApi.post(`${contractId}/archive/reorder`, { json: { orders } })
}

/** 把一条材料移到另一个清单项（admin 的「移动到…」菜单；这里是拖到另一项上） */
export async function moveArchiveMaterial(contractId: number, materialId: number, targetCode: string): Promise<void> {
  await contractFolderApi.post(`${contractId}/archive/materials/${materialId}/move`, { json: { target_code: targetCode } })
}

/** 清空本项目**全部**归档材料（整批一个事务，返回删掉的条数）。已归档状态不受影响 */
export async function clearAllArchiveMaterials(contractId: number): Promise<{ deleted_count: number }> {
  return contractFolderApi.post(`${contractId}/archive/clear-all`).json<{ deleted_count: number }>()
}

/**
 * 从历史上已归档的材料里学习文件名词 → 归档项的映射规则（全局动作，**仅管理员**）。
 *
 * 非管理员会拿到 403（后端 `ensure_admin_request`）。不要在前端猜权限、也不要把
 * 按钮藏起来：藏起来会让人以为「这功能不存在」，点了报 403 才知道是权限问题。
 */
export async function learnArchiveRules(): Promise<{ success: boolean; learned: number; updated: number; skipped: number; message: string }> {
  return contractFolderApi.post('archive/learn-rules').json<{
    success: boolean
    learned: number
    updated: number
    skipped: number
    message: string
  }>()
}

/**
 * 打开律所 OA 的归档页（半自动：服务端登录 + 搜到该案 + 预填小结，浏览器留在人手里）。
 *
 * 它**不开在本机浏览器**，而是在跑后端的机器上起一个 Playwright 窗口；返回的
 * `message` 是给人看的确认话术，不要翻译成「已打开」——地址在一本机还是服务器上，
 * 只有后端知道。
 */
export async function openArchiveInOA(
  contractId: number,
  input: { description?: string; siteName?: string } = {},
): Promise<{ success: boolean; message: string }> {
  return oaArchiveApi
    .post('open-oa', {
      json: {
        contract_id: contractId,
        description: input.description ?? '详见卷宗',
        site_name: input.siteName ?? '金诚同达OA',  // privacy-allow OA 对接名
      },
    })
    .json<{ success: boolean; message: string }>()
}

/* ============ 全自动提交归档到 OA（apply + 轮询 session） ============ */
/**
 * 归档会话：`ArchiveSessionOut`。
 *
 * `status` 的取值就是后端 `ArchiveSessionStatus` 的五态 ——
 * pending / in_progress / completed / failed / cancelled
 * （`backend/apps/oa_filing/models/archive_session.py:10`）。终态只认后三个。
 */
export type OAArchiveSession = Schemas['ArchiveSessionOut']

/**
 * 提交归档材料到律所 OA（后台线程跑 Playwright，立即返回 session，结果靠轮询）。
 *
 * ═══ file_paths 必须是**本机绝对路径**，不是下载链接 ═══
 * 后端先按路径反查合同（`stamp_lookup_service.lookup_by_file_path`：取文件所在目录
 * 的父链去命中 `CaseFolderBinding` / `ContractFolderBinding`），再由 Playwright
 * `set_input_files` 上传（`oa_scripts/jtn/archive/playwright_archive.py:234`）——
 * 两步都只认本机磁盘上的真实文件。所以调用方要用归档文件夹的**绝对路径**拼文件名。
 *
 * ⚠️ 反查不到合同、路径越出绑定目录、或该合同没有律所案件编号，后端回的文案各不相同
 * （前两者一律 404「无法根据文件路径找到关联合同」，无权与不存在同款，防探测他人合同）。
 * 前端不做猜测，原样展示。
 */
export async function applyArchive(filePaths: string[], siteName = '金诚同达OA'): Promise<OAArchiveSession> {
  return oaArchiveApi
    .post('apply', { json: { file_paths: filePaths, site_name: siteName } })  // privacy-allow OA 对接名
    .json<OAArchiveSession>()
}

/** 轮询归档会话。属主校验在服务端：别人的会话与不存在同样 404（安全审计 A-04） */
export async function getArchiveSession(sessionId: number): Promise<OAArchiveSession> {
  return oaArchiveApi.get(`session/${sessionId}`).json<OAArchiveSession>()
}

/**
 * 申请开票：服务端 Playwright 打开律所 OA 开票申请页，自动预填 普票/金额/备注（不提交）。
 *
 * ═══ 与 admin 同一条链路 ═══
 * admin 的「申请开票」（`contract/partials/finance.html`）与前端三个入口都调本端点：
 * 有律所ID（`law_firm_oa_guid`）直达 FapiaoRequestReg.aspx，否则按案号搜案进入，
 * 进入后预填 发票类型=普票 / 未开票金额（回退固定律师费）/ 备注（案号-案件名称）。
 * 调用入口统一在 `src/lib/invoice-oa-open.ts`，不要在外面直接拼 OA 地址。
 */
export async function openInvoiceInOA(
  contractId: number,
  input: { siteName?: string } = {},
): Promise<{ success: boolean; message: string }> {
  return oaArchiveApi
    .post('open-invoice', {
      json: { contract_id: contractId, site_name: input.siteName ?? '金诚同达OA' },  // privacy-allow OA 对接名
    })
    .json<{ success: boolean; message: string }>()
}

/** 申请开票（远程接管版）：后端无头预填（不提交）→ 返回 session_id 给 BrowserTakeoverDialog 接管；旧 `openInvoiceInOA` 保留给 admin。 */
export async function startInvoiceTakeover(
  contractId: number,
  input: { siteName?: string } = {},
): Promise<{ session_id: string; status: string; url: string; contract_id?: number | null }> {
  return oaArchiveApi
    .post('invoice-takeover', {
      json: { contract_id: contractId, site_name: input.siteName ?? '金诚同达OA' },  // privacy-allow OA 对接名
      timeout: ARCHIVE_LONG_ACTION_TIMEOUT_MS,
    })
    .json<{ session_id: string; status: string; url: string; contract_id?: number | null }>()
}

export { startArchiveTakeover, startStampTakeover } from './oa-takeover'
