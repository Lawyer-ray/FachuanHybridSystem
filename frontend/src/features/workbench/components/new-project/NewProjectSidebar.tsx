import { OaLoginPanel } from '@/components/shared/OaLoginPanel'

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
  onDismissLogin,
}: {
  /** 详情正看着谁；null = 不收利冲详情 */
  conflictName: string | null
  conflictLookup: ConflictLookup | undefined
  parties: readonly { name: string; role: PartyRole }[]
  onCloseConflict: () => void
  onRetryConflict: (name: string, role: PartyRole) => void
  loginOpen: boolean
  onLoginSuccess: () => void
  onDismissLogin: () => void
}) {
  const conflictParty = parties.find((party) => party.name === conflictName)

  return (
    // 上限只给到左列表单的自然高度（约 30rem）：命中多时由详情栏内部滚动，
    // 不把整张弹窗撑高、让左边表单下面空一大片
    <aside className="flex min-w-0 flex-col gap-3 sm:sticky sm:top-0 sm:max-h-[min(30rem,calc(100dvh-10rem))]">
      {conflictName != null && conflictLookup != null && (
        <ConflictSidePanel
          name={conflictName}
          lookup={conflictLookup}
          onClose={onCloseConflict}
          // 重查要带上这个当事人在**当前**的身份：换了身份就是另一个立场的问题
          onRetry={conflictParty ? () => onRetryConflict(conflictParty.name, conflictParty.role) : undefined}
          className="min-h-0"
        />
      )}
      {loginOpen && (
        <OaLoginPanel
          open={loginOpen}
          onSuccess={onLoginSuccess}
          onDismiss={onDismissLogin}
          className="min-h-0 overflow-y-auto"
        />
      )}
    </aside>
  )
}
