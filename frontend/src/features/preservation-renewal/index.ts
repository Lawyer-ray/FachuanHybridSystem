/** 续封申请书：上传法院文书 → 识别要素 → 生成 docx。
 *
 * 对外只暴露卡片与契约类型。`domain.ts` 的纯函数也导出——两个以上消费方要用同一份
 * 期限口径时（比如以后的台账页），从这里取，别再各写一份。
 */

export { RenewalPreviewDialog } from './components/RenewalPreviewDialog'
export { useRenewalDraft } from './hooks/use-renewal-draft'
export {
  ASSET_TYPE_LABEL,
  ASSET_TYPES,
  TERM_MONTHS_BY_ASSET,
  addMonths,
  canSubmit,
  isMissing,
  missingCount,
  missingLabel,
  resolveEndDate,
} from './domain'
export type { AssetType, Measure, PartyDiff, PartySyncItem, Person, RenewalDraft, RenewalRecord } from './types'
export { deleteRecord, fetchPartyDiff, listRecords, loadRecordDraft, recordDownloadUrl, syncParties } from './api'
export { emptyMeasure, emptyPerson } from './types'
