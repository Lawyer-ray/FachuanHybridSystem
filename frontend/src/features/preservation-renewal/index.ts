/** 续封申请书：上传法院文书 → 识别要素 → 生成 docx。
 *
 * 对外暴露预览弹窗、关联案件选择器与契约类型。`domain.ts` 的纯函数也导出——两个以上
 * 消费方要用同一份期限/岗位名口径时（本事域的卡片、以后的台账页），从这里取，别再各写一份。
 */

export { RenewalCasePicker } from './components/RenewalCasePicker'
export type { LinkedCase } from './components/RenewalCasePicker'
export { RenewalPreviewDialog } from './components/RenewalPreviewDialog'
export { useRenewalDraft } from './hooks/use-renewal-draft'
export {
  ASSET_TYPE_LABEL,
  ASSET_TYPES,
  COURT_CONTACT_ROLE_LABEL,
  TERM_MONTHS_BY_ASSET,
  addMonths,
  canSubmit,
  courtContactRoleLabel,
  dueHint,
  isMissing,
  missingCount,
  missingLabel,
  resolveEndDate,
} from './domain'
export type { DueHint, DueTone } from './domain'
export type {
  AssetType,
  CourtContact,
  Measure,
  PartyDiff,
  PartySyncItem,
  Person,
  RenewalDraft,
  RenewalRecord,
} from './types'
export {
  deleteRecord,
  fetchPartyDiff,
  listRecords,
  loadRecordDraft,
  recordDownloadUrl,
  sendRenewalToWechat,
  syncParties,
} from './api'
export type { SendRenewalWechatResult } from './api'
export { emptyMeasure, emptyPerson } from './types'
