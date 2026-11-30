/**
 * 机器人汇报（Automation Report）的对外出口。
 *
 * 其它 feature / app 层**只从这里引**，不穿透内部目录（api.ts / components / …）。
 * 首页（features/home）单向引用本出口的 AutomationReportsCard；本 feature 不得
 * 反向 import features/home 的内部文件（feature 之间禁止互相 import，见
 * frontend/CLAUDE.md 的「归属与提权硬规则」）。
 */
export { AutomationReportsCard } from './components/AutomationReportsCard'
export { AUTOMATION_REPORTS_KEY, ackAllAutomationReports, ackAutomationReport, fetchAutomationReports } from './api'
export type {
  AutomationAckResult,
  AutomationReport,
  AutomationReportLevel,
  AutomationReportLink,
  AutomationReportList,
} from './api'
