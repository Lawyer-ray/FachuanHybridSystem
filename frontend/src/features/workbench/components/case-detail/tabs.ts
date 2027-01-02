/**
 * 案件独立页的页签常量与 URL 白名单（与组件文件分离，避免 react-refresh 规则冲突）。
 *
 * 「办案日志」与「卷宗文件夹（含绑定与 OnlyOffice 预览/编辑）」已直接并入「概览」工作台，
 * 避免宽屏下概览留白过多、也省去反复切页签；顶栏收紧为 4 个专注页签。
 * 旧书签 `?tab=logs` / `?tab=folder` 不在白名单内，自然回落到「概览」（两块都在首屏可见）。
 */
export type CaseDetailTab = 'overview' | 'evidence' | 'verify' | 'templates'

export const CASE_DETAIL_TABS: ReadonlyArray<{ key: CaseDetailTab; label: string }> = [
  { key: 'overview', label: '概览' },
  { key: 'evidence', label: '证据' },
  { key: 'verify', label: '回传核对' },
  { key: 'templates', label: '文书模板' },
]

export function isCaseDetailTab(value: string | null | undefined): value is CaseDetailTab {
  return value != null && CASE_DETAIL_TABS.some((t) => t.key === value)
}
