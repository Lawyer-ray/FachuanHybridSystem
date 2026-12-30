/**
 * 小工具域（features/tools）的后端对接出口。
 *
 * 法院短信 / 要素式转换 / DOC→DOCX / 文档解析四个工具卡的端点都在本目录
 * （tools / court-sms / document-parsing / download）。工具卡的 hook 与 util 只认
 * 这一份桶出口，跨文件引用不再依赖目录层级。
 *
 * 两个共享 key（`calendarKeys` / `HOME_INBOX_KEY`）仍归 home 域所有：法院短信处理完
 * 之后要按前缀失效首页的日历与收件箱查询，因此通过 `@/features/home`
 * 的轻出口取，不在本域另定义一份。
 */

export { calendarKeys, HOME_INBOX_KEY } from '@/features/home'

export {
  automationApi,
  docConvertApi,
  docConverterApi,
  submitCourtSms,
  listConvertTemplates,
  convertDocument,
  createConverterJob,
  getConverterJob,
  converterDownloadUrl,
  converterItemDownloadUrl,
  copyConverterItemsToClipboard,
  listConverterJobs,
  listConvertRecords,
  convertRecordDownloadUrl,
  deleteConvertRecord,
  DOC_CONVERT_TIMEOUT_MS,
  CONVERT_TEMPLATES_KEY,
  converterHistoryKeys,
  convertHistoryKeys,
  parseHistoryKeys,
  courtSmsHistoryKeys,
} from './tools'
export type {
  ConvertTemplateGroup,
  ConvertResult,
  ConverterJob,
  ConverterItem,
  ConverterJobItem,
  ConvertRecordItem,
} from './tools'
export type { ConvertTemplate } from '../types'

export {
  getCourtSmsDetail,
  listCourtSms,
  assignCourtSmsCase,
  retryCourtSms,
  deleteCourtSms,
  abortCourtSmsTask,
  courtSmsDocDownloadUrl,
  fetchCourtSmsDocBlob,
  courtSmsDownloadAllUrl,
  copyCourtSmsDocsToClipboard,
  uploadCourtSmsMaterials,
  getCourtSmsCollectCapability,
  startCourtSmsCollect,
  getCourtSmsCollectStatus,
} from './court-sms'
export type {
  CourtSmsDetail,
  CourtSmsListItem,
  CourtSmsGroup,
  CourtSmsMaterialIntake,
  CourtSmsCollectCapability,
  CourtSmsCollectImported,
  CourtSmsCollectStatus,
} from './court-sms'

export { withAuthToken, triggerDownload, API_BASE_URL } from './download'

export {
  clientGsxtApi,
  submitGsxtReport,
  startGsxtTakeover,
  listGsxtReports,
  getGsxtReport,
} from './gsxt'
export type { GsxtReportSubmit, GsxtReportTask, GsxtTakeoverSubmit } from './gsxt'

export {
  expressQueryApi,
  listExpressTasks,
  listExpressSessions,
  startExpressLoginTakeover,
  createExpressTask,
} from './express'
export type {
  ExpressCarrier,
  ExpressTask,
  ExpressSessionStatus,
  ExpressLoginTakeover,
} from './express'

export { lprApi, getLatestLprRate, calculateInterest } from './lpr'
export type {
  LprRate,
  InterestCalculateRequest,
  InterestCalculateResponse,
  CalculationPeriod,
} from './lpr'

export {
  documentParsingApi,
  parseDocument,
  getParseTaskTask,
  listParseRecords,
  getParseRecord,
  PARSE_BACKENDS,
  failedOutcome,
  DOC_PARSE_TIMEOUT_MS,
  DOC_PARSE_POLL_MS,
  DOC_PARSE_MAX_POLLS,
} from './document-parsing'
export type {
  ParseBackend,
  ParseDocumentIn,
  ParseSubmit,
  ParseTaskStatus,
  ParseOutcome,
  ParseBlock,
  ParseCoverage,
  ParseRecordItem,
  ParseRecordDetail,
} from './document-parsing'
