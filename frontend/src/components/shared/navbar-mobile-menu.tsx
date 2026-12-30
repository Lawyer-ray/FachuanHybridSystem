import { LogOut, MoreHorizontal, Plus, Search, Settings, UserPlus, Wrench } from 'lucide-react'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

/**
 * 手机端「…」溢出菜单（AppNavbar 专用）。
 *
 * 导航入口（「预处理」「项目」；点 Logo 回首页）在手机端已直接平铺在顶栏，
 * 本浮层只收纳右侧动作与账户两类次要操作（动作 / 账户分组），避免重复与冗余折叠。
 *
 * ⚠️ 所有条目的可访问名都带「（菜单）」后缀：桌面入口在 DOM 里仅被媒体查询隐藏，
 * jsdom 不跑媒体查询，同名会让 `getByRole` 一次命中两个。
 */

export interface NavbarMobileMenuProps {
  onOpenSearch: () => void
  /** 打开小工具页 /tools */
  onOpenTools: () => void
  onOpenNewProject: () => void
  /** 新建当事人：与「新建项目」一起挪进「＋ 新建」菜单后，手机上仍保留独立入口 */
  onOpenNewParty: () => void
  onOpenSettings: () => void
  /** 打开现有的退出确认弹窗（不能点一下直接登出） */
  onOpenLogout: () => void
}

/** 分组小标题：比菜单项低一档的字号 + 弱化色 */
const GROUP_LABEL = 'px-3 pt-2 pb-1 text-meta text-muted-foreground'
/** 触控目标 ≥44px（min-h-11）：手机上没有 hover，条目太窄会连点错 */
const MENU_ITEM = 'min-h-11 gap-2.5 px-3 text-body'
/** 组间分隔：一条 border-t 细线 */
const GROUP_DIVIDER = 'my-1 h-0 border-t border-border bg-transparent'

export function NavbarMobileMenu({
  onOpenSearch,
  onOpenTools,
  onOpenNewProject,
  onOpenNewParty,
  onOpenSettings,
  onOpenLogout,
}: NavbarMobileMenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label="更多操作"
          title="更多"
          className="hidden h-8 w-8 flex-none items-center justify-center rounded-card text-foreground pointer-coarse:h-11 pointer-coarse:w-11 max-[760px]:flex"
        >
          <MoreHorizontal className="h-[18px] w-[18px]" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" sideOffset={6} className="w-60 rounded-panel p-1.5">
        <DropdownMenuLabel className={GROUP_LABEL}>动作</DropdownMenuLabel>
        <DropdownMenuItem
          aria-label="新建项目（菜单）"
          className={MENU_ITEM}
          onSelect={onOpenNewProject}
        >
          <Plus className="size-4" />
          新建项目
        </DropdownMenuItem>
        <DropdownMenuItem
          aria-label="新建当事人（菜单）"
          className={MENU_ITEM}
          onSelect={onOpenNewParty}
        >
          <UserPlus className="size-4" />
          新建当事人
        </DropdownMenuItem>
        <DropdownMenuItem
          aria-label="小工具（菜单）"
          className={MENU_ITEM}
          onSelect={onOpenTools}
        >
          <Wrench className="size-4" />
          小工具
        </DropdownMenuItem>
        {/* ⌘K 在触屏上不存在：这里是手机打开全局检索的唯一入口，别删 */}
        <DropdownMenuItem
          aria-label="全局检索（菜单）"
          className={MENU_ITEM}
          onSelect={onOpenSearch}
        >
          <Search className="size-4" />
          全局检索
        </DropdownMenuItem>

        <DropdownMenuSeparator className={GROUP_DIVIDER} />
        <DropdownMenuLabel className={GROUP_LABEL}>账户</DropdownMenuLabel>
        <DropdownMenuItem aria-label="设置（菜单）" className={MENU_ITEM} onSelect={onOpenSettings}>
          <Settings className="size-4" />
          设置
        </DropdownMenuItem>
        <DropdownMenuItem
          aria-label="退出登录（菜单）"
          variant="destructive"
          className={MENU_ITEM}
          onSelect={onOpenLogout}
        >
          <LogOut className="size-4" />
          退出登录
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
