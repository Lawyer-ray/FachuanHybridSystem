/**
 * 案件独立页的页签常量与 URL 白名单（与组件文件分离，避免 react-refresh 规则冲突）。
 *
 * `?tab=` 只认这六个值；脏值回落概览。TABS 是唯一真源，组件与判据共用。
 */
export type CaseDetailTab = 'overview' | 'logs' | 'folder' | 'evidence' | 'verify' | 'templates'

export const CASE_DETAIL_TABS: ReadonlyArray<{ key: CaseDetailTab; label: string }> = [
  { key: 'overview', label: '概览' },
  { key: 'logs', label: '日志' },
  { key: 'folder', label: '卷宗' },
  { key: 'evidence', label: '证据' },
  { key: 'verify', label: '回传核对' },
  { key: 'templates', label: '文书模板' },
]

export function isCaseDetailTab(value: string | null | undefined): value is CaseDetailTab {
  return value != null && CASE_DETAIL_TABS.some((t) => t.key === value)
}
