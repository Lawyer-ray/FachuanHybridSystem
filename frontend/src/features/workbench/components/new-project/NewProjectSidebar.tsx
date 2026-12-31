import { OaLoginPanel } from '@/components/shared/OaLoginPanel'
import { cn } from '@/lib/utils'

import { ConflictSidePanel, type ConflictLookup } from '../ConflictPanel'
import type { PartyRole } from './NewClientPanel'

/**
 * 新建项目对话框的右栏：**利冲详情与 OA 扫码登录共用这一列**，一件事说一件事，
 * 不叠第二层浮窗。
 *
 * - 点当事人徽标 → 这一列就地展开利冲详情（详情不再是 chip 上的浮窗：浮窗盖住的正是
 *   它旁边那张表单，而这里恰恰要「看结论的同时改当事人身份」）；
 * - 利冲没查成且原因是 OA 登录态失效 → 这一列铺二维码（见 `use-party-conflicts`）。
 *   「没查成」若没有下一步，律师只能跳过利冲去立项——那正是这套预查要防的事。
 *
 * 两件事同时发生就上下排（详情在上，扫码在下）：它们都得留在这张弹窗里，再弹一个窗会把
 * 已经填了一半的表单顶到后面去。
 *
 * 单独成文件的理由与「谁能开这一列」一并搬走：对话框本身只该负责编排表单，
 * 右栏长什么样、两件事如何共处，是右栏自己的事。
 */
export function NewProjectSidebar({
  conflictName,
  conflictLookup,
  parties,
  onCloseConflict,
  onRetryConflict,
  loginOpen,
  onLoginSuccess,
}: {
  /** 详情正看着谁；null = 不收利冲详情 */
  conflictName: string | null
  conflictLookup: ConflictLookup | undefined
  parties: readonly { name: string; role: PartyRole }[]
  onCloseConflict: () => void
  onRetryConflict: (name: string, role: PartyRole) => void
  loginOpen: boolean
  onLoginSuccess: () => void
}) {
  const conflictParty = parties.find((party) => party.name === conflictName)
  const detail =
    conflictName != null && conflictLookup != null
      ? { name: conflictName, lookup: conflictLookup }
      : null
  const hasHits = (detail?.lookup.result?.hits.length ?? 0) > 0
  // 没有当事人可查、也没有扫码登录要展示：整列不渲染（不留空占位）
  if (detail == null && !loginOpen) return null

  return (
    // 有命中时右列随左侧表单拉伸（grid items-stretch），内层 absolute inset-0 填满这一列：
    // 面板高度 = 左侧表单列高度（顶部到按钮栏上方），卡片列表自己滚，右列不再设 max-h 上限。
    // 空态 / 仅扫码时 self-start，保持紧凑，不拉长成大片空白。
    <aside
      className={cn(
        'flex min-w-0 flex-col gap-3',
        hasHits ? 'sm:relative sm:min-h-0' : 'sm:self-start',
      )}
    >
      <div
        className={cn(
          'flex min-w-0 flex-col gap-3',
          hasHits && 'sm:absolute sm:inset-0 sm:min-h-0',
        )}
      >
        {detail && (
          <ConflictSidePanel
            name={detail.name}
            lookup={detail.lookup}
            onClose={onCloseConflict}
            // 重查要带上这个当事人在**当前**的身份：换了身份就是另一个立场的问题
            onRetry={conflictParty ? () => onRetryConflict(conflictParty.name, conflictParty.role) : undefined}
            className={cn('min-h-0', hasHits && 'flex-1')}
          />
        )}
        {loginOpen && (
          <OaLoginPanel
            open={loginOpen}
            onSuccess={onLoginSuccess}
            className="min-h-0 overflow-y-auto"
          />
        )}
      </div>
    </aside>
  )
}
