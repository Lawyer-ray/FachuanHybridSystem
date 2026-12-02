import { UPLOAD_TIMEOUT_MS } from '@/lib/api'

import type { CaseFolderBindingInfo, ContractFolderBindingInfo, FolderBrowseLevel, FolderEntries } from '../types'
import { casesApi, contractFolderApi, contractsApi } from './client'

/* ============ 绑定文件夹（案件卡「文件夹视图」+ 右栏「合同文件夹」树共用） ============ */

export type FolderOwnerKind = 'case' | 'contract'

/**
 * 文件夹端点所属的客户端（与 `./client` 里分开的两个实例一一对应）。
 *
 * 合同文件夹与合同 CRUD **前缀不同名**：folder 端点路径是 `/{contract_id}/…`，
 * 挂在 `/contracts` 下 → `/api/v1/contracts/{id}/folder-entries`（没有第二个
 * `contracts` 段）；合同 CRUD 的 `contracts/{id}` 才拼出 `/contracts/contracts/{id}`。
 * 两者曾共用同一个 `/contracts/contracts` 客户端，实测 folder-entries 404。
 */
function folderApi(kind: FolderOwnerKind) {
  return kind === 'case' ? casesApi : contractFolderApi
}

/** 案件文件夹绑定（未绑定时端点返回 null；404 = 案件不存在/无权） */
export async function getCaseFolderBinding(caseId: number): Promise<CaseFolderBindingInfo | null> {
  return casesApi.get(String(caseId) + '/folder-binding').json<CaseFolderBindingInfo | null>()
}

/**
 * 合同（项目）文件夹绑定。
 *
 * **未绑定时后端返回 `null` 而不是 404**——所以调用方可以用它决定要不要去拉目录：
 * 不先查绑定就直打 `folder-entries`，未绑定的项目会得到一条 404（控制台噪音，
 * 界面上也只是一句兜底错误，律师分不清「没绑」还是「目录坏了」）。
 */
export async function getContractFolderBinding(contractId: number): Promise<ContractFolderBindingInfo | null> {
  return contractsApi.get(String(contractId) + '/folder-binding').json<ContractFolderBindingInfo | null>()
}

/**
 * 手工绑定合同文件夹（服务器上的绝对路径）。
 *
 * 为什么允许手工绑：项目从「材料包归案」建出来、或老数据没走过扫描流程时，
 * 根本没有绑定记录——没有绑定就没有文件夹树、没有合同文件可看。给一个输入路径
 * 的小入口，比让律师去 admin 里找要快得多。
 */
export async function bindContractFolder(
  contractId: number,
  folderPath: string,
  storageType = 'local',
): Promise<ContractFolderBindingInfo> {
  return contractsApi
    .post(String(contractId) + '/folder-binding', {
      json: { folder_path: folderPath, storage_type: storageType },
    })
    .json<ContractFolderBindingInfo>()
}

/**
 * 「找到或创建并绑定」合同文件夹的结果（`POST /contracts/{id}/folder-binding/ensure`）。
 *
 * `created:false` 不是失败：已经绑过且目录还在时直接回现有绑定（幂等），律师重跑一次
 * 也不会得到第二个同名目录。
 */
export interface EnsureContractFolderResult {
  success: boolean
  /** 服务端找到/建好并绑上的绝对路径（空串 = 没绑上，看 `message`） */
  folder_path: string
  /** true = 这次真新建了目录；false = 幂等命中已有绑定 */
  created: boolean
  message: string
}

/**
 * 让**服务端**在它允许的根目录下找到或创建 `<根>/<name>`，并把它绑成该合同的文件夹。
 *
 * 为什么不自己拼路径 + `bindContractFolder`：绑定端点要求目标目录**已存在**
 * （`FolderBrowsePolicy.resolve_under_allowed_roots` 的 `isdir()` 校验），而前端没有任何
 * 「在任意绝对路径建目录」的端点（`folder-mkdir` 只能建在**已绑定目录**的 subpath 下）。
 * 先绑父目录再 mkdir 再改绑会留下一段「合同绑着整个根目录」的中间态，比不做更危险：
 * 那期间任何写卷宗的动作都会摊到根目录里。所以建目录 + 绑定的原子性交给服务端。
 *
 * `name` 省略 = 用合同名；服务端负责文件名规范化与去重。失败（400/403）带可读 message，
 * 由调用方 toast 后继续——建文件夹失败不该拦住律师进项目页。
 */
