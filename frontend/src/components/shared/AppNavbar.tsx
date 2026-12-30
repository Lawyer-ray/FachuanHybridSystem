import { startTransition, Suspense, useEffect, useOptimistic, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, CalendarClock, ChevronDown, FileSearch, FileText, LogOut, MessageSquare, Search, Sparkles, User, Wrench } from 'lucide-react'

import {
  litigationProjectList,
  loginPath,
  materialPrep,
  nonLitigationProjectList,
  ROUTES,
  settings,
  tools,
} from '@/app/paths'
import { preloadPartyPages } from '@/app/preload'
import { useAuth, type User as AuthUser } from '@/features/auth'
import { api } from '@/lib/api'
import { resetAllClientState } from '@/lib/reset-client-state'
import { Button } from '@/components/ui/button'
import { BrandMark } from '@/components/shared/BrandMark'
import { NavbarMobileMenu } from '@/components/shared/navbar-mobile-menu'
import { NavbarNewMenu } from '@/components/shared/navbar-new-menu'
import { NewPartyDialogHost } from '@/components/shared/new-party-dialog-host'
import { NavbarToolsDialog, type NavbarToolKey } from '@/components/shared/navbar-tools-dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { GlobalSearch } from '@/features/search'
// 从 feature 的 `lazy` 出口取（不是桶出口）：新建项目对话框带一整套立项接口，
// 静态引会把它们钉进壳层（首屏）chunk。与新建当事人同理，收起时不挂载、不拉 chunk。
import { NewProjectDialogLazy } from '@/features/workbench/lazy'

/**
 * 全局顶层导航（全站唯一一套，由 App 的 AppShell 渲染一次、跨页面常驻）。
 *
 * 合并自原「首页 TopNav」与「材料预处理页内联 header」：此前两处各写一份，
 * 跨页面跳转时导航会变形（一边有 logo + 退出，一边没有）。按 frontend/CLAUDE.md
 * 的提权规则，navbar 被 ≥2 个 feature 使用，故收敛到 components/shared/。
 * 后来又从各页面内部提到壳层：页面各自渲染一份时，切换路由会把导航栏连同
 * 页面一起卸载重挂，未缓存的页面 chunk 加载期间导航栏直接消失（闪烁源头）。
 */
export interface AppNavbarProps {
  /** 未实现入口的回调（给 toast 提示） */
  onNotify?: (msg: string) => void
  /** 退出登录后跳转；不传则默认回 /login */
  onLogout?: () => void
  /** 导航入口悬停 / 聚焦时预取该路由的页面 chunk（AppShell 注入；须幂等） */
  onPrefetch?: (to: string) => void
  /** 切换右侧 Bot 面板（AppShell 注入，展开状态由壳层持久化） */
  onToggleCopilot?: () => void
  /** 全局检索面板开关（AppShell 注入：⌘K 快捷键与 Bot 面板的互斥联动都在壳层） */
  searchOpen: boolean
  onSearchOpenChange: (v: boolean) => void
}

/** 补拉当前用户信息的 query key（本组件独用，就地定义） */
const ORG_ME_KEY = ['organization-me'] as const

/** 演示步进 `?demoAction=new-project` 专用预填常量（引用稳定，避免重渲染覆写输入） */
const DEMO_NEW_PROJECT_PREFILL = {
  name: '广州恒晟五金制品有限公司诉佛山市顺德区雅居家具制造有限公司买卖合同纠纷', // privacy-allow
  feeMode: 'SEMI_RISK' as const,
  fixedAmount: '18000',
  riskRate: '10',
}

/** 与 react-router Link 相同的判定：只有不带修饰键的左键点击才会站内导航 */
function isPlainLeftClick(e: React.MouseEvent): boolean {
  return e.button === 0 && !e.metaKey && !e.altKey && !e.ctrlKey && !e.shiftKey
}

