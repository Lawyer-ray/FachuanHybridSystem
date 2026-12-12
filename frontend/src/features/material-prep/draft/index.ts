/**
 * 纯领域逻辑（不可变改 draft）的对外出口。
 * 按职责拆为 resolve / initial / labels / segments / selection / auto-split / info-fields /
 * state / quality / review / engine / md-suspects / detect-parties / party-lookup / coverage /
 * mid-page-cuts。
 * 消费方只从这里引（store.ts、components/reader/*），import 路径保持 `../draft` /
 * `../../draft` 不变。
 *
 * 唯一例外：api/inbox-packs.ts 引 ./draft/state 直连子模块——经 barrel 会因
 * resolve → ../api 的既有依赖形成 api ↔ draft 环（state 只依赖 types / seg-id /
 * initial，都不会反向拉进 api，直连无环）。
 *
 * 只 re-export 当前有外部消费方的符号——barrel 表达的是本域的对外契约，
 * 不是把内部实现摊开。子模块内仍可使用的私有函数不必出现在这里。
 * 唯一的本地包装是 `buildInitialDraft`：版本盖章必须在调用方唯一入口做，
 * 实现仍留在 resolve（理由见该函数注释）。
 */

import type { BundleMat, DraftState, InboxMessageDetail } from '../types'
import { withSchemaVersion } from './initial'
import { buildInitialDraft as buildInitialDraftBase } from './resolve'

export {
  pageRotKey,
  parsePageRotKey,
  normalizeDeg,
  getPageRot,
  rotatedSizeOf,
  rotateRefs,
  setRefsRotation,
  resetRefsRotation,
  countRotated,
  rotateNormRect,
  rotationsForRange,
  firstRotationOf,
  joinRotationEncodings,
  readRotationSuggestions,
  applySuggestedRotation,
} from './page-rotation'
export type { PageRefKey } from './page-rotation'
export { nextSegId, ensureSegIds } from './seg-id'
export {
  isEmptyDraft,
  withPageQuality,
  withEngineDisagreements,
  withJudgeState,
  withPageAnomaly,
  withMidPageCuts,
  setEngineChecked,
  migrateDraft,
} from './state'
export { readMidPageCuts, midPageCutsOf } from './mid-page-cuts'
export { adoptLegacyPageQuality } from './state'
export { withInjectionSignals } from './state'
export { DRAFT_SCHEMA_VERSION, withSchemaVersion } from './initial'
export { coverageOf } from './coverage'
export type { CoverageReport } from './coverage'
export { injectionNotice, readInjectionSignals } from './injection'
export {
  readJudgeState,
  mergeJudgeStates,
  judgeGateReasonText,
  judgeGateNotice,
  judgeOutcomeNote,
} from './judge-state'
export { resolveMats } from './resolve'

/**
 * 新建草稿：在 `resolve.buildInitialDraft` 的基础上盖上当前 schema 版本。
 *
 * 为什么包在出口而不是实现在 `resolve.ts` 里：那份实现要读附件字节算页数，是本域
 * 唯一含副作用的模块；而「草稿带版本」是持久化形状的契约，属于 barrel 这层。
 * 包在这里调用方零改动，也不会再有第二条新建草稿的路径忘了写 `schemaVersion`。
 */
export function buildInitialDraft(msg: InboxMessageDetail, mats: BundleMat[]): DraftState {
  return withSchemaVersion(buildInitialDraftBase(msg, mats))
}
export {
  matLabel,
  segMats,
  selKeyOf,
  countUnclassified,
  isWholeMat,
  isAutoSegName,
  segRangeText,
  withDefaultNames,
} from './labels'
export {
  splitSegment,
  mergeSegment,
  moveSegment,
  renameSegment,
  resetSegments,
  setPackStatus,
  setPackAssign,
  appendMatsToDraft,
  fillSegmentText,
  setSegmentMarkdown,
  setSegmentBlockText,
  removeSegmentBlock,
} from './segments'
export {
  applyAutoSplit,
  applyAutoSplitPreservingEdits,
  detectAutoSplitConflicts,
  canAutoSplitMat,
  renameMat,
} from './auto-split'
export type { AutoSplitConflict } from './auto-split'
export {
  addInfoField,
  removeInfoField,
  setInfoValue,
  setInfoSource,
} from './info-fields'
export {
  flatRefs,
  pageIndexOf,
  applyPageSelection,
  isSelectionContiguous,
  removePages,
  mergeSegsIntoOne,
} from './selection'
export { blockKeyOf, locateKeyOf } from './block-keys'
export {
  readPageQuality,
  qualityOf,
  readInconsistencies,
  inconsistencyKindOf,
  sortInconsistencies,
  graphicPagesOf,
  ocrFailedPagesOf,
  sparsePagesOf,
  docHintPagesOf,
  docTypeLabel,
  docTodosOf,
  qualityFlagLabel,
  pagesText,
  reviewHintOf,
  readPageAnomaly,
  degeneratePagesOf,
  columnAnomalyPagesOf,
  columnAnomaliesOf,
  columnAnomalyOf,
  riskPageKeysOf,
} from './quality'
export type { DocHintPage, DocTodo, SegmentReviewHint } from './quality'
export {
  readEngineDisagreements,
  readEngineBlocks,
  engineLabel,
  engineShortLabel,
  engineBlocksOfPage,
  disagreementKey,
  uniqueDisagreementKey,
  uniqueDisagreementKeys,
  disagreementKindLabel,
  groupBySeverity,
  sortDisagreements,
  variantTextOf,
  variantFullTextOf,
} from './engine'
export { reviewItemsOf, reviewItemId, sortReviewItems, groupByPage } from './review'
export { reviewKey, isReviewed, toggleReviewed } from './review-marks'
export type { ReviewItem, ReviewItemKind } from './review'
export { diffSegments } from './text-diff'
export { suggestionFor, suggestionsOf } from './engine-suggest'
export type { EngineSuggestion } from './engine-suggest'
export { findSuspects } from './md-suspects'
export type { MdSuspect } from './md-suspects'
export { applyDetectedParties } from './detect-parties'
export { resolveParties } from './party-lookup'