export async function ensureContractFolder(
  contractId: number,
  name?: string,
): Promise<EnsureContractFolderResult> {
  return contractsApi
    .post(String(contractId) + '/folder-binding/ensure', { json: name ? { name } : {} })
    .json<EnsureContractFolderResult>()
}

/**
 * 案件所属**合同**文件夹的路径（null = 合同没绑或案件没挂合同）。
 *
 * 用来把「绑定案件文件夹」的选择器**直接落在项目文件夹那一层**：律师的卷宗就在
 * 项目文件夹里，从 `~/Downloads` 一路钻下去纯属折腾。只读，登录即可。
 */
export async function getCaseContractFolderPath(caseId: number): Promise<{ folder_path: string | null }> {
  return casesApi
    .get(String(caseId) + '/contract-folder-path')
    .json<{ folder_path: string | null }>()
}

/**
 * 手工绑定**案件**文件夹（服务器上的绝对路径）。
 *
 * 案件（子项目 / 审级）的卷宗几乎总在**合同文件夹里某一层**（`2026.04.22-[民商事]…`）：
 * 后端发现路径落在合同文件夹内时会同时记下 `relative_path`，之后合同文件夹改绑，
 * 案件路径跟着走（`CaseFolderBinding.resolved_folder_path`），所以这里给绝对路径即可。
 *
 * 权限口径与合同侧不同：合同侧 POST 是管理员口径，案件侧只要**案件访问权**——
 * 案件卡上人人可点。
 */
export async function bindCaseFolder(
  caseId: number,
  folderPath: string,
  storageType = 'local',
): Promise<CaseFolderBindingInfo> {
  return casesApi
    .post(String(caseId) + '/folder-binding', {
      json: { folder_path: folderPath, storage_type: storageType },
    })
    .json<CaseFolderBindingInfo>()
}

/**
 * `POST /cases/{id}/generate-folder` 的 **JSON 分支**结果。
 *
 * 失败也是 200 + `success: false`（无匹配的文件夹模板 / 合同绑定文件夹不存在 /
 * ZIP 解压失败），所以调用方**必须看 `success`**，不能只认 HTTP 状态码。
 */
export type CaseFolderGenerationResult =
  | { success: true; message: string; folder_path: string }
  | { success: false; message: string }

/**
 * 生成案件文件夹（模板文书按卷宗结构落盘到**合同**绑定的文件夹里）。
 *
 * 后端有两条形态完全不同的响应（`backend/apps/cases/api/folder_generation_api.py` 末尾）：
 * - 合同已绑定文件夹 → JSON（见 `CaseFolderGenerationResult`）
 * - 合同没绑文件夹 → **直接回 ZIP 二进制**（`build_download_response`）
 *
 * 所以必须先看 `Content-Type` 再决定怎么读：直接 `.json()` 会把 ZIP 字节喂给
 * JSON.parse，界面上变成「Unexpected token 'P' in JSON at position 0」——律师读不懂，
 * 也不知道下一步该做什么。ZIP 分支一律按「还没绑定文件夹」报错，因为那正是后端走
 * 这条分支的唯一原因；这里**不下载那个 ZIP**：卷宗要落到绑定目录里，落进浏览器
 * 下载夹的副本下次就找不到了。
 */
export async function generateCaseFolder(caseId: number): Promise<CaseFolderGenerationResult> {
  const res = await casesApi.post(String(caseId) + '/generate-folder', {
    // ky 默认 10s：后端要逐份生成模板文书、打包 ZIP 再解压到绑定目录，按默认值必被误杀
    timeout: 120_000,
  })
  const contentType = res.headers.get('content-type') ?? ''
  if (!contentType.includes('json')) {
    throw new Error('请先绑定文件夹（未绑定时后端只返回 ZIP 下载）')
  }
  return res.json<CaseFolderGenerationResult>()
}

