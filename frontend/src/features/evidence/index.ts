/**
 * 证据管理 feature 的对外出口。
 *
 * 其它 feature / app 层只从这里引，不穿透内部目录（eslint 的 no-restricted-imports
 * 会拦 `@/features/evidence/*`）。hooks / api 对外是为了让 workbench 侧的卡片能拿数据；
 * 组件出口只放页面级的 EvidenceCasePanel，卡片内的子组件留在目录内部。
 */

// ── 类型 ──
export type {
  AuditFinding,
  AuditSeverity,
  CrossExamination,
  EvidenceAudit,
  EvidenceCaseLists,
  EvidenceDirection,
  EvidenceItem,
  EvidenceItemDraft,
  EvidenceItemPatch,
  EvidenceListDetail,
  EvidenceListSummary,
  EvidenceType,
  Opinion,
  OriginalStatus,
  ThreeProperties,
} from './types'

// ── 标签表 ──
export {
  AUDIT_SEVERITY_LABEL,
  DIRECTION_LABEL,
  EVIDENCE_TYPE_LABEL,
  LIST_TYPE_LABEL,
  LIST_TYPE_ORDER,
  ORIGINAL_STATUS_LABEL,
} from './constants'

// ── 纯函数 ──
export {
  auditLabelOf,
  auditToneOf,
  draftFromItem,
  expectedPageRanges,
  formatFileSize,
  groupFindingsByItem,
  isDraftDirty,
  pageRangeText,
  sortItemsByOrder,
} from './domain'

// ── hooks ──
export { evidenceKeys } from './hooks/query-keys'
export { useEvidenceLists } from './hooks/use-evidence-lists'
export { useEvidenceList } from './hooks/use-evidence-list'
export { useEvidenceAudit } from './hooks/use-evidence-audit'
export { useEvidenceMutations } from './hooks/use-evidence-mutations'
export type { EvidenceMutationScope } from './hooks/use-evidence-mutations'

// ── 组件 ──
export { EvidenceCasePanel } from './components/EvidenceCasePanel'

// ── api ──
export {
  auditEvidenceList,
  createEvidenceItem,
  deleteEvidenceItem,
  getEvidenceList,
  listCaseEvidenceLists,
  updateEvidenceItem,
  uploadEvidenceItemFile,
} from './api'