export function AppNavbar({
  onNotify,
  onLogout,
  onPrefetch,
  onToggleCopilot,
  searchOpen,
  onSearchOpenChange,
}: AppNavbarProps) {
  const [logoutOpen, setLogoutOpen] = useState(false)
  // 新建项目对话框：走真实建项目流程（含「从示例开始」模板），
  // 不再只是一句 toast 占位
  const [newProjectOpen, setNewProjectOpen] = useState(false)
  // 新建当事人：与「新建项目」同在一个「＋ 新建」菜单里（见 navbar-new-menu.tsx）
  const [newPartyOpen, setNewPartyOpen] = useState(false)
  // 「工具」下拉菜单当前打开的快捷工具弹窗（courtSms / docTool / docParse / renewal）
  const [toolDialog, setToolDialog] = useState<NavbarToolKey | null>(null)
  const { pathname, search } = useLocation()
  const demoNewProject = new URLSearchParams(search).get('demoAction') === 'new-project'
  const demoPrefill = demoNewProject ? DEMO_NEW_PROJECT_PREFILL : null

  useEffect(() => {
    if (demoNewProject) setNewProjectOpen(true)
  }, [demoNewProject])
  // 点击导航后、目标页面 chunk 到达前，react-router 的导航 transition 尚未提交，
  // pathname 还停在旧值（React 保住旧页面不退回 fallback）。useOptimistic 让
  // 被点的标签在这段时间里先行高亮给即时反馈；transition 提交后自动回落到
  // 真实 pathname，此时二者相同，没有跳变。
  const [navPath, setNavPath] = useOptimistic(pathname)
  const user = useAuth((s) => s.user)
  const setUser = useAuth((s) => s.setUser)
  const logout = useAuth((s) => s.logout)
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  // auth store 在刷新页面（init 路径）时只放了 {id:0, username:''} 占位，
  // 拿不到真实用户名。navbar 又得显示用户名，所以这里补拉一次
  // /organization/me（登录时也拉过，属幂等只读）。走 react-query 带缓存，
  // 只在没有用户名时启用，避免每次挂载都请求。
  const meQuery = useQuery({
    queryKey: ORG_ME_KEY,
    // queryFn 只做纯取数（类型复用 auth 域的 User 投影），store 回写放到
    // 下面的 useEffect——queryFn 内写外部 store 会在 react-query 缓存重放 /
    // 严格模式双执行时产生隐藏副作用
    queryFn: () => api.get('organization/me').json<AuthUser>(),
    enabled: !user?.username,
    staleTime: 5 * 60_000,
    retry: false,
  })

  // 拉到用户名后回写一次 store：让用户菜单 / 依赖 useAuth 的其它组件同步显示。
  // 整个 me 透传（含 real_name/avatar_url，头像位消费）；enabled 仍由
  // user.username 翻转控制，回写后 query 转禁用、data 保留，effect 不再触发。
  useEffect(() => {
    const me = meQuery.data
    if (me?.username) setUser(me)
  }, [meQuery.data, setUser])

  const notify = (msg: string) => onNotify?.(msg)

  /** 导航入口站内跳转：乐观高亮 + 路由更新同一个 transition */
  const navigateTo = (to: string) => {
    startTransition(() => {
      setNavPath(to)
      // 同 Link：重复点当前页用 replace，不堆历史记录
      void navigate(to, { replace: to === pathname })
    })
  }

  /** 导航入口点击：自己接管站内导航，好把乐观高亮与路由更新放进同一个 transition */
  const selectNav = (to: string, e: React.MouseEvent<HTMLAnchorElement>) => {
    // 带修饰键 / 非左键：Link 本身也不会站内导航（交给浏览器开新标签等），不抢先高亮
    if (e.defaultPrevented || !isPlainLeftClick(e)) return
    e.preventDefault()
    navigateTo(to)
  }

  // 一级导航三项：「预处理」「诉讼」「非诉」（点品牌 Logo 回首页，不再单占一个「首页」按钮；
  // 三项在手机端也能直接平铺在顶栏，不再折叠进 ☰ 汉堡抽屉）。
  // 「收件箱」与「材料预处理」已合并为一个入口，active 同时覆盖 /inbox 旧前缀。
  // 「项目」拆为诉讼/非诉两个一级入口：/projects/litigation* → 诉讼高亮，/projects/nonlitigation* → 非诉高亮；
  // /projects 兼容页、/projects/:id 详情与 /cases/* 不猜归属，两个新入口都不高亮。
  const navItems = [
    {
      to: materialPrep(),
      label: '预处理',
      active: navPath.startsWith(ROUTES.materialPrep) || navPath.startsWith(ROUTES.inbox),
    },
    {
      to: litigationProjectList(),
      label: '诉讼',
      active: navPath === ROUTES.litigationProjects || navPath.startsWith(`${ROUTES.litigationProjects}/`),
    },
    {
      to: nonLitigationProjectList(),
      label: '非诉',
      active: navPath === ROUTES.nonLitigationProjects || navPath.startsWith(`${ROUTES.nonLitigationProjects}/`),
    },
  ]

  // 检索面板开关（⌘K）与 Bot 面板（⌘J）的互斥、快捷键监听都在 AppShell 壳层：
  // 两层浮层的状态必须同层协调，否则同屏叠加。这里只消费注入的开关。

  const handleLogout = () => {
    setLogoutOpen(false)
    // 清 auth store 的 user（resetAllClientState 只负责 token 与各 feature 状态）
    logout()
    // 与「会话过期被踢」共用同一条清理路径（resetAllClientState）：此前两条
    // 路径清理范围不一致，过期跳转只清 token，换人登录会读到上一账号的
    // 材料草稿等 localStorage 残留
    void resetAllClientState(() => queryClient.clear())
    // react-router 的 navigate 返回 void | Promise<void>，这里 fire-and-forget
    void navigate(loginPath(), { replace: true })
    onLogout?.()
  }

  return (
    <header className="fixed inset-x-0 top-0 z-50 flex h-(--app-navbar-h) items-center gap-2 border-b border-border bg-card/80 px-[22px] backdrop-blur-[14px] max-[760px]:px-3.5">
      {/* 品牌：产品名（点击回首页，替代独立「首页」导航按钮）。字标统一由 BrandMark 出 */}
      <Link
        to={ROUTES.home}
        aria-current={navPath === ROUTES.home ? 'page' : undefined}
        onClick={(e) => selectNav(ROUTES.home, e)}
        onMouseEnter={() => onPrefetch?.(ROUTES.home)}
        onFocus={() => onPrefetch?.(ROUTES.home)}
        onTouchStart={() => onPrefetch?.(ROUTES.home)}
        className="flex flex-none items-center pr-1.5 no-underline pointer-coarse:min-h-11 pointer-coarse:min-w-11"
      >
        <BrandMark pet subClassName="max-[420px]:hidden" />
      </Link>

      {/* 全宽 / 手机端均直接平铺展示「预处理」「项目」，不再收进 ☰ 菜单 */}
      <nav className="flex items-center gap-[2px]">
        {navItems.map((item) => (
          <NavLink key={item.to} {...item} onSelect={selectNav} onPrefetch={onPrefetch} />
        ))}
      </nav>

      {/* 右侧动作区：**整组一起右推**。
          以前 ml-auto 挂在「Bot」按钮上，而它在 <640px 是 hidden——手机上
          没有任何元素承担右推，于是「新建项目」紧跟品牌标、看着像没对齐。现在由
          这一层承担，与内部按钮显隐无关。
          窄屏（≤760px）：四个动作平铺在 360px 上排不下，整组让位给「…」溢出
          菜单（navbar-mobile-menu），见下方 NavbarMobileMenu。桌面端四项原样 */}
      <div className="ml-auto flex flex-none items-center gap-1.5 max-[760px]:gap-1">
        {/* 手机上的入口让位给底部的 composer pill（见 AppShell）：导航栏在长列表里
            早就滚出视线，而「问 AI」是随时会想按的动作。桌面端保持原位 */}
        {onToggleCopilot && (
          <button
            type="button"
            aria-label="Bot"
            data-fachuan-native-hide="copilot"
            title="Bot（⌘J）"
            className="hidden h-8 items-center gap-[7px] rounded-card border border-border bg-secondary px-2.5 text-small text-muted-foreground transition-colors hover:border-input hover:bg-card min-[760px]:flex"
            onClick={onToggleCopilot}
          >
            <Sparkles className="h-[13px] w-[13px]" />
            <span className="max-[760px]:hidden">Bot</span>
            <kbd className="rounded-tag border border-input bg-card px-[5px] py-[1px] text-micro text-muted-foreground max-[760px]:hidden">
              ⌘J
            </kbd>
          </button>
        )}

        {/* 工具：下拉菜单里直接放四个快捷工具（点一下即开各自弹窗，不再先跳 /tools 找），
            末尾保留 /tools 页入口。工具卡在 navbar-tools-dialog 里按需懒加载，不进首屏 chunk */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label="工具"
              title="小工具"
              className="hidden h-8 items-center gap-[7px] rounded-card border border-border bg-secondary px-2.5 text-small text-muted-foreground transition-colors hover:border-input hover:bg-card min-[760px]:flex"
            >
              <Wrench className="h-[13px] w-[13px]" />
              <span>工具</span>
              <ChevronDown className="h-3 w-3 opacity-70" strokeWidth={2.5} aria-hidden />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" sideOffset={6} className="w-52">
            <DropdownMenuLabel>快捷工具</DropdownMenuLabel>
            <DropdownMenuItem onSelect={() => setToolDialog('courtSms')}>
              <MessageSquare className="size-4" />
              收法院短信
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => setToolDialog('docTool')}>
              <FileText className="size-4" />
              文书转换
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => setToolDialog('docParse')}>
              <FileSearch className="size-4" />
              文档解析
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => setToolDialog('renewal')}>
              <CalendarClock className="size-4" />
              续封申请书
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => { void navigate(tools()) }}>
              <Wrench className="size-4" />
              全部工具
              <ArrowRight className="ml-auto size-4" aria-hidden />
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        {/* 全局检索：手机上同样要能开——入口在「…」菜单里（⌘K 在触屏上不存在） */}
        <button
          type="button"
          aria-label="全局检索"
          title="全局检索（⌘K）"
          className="hidden h-8 items-center gap-[7px] rounded-card border border-border bg-secondary px-2.5 text-small text-muted-foreground transition-colors hover:border-input hover:bg-card min-[760px]:flex"
          onClick={() => onSearchOpenChange(true)}
        >
          <Search className="h-[13px] w-[13px]" />
          <span>检索</span>
          <kbd className="rounded-tag border border-input bg-card px-[5px] py-[1px] text-micro text-muted-foreground">
            ⌘K
          </kbd>
        </button>

        {/* 「＋ 新建」：项目 / 当事人共用一个入口（此前当事人只在当事人库里建） */}
        <NavbarNewMenu
          onNewProject={() => setNewProjectOpen(true)}
          onNewParty={() => setNewPartyOpen(true)}
          onPrefetchParty={() => void preloadPartyPages()}
        />

        {/* 用户区：点头像开菜单；退出走确认弹窗——不能点一下就登出 */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="ml-0.5 hidden flex-none items-center gap-1.5 rounded-full py-[2px] pr-1 pl-[2px] transition-colors hover:bg-secondary min-[760px]:flex"
              aria-label="用户菜单"
            >
              <span className="flex h-7 w-7 items-center justify-center rounded-full bg-foreground text-background">
                <User className="h-3.5 w-3.5" />
              </span>
              {/* 用户名只在 ≥768 显示：手机上它会把右侧动作区撑到换行 */}
              <span className="hidden max-w-[88px] truncate text-small font-medium md:inline">
                {user?.username || '我的账号'}
              </span>
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-48">
            <DropdownMenuLabel className="truncate font-normal text-muted-foreground">
              {user?.username || '我的账号'}
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={() => { void navigate(settings()) }}>设置</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onSelect={() => setLogoutOpen(true)}>
              <LogOut className="h-3.5 w-3.5" />
              退出登录
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        {/* 手机端动作与账户溢出菜单（导航入口已直接平铺在顶栏，无需再塞进浮层） */}
        <NavbarMobileMenu
          onOpenSearch={() => onSearchOpenChange(true)}
          onOpenTools={() => { void navigate(tools()) }}
          onOpenNewProject={() => setNewProjectOpen(true)}
          onOpenNewParty={() => setNewPartyOpen(true)}
          onOpenSettings={() => { void navigate(settings()) }}
          onOpenLogout={() => setLogoutOpen(true)}
        />
      </div>

      {/* 全局检索（⌘K） */}
      <GlobalSearch
        open={searchOpen}
        onOpenChange={onSearchOpenChange}
        onPickUnavailable={(label) => notify(`${label}详情页正在开发中`)}
      />

      {/* 退出确认：破坏性操作，明确告知后果再执行 */}
      <Dialog open={logoutOpen} onOpenChange={setLogoutOpen}>
        <DialogContent className="sm:max-w-[360px]">
          <DialogHeader>
            <DialogTitle>确认退出登录？</DialogTitle>
            <DialogDescription>退出后需要重新输入账号密码。当前未保存的编辑会丢失。</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setLogoutOpen(false)}>
              取消
            </Button>
            <Button variant="destructive" onClick={handleLogout}>
              退出登录
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 新建项目：真实建项目流程（空白 / 从示例模板开始）。
          此前这个按钮只弹一句 toast 占位，等于告诉用户「这里做不了」。
          未点开就不挂载：否则壳层一挂就先把整个对话框 chunk 拉下来（跟动态 import 白拆）。 */}
      {newProjectOpen && (
        <Suspense fallback={null}>
          <NewProjectDialogLazy open onOpenChange={setNewProjectOpen} prefill={demoPrefill} />
        </Suspense>
      )}

      {/* 新建当事人：与当事人库里那个按钮**同一个弹窗**（含证件识别、查重、阵营选择），
          建完就地给结论，不把人带到另一个页面。按需加载与缓存刷新的口径见该文件。 */}
      <NewPartyDialogHost open={newPartyOpen} onOpenChange={setNewPartyOpen} />

      {/* 工具下拉选中的快捷工具弹窗（四张卡按需 lazy，未选不挂载） */}
      <NavbarToolsDialog tool={toolDialog} onClose={() => setToolDialog(null)} />
    </header>
  )
}

function NavLink({
  to,
  label,
  active,
  onSelect,
  onPrefetch,
}: {
  to: string
  label: string
  active: boolean
  onSelect: (to: string, e: React.MouseEvent<HTMLAnchorElement>) => void
  onPrefetch?: (to: string) => void
}) {
  // 鼠标悬停 / 键盘聚焦 / 触屏按下即预取目标页 chunk：从意图到点击的间隙通常够把
  // 小 chunk 拉完，点下去就是即时切换
  const prefetch = () => onPrefetch?.(to)
  return (
    <Link
      to={to}
      aria-current={active ? 'page' : undefined}
      onClick={(e) => onSelect(to, e)}
      onMouseEnter={prefetch}
      onFocus={prefetch}
      onTouchStart={prefetch}
      className={`flex cursor-pointer items-center rounded-card px-3 py-[7px] text-body font-medium whitespace-nowrap no-underline transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:min-h-11 max-[760px]:px-2.5 ${
        active ? 'bg-secondary text-foreground' : 'text-secondary-foreground'
      }`}
    >
      {label}
    </Link>
  )
}