/**
 * 浏览服务器上的目录（「改绑合同文件夹」的 Finder 式选择器用）。
 *
 * 与 `listFolderEntries` 的区别：那个列**已绑定项目**的树（subpath 相对绑定根），
 * 这个列**任意一层绝对路径**——绑定还没建立、或已经绑到一个错目录时，只有它能
 * 找到正确的那一个。`path` 省略 = 后端默认起点（macOS 为 `~/Downloads`）。
 * 只返回子目录：绑定对象是文件夹，列文件只会让选择器更长。
 */
export async function browseContractFolders(path?: string | null): Promise<FolderBrowseLevel> {
  return contractFolderApi
    .get('folder-browse', { searchParams: path ? { path } : {} })
    .json<FolderBrowseLevel>()
}

/**
 * 同上的**案件口径**版本（`/cases/folder-browse`）。
 *
 * 两个端点返回同形，但权限门不同：合同侧是管理员口径，案件侧登录即可。
 * 绑案件文件夹必须走这个，否则非管理员的律师打不开选择器（403）。
 */
export async function browseCaseFolders(path?: string | null): Promise<FolderBrowseLevel> {
  return casesApi.get('folder-browse', { searchParams: path ? { path } : {} }).json<FolderBrowseLevel>()
}

/** 绑定文件夹某一层子项（subpath 为空 = 根；非递归、不含隐藏项） */
export async function listFolderEntries(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
): Promise<FolderEntries> {
  return folderApi(kind)
    .get(String(ownerId) + '/folder-entries', { searchParams: subpath ? { subpath } : {} })
    .json<FolderEntries>()
}

/** 在 subpath（空 = 绑定根）下新建子文件夹；重名/非法名由后端 400 拒 */
export async function createFolderEntry(kind: FolderOwnerKind, ownerId: number, subpath: string, name: string) {
  return folderApi(kind)
    .post(String(ownerId) + '/folder-mkdir', { json: { subpath, name } })
    .json<{ subpath: string; name: string }>()
}

/** 重命名 subpath 指向的文件/文件夹（name 为新名字） */
export async function renameFolderEntry(kind: FolderOwnerKind, ownerId: number, subpath: string, name: string) {
  return folderApi(kind)
    .post(String(ownerId) + '/folder-rename', { json: { subpath, name } })
    .json<{ subpath: string; name: string }>()
}

/** 拖拽 / 多文件上传到 subpath 目录（后端同名自动加序号，不覆盖既有文件） */
export async function uploadFolderFiles(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
  files: File[],
) {
  const form = new FormData()
  for (const f of files) form.append('files', f, f.name)
  return folderApi(kind)
    .post(String(ownerId) + '/folder-upload', {
      searchParams: subpath ? { subpath } : {},
      body: form,
      // 与其它模块上传端点同口径：ky 默认 10s，多文件扫描包必被误杀
      timeout: UPLOAD_TIMEOUT_MS,
    })
    .json<{ saved: Array<{ name: string; subpath: string }> }>()
}

/**
 * 原地保存（覆盖写）。
 *
 * 与 `uploadFolderFiles` 语义**相反**：上传是「不覆盖、同名加序号」，
 * 这里是明确的「覆盖这一份」。加序号就变成另存为，律师看到的还是旧内容。
 *
 * `expectMtime` 做乐观锁：两人同开时后保存的一方会拿到 409，前端提示
 * 「文件已被他人修改」，不静默丢掉前一个人的修改。
 */
