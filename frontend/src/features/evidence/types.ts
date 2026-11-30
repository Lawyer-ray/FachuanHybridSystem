/**
 * 证据域的数据形状。
 *
 * 与 backend/apps/evidence/schemas.py 一一对应（形状手抄）。生成物
 * `src/types/api-schema.d.ts` 里已有 `EvidenceItemOut` / `EvidenceItemPatchIn`，
 * 下次实质改动直接切 `components['schemas'][...]`（重生成流程见 `src/types/README.md`）：
 * 手抄的形状与后端漂移时编译期发现不了，只有线上 500 能发现。
 */

// ───────────────────────── 枚举 ─────────────────────────
/* 三个可为空的枚举字段在明细上是 '' 而不是 null：后端是 CharField(blank=True)，
   未设置落库就是空串。前端照抄一种表示，别在「未设置」上分出 '' 和 null 两种写法。 */

/** 证据方向（后端 EvidenceDirection） */
export type EvidenceDirection = 'our' | 'opponent' | 'court'

/** 证据种类：民事诉讼法第六十六条的八类（后端 EvidenceType） */
export type EvidenceType =
  | 'documentary'
  | 'physical'
  | 'audiovisual'
  | 'electronic'
  | 'witness'
  | 'appraisal'
  | 'inspection'
  | 'statement'

/** 原件状态（后端 OriginalStatus） */
export type OriginalStatus = 'has_original' | 'copy_only' | 'electronic'

/** 审计等级：red = 必须处理，yellow = 需要人确认一遍 */
export type AuditSeverity = 'red' | 'yellow'

// ───────────────────────── 三性 / 质证 ─────────────────────────

/** 一条意见：结论 + 理由（两段都可能为空串 = 没写） */
export interface Opinion {
  opinion: string
  reason: string
}

/** 三性说明：真实性 / 合法性 / 关联性，子项缺省 = 该项还没写 */
export interface ThreeProperties {
  authenticity?: Opinion
  legality?: Opinion
  relevance?: Opinion
}

/**
 * 质证意见：与三性同形（后端两个 JSONField 结构一致，语义不同——质证是对**对方**
 * 证据的意见）。
 */
export type CrossExamination = ThreeProperties

// ───────────────────────── 明细 ─────────────────────────

/** 证据明细（后端 EvidenceItemOut） */
export interface EvidenceItem {
  id: number
  /** 清单内序号，跨清单连续（后端按清单链的 start_order 起算） */
  order: number
  name: string
  /** 证明内容 / 证明目的 */
  purpose: string
  file_name: string
  /** 字节数（展示走 domain.formatFileSize，不要自己除 1024） */
  file_size: number
  page_count: number
  /** 页码由后端沿清单链连续分配；没有文件或页数未知时为 null */
  page_start: number | null
  page_end: number | null
  /** 后端已拼好的显示串（明细取不到页码时是 '-'；清单行才是 total_pages==0 时回空串）。别用 pageRangeText 重算覆盖它 */
  page_range_display: string
  direction: EvidenceDirection | ''
  evidence_type: EvidenceType | ''
  original_status: OriginalStatus | ''
  original_location: string
  source_channel: string
  three_properties: ThreeProperties
  /** 质证意见（后端每次明细都回传；空对象 = 还没写） */
  cross_examination: CrossExamination
  /** SHA-256（后端去重依据；空串 = 还没算） */
  file_hash: string
  /** OCR 全文的字符数（0 = 还没跑 OCR 或没有文本；全文不再回传） */
  ocr_chars: number
  has_file: boolean
  created_at: string
  updated_at: string
}

// ───────────────────────── 清单 ─────────────────────────

/**
 * 清单列表里的一行（后端 EvidenceListOut）。
 *
 * start_page / start_order / 两个 *_display 都是后端算好的派生值（跨清单连续），
 * 前端只显示不重算。
 */
export interface EvidenceListSummary {
  id: number
  /** 后端 ListType：list_1 … list_6（中文名走 LIST_TYPE_LABEL） */
  list_type: string
  title: string
  order: number
  total_pages: number
  start_page: number
  end_page: number
  start_order: number
  item_count: number
  /** 合并 PDF 是否已生成（有才给「下载合并件」入口） */
  has_merged_pdf: boolean
  /** 页码区间「3-15」；total_pages 为 0 时是空串 */
  page_range_display: string
  /** 序号区间「1-5」；没有明细时是 '-' */
  order_range_display: string
  audit_red: number
  audit_yellow: number
}

/** GET /evidence/cases/{case_id}/lists：某案件的全部清单 */
export interface EvidenceCaseLists {
  case_id: number
  case_name: string
  lists: EvidenceListSummary[]
}

/** GET /evidence/lists/{list_id}：单张清单 + 它的明细（按 order 升序） */
export interface EvidenceListDetail {
  case_id: number
  case_name: string
  list: EvidenceListSummary
  items: EvidenceItem[]
}

// ───────────────────────── 审计 ─────────────────────────

/** 一条审计发现。item_id 为 null = 清单级问题（不指向某条明细） */
export interface AuditFinding {
  /** 机器可读的问题码（取值由后端 audit 定义），前端按它决定图标/跳转 */
  code: string
  severity: AuditSeverity
  item_id: number | null
  title: string
  detail: string
}

/** GET /evidence/lists/{list_id}/audit：审计结果（每次现算，红黄各自计数） */
export interface EvidenceAudit {
  list_id: number
  red: number
  yellow: number
  findings: AuditFinding[]
}

// ───────────────────────── 写入 ─────────────────────────

/** 新建明细的请求体（后端 EvidenceItemIn）：只有名称与证明内容必填 */
export interface EvidenceItemDraft {
  name: string
  purpose: string
  evidence_type?: EvidenceType
  direction?: EvidenceDirection
  original_status?: OriginalStatus
  original_location?: string
  source_channel?: string
}

/**
 * 局部更新明细的请求体（后端 EvidenceItemPatchIn）：只收可写字段的白名单。
 * order 由后端排序接口维护，文件名/页数/页码/哈希/has_file 由上传链路回写，
 * 时间戳不接受客户端写入——这些都不在补丁里。
 *
 * 用白名单 Pick 而不是 Omit<EvidenceItem, ...>：明细新增派生字段时不会自动漏进请求体。
 */
export type EvidenceItemPatch = Partial<
  Pick<
    EvidenceItem,
    | 'name'
    | 'purpose'
    | 'direction'
    | 'evidence_type'
    | 'original_status'
    | 'original_location'
    | 'source_channel'
    | 'three_properties'
  >
> & { cross_examination?: CrossExamination }
