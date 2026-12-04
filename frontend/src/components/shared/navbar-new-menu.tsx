import { ChevronDown, Plus, UserPlus } from 'lucide-react'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

/**
 * 导航栏主按钮「＋ 新建」：一个按钮、两种建档。
 *
 * 为什么合并：此前「新建项目」常驻在导航栏，而「新建当事人」只在当事人库页面里，
 * 于是同一个「建个东西」的动作被拆到两个地方——律师想加一个还没进库的对方当事人，
 * 得先去当事人库、建完再回项目里挑。合并成一个菜单后，两个动作都在点开菜单的一瞬间
 * 可达，且**都在原地弹窗**（不跳页、不带丢表单）。
 *
 * 为什么菜单项不导航到 `/clients`：跳页等于把「建档」变成「换个页面再建档」，
 * 用户点完还要再点一次；弹窗才是这个动作的终点（建完给 toast + 刷新当事人缓存）。
 *
 * ⚠️ 可访问名与手机端「…」菜单里的两位不重名：那边带「（菜单）」后缀（见
 * `navbar-mobile-menu.tsx` 的注释——jsdom 不跑媒体查询，桌面按钮在 DOM 里始终存在）。
 */
export function NavbarNewMenu({
  onNewProject,
  onNewParty,
  onPrefetchParty,
}: {
  onNewProject: () => void
  /** 打开当事人建档弹窗（按需加载当事人域的 chunk） */
  onNewParty: () => void
  /** 悬停 / 聚焦「新建当事人」时预取当事人域 chunk（意图到点击之间通常够拉完） */
  onPrefetchParty?: () => void
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label="新建"
          title="新建项目 / 新建当事人"
          className="hidden h-8 items-center gap-1.5 rounded-[8px] bg-foreground px-3 text-[12.5px] font-semibold whitespace-nowrap text-background transition-opacity hover:opacity-85 min-[760px]:flex"
        >
          <Plus className="h-3 w-3" strokeWidth={2.5} />
          <span>新建</span>
          <ChevronDown className="h-3 w-3 opacity-70" strokeWidth={2.5} aria-hidden />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" sideOffset={6} className="w-44">
        <DropdownMenuItem aria-label="新建项目" className="gap-2 text-[12.5px]" onSelect={onNewProject}>
          <Plus className="size-3.5" />
          新建项目
        </DropdownMenuItem>
        <DropdownMenuItem
          aria-label="新建当事人"
          className="gap-2 text-[12.5px]"
          onSelect={onNewParty}
          onPointerEnter={onPrefetchParty}
          onFocus={onPrefetchParty}
        >
          <UserPlus className="size-3.5" />
          新建当事人
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