export async function saveFolderFile(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
  data: Blob,
  expectMtime?: number,
): Promise<{ subpath: string; name: string; size: number; modified_at?: string }> {
  const form = new FormData()
  form.append('file', data, fileNameOf(subpath))
  return folderApi(kind)
    .post(String(ownerId) + '/folder-save', {
      searchParams: {
        subpath,
        ...(expectMtime !== undefined ? { expect_mtime: String(expectMtime) } : {}),
      },
      body: form,
      timeout: UPLOAD_TIMEOUT_MS,
    })
    .json()
}

/** 另存为新文件（同目录、同名自动加序号、不动原文件） */
export async function saveFolderFileAs(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
  name: string,
  data: Blob,
): Promise<{ subpath: string; name: string; size: number }> {
  const form = new FormData()
  form.append('file', data, name)
  return folderApi(kind)
    .post(String(ownerId) + '/folder-save-as', {
      searchParams: { subpath, name },
      body: form,
      timeout: UPLOAD_TIMEOUT_MS,
    })
    .json()
}

function fileNameOf(subpath: string): string {
  return subpath.split('/').pop() || 'document.docx'
}

/** 单文件预览直链（预览前经 withDownloadTicket 换一次性票据再 window.open） */
export function folderFileUrl(kind: FolderOwnerKind, ownerId: number, subpath: string): string {
  // 合同文件夹预览与 folder-entries 同一前缀（`/contracts/{id}/…`，没有第二个 contracts 段）
  const base = kind === 'case' ? '/api/v1/cases' : '/api/v1/contracts'
  return base + '/' + ownerId + '/folder-file?subpath=' + encodeURIComponent(subpath)
}

/**
 * 登记「下一次保存另存为 name」的一次性意图（**不发文件字节**）。
 *
 * 为什么不是「取字节上传」：社区版 OnlyOffice 不暴露 `downloadAs`，编辑后的
 * 字节只存在于 DS 那边，浏览器拿不到。所以前端只能先把「另存为这个名字」的
 * 决定登记到编辑器会话上，再由 `requestSave()` 触发 DS forcesave，后端回调
 * 落盘时按意图写新文件、原文件不动。
 *
 * **只有合同文件夹有该端点**（cases 侧没有 folder-save-as-intent），调用方
 * 必须先按 `kind === 'contract'` 把关——这里不兜底成 no-op，否则「按钮点了没
 * 反应」这种假成功比 404 更难排查。
 *
 * `subpath` 传**已解码一次**的原文（与 `folderFileUrl` 同一口径）：后端回拼
 * source_path 时要按这个口径重新 quote，用来匹配两条编辑器会话。前端若多
 * encode 一次，后端就查不到会话，表现为「明明开着却报未打开」。
 *
 * 返回的 `name` 是后端清洗后的**实际**文件名（可能与入参不同），提示语用它。
 */
export async function registerFolderSaveAsIntent(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
  name: string,
): Promise<{ registered: boolean; name: string; subpath: string }> {
  return folderApi(kind)
    .post(String(ownerId) + '/folder-save-as-intent', { json: { subpath, name } })
    .json()
}

/** 复制文件/文件夹到目标目录（同名自动加序号，不覆盖） */
export async function copyFolderEntry(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
  destSubpath: string,
) {
  return folderApi(kind)
    .post(String(ownerId) + '/folder-copy', { json: { subpath, dest_subpath: destSubpath } })
    .json<{ subpath: string; name: string }>()
}

/** 移动文件/文件夹到另一个目录（保留原名，同名自动加序号）——与复制不同，源会消失 */
export async function moveFolderEntry(
  kind: FolderOwnerKind,
  ownerId: number,
  subpath: string,
  destSubpath: string,
) {
  return folderApi(kind)
    .post(String(ownerId) + '/folder-move', { json: { subpath, dest_subpath: destSubpath } })
    .json<{ subpath: string; name: string }>()
}

/** 删除 = 移入绑定根下 _已删除/（带时间戳可恢复，非物理删除） */
export async function deleteFolderEntry(kind: FolderOwnerKind, ownerId: number, subpath: string) {
  return folderApi(kind)
    .post(String(ownerId) + '/folder-delete', { json: { subpath } })
    .json<{ subpath: string; name: string }>()
}
