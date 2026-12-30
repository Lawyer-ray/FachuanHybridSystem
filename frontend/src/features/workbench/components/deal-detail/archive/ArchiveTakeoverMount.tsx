import { BrowserTakeoverDialog } from '@/features/browser-takeover'

/**
 * 归档页接管弹窗挂载点（从 ArchiveChecklistPanel 抽出：面板已到 450 行 lint 红线）。
 *
 * 没有会话时渲染 null；有会话时挂 radix Dialog（后挂载 → portal 在 DOM 末尾，
 * 盖在归档工作台 Dialog 之上，Esc 先关这一层）。
 */
export function ArchiveTakeoverMount({
  takeover,
  onClose,
}: {
  takeover: { sessionId: string; url: string } | null
  onClose: () => void
}) {
  if (!takeover) return null
  return (
    <BrowserTakeoverDialog open url={takeover.url} sessionId={takeover.sessionId} onClose={onClose} />
  )
}
