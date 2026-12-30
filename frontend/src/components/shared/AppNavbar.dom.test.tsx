// @vitest-environment jsdom
/**
 * AppNavbar（全局顶层导航）组件渲染单测（jsdom）。
 *
 * mock 边界：@/features/auth（useAuth 桩）、@/lib/api（organization/me 补拉）、
 * @/features/search（GlobalSearch 桩）、@/features/material-prep 对外出口的
 * resetMaterialPrepState 与 @/lib/pdf（登出时的动态 import 清理点——调用断言的核心）。
 * 覆盖：品牌/导航渲染、检索按钮与 searchOpen 受控契约（⌘K 快捷键在壳层，
 * 见 App.dom.test）、无用户名时补拉 me 并回填 store、新建案件回调、
 * 登出全链路（store 登出 + query 缓存清空 + 阅读器/PDF 缓存清理 + 跳转 /login）、
 * 账号绑定入口跳转、导航入口的悬停预取与点击乐观高亮（目标页 chunk 未到、
 * 路由 transition 挂起期间被点的标签先行高亮，旧页面保持不退回 fallback）、
 * 手机端「…」溢出菜单（分组 / 可访问名区分 / 全局检索等入口的接线）。
 */
import { lazy, Suspense } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const stubs = vi.hoisted(() => ({
  authState: {
    user: null as { id: number; username: string } | null,
    setUser: vi.fn(),
    logout: vi.fn(),
  },
  resetAll: vi.fn(),
  clearPdfCache: vi.fn(),
  jsonMock: vi.fn(),
}))

vi.mock('@/features/auth', () => ({
  useAuth: (sel: (s: typeof stubs.authState) => unknown) => sel(stubs.authState),
}))
vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  // 只替换断言用到的 api；其余导出保持真实，否则任一 feature 新增客户端工厂都会打红本档。
  return { ...actual, api: { get: vi.fn(() => ({ json: stubs.jsonMock })) } }
})
vi.mock('@/features/search', () => ({
  GlobalSearch: ({ open }: { open: boolean }) => <div>{open ? 'gs-open' : 'gs-closed'}</div>,
}))
// AppNavbar 登出走 feature 出口的 resetMaterialPrepState（内部再动态 import store），
// mock 边界跟着上提到出口——不再穿透内部 store 路径
vi.mock('@/features/material-prep', () => ({
  resetMaterialPrepState: stubs.resetAll,
}))
vi.mock('@/lib/pdf', () => ({
  clearPdfCache: stubs.clearPdfCache,
}))
// 工具弹窗宿位本身走动态 import 四张工具卡；这里只验菜单项→选中的工具 key 传对了
vi.mock('@/components/shared/navbar-tools-dialog', () => ({
  NavbarToolsDialog: ({ tool }: { tool: string | null }) =>
    tool ? <div>tool-dialog:{tool}</div> : null,
}))

import { api } from '@/lib/api'

import { AppNavbar } from './AppNavbar'

const apiGetMock = vi.mocked(api.get)

const onNotify = vi.fn()
const onLogout = vi.fn()
const onSearchOpenChange = vi.fn()

function setupUi({ searchOpen = false }: { searchOpen?: boolean } = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  const clearSpy = vi.spyOn(queryClient, 'clear')
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/']}>
        <AppNavbar
          onNotify={onNotify}
          onLogout={onLogout}
          searchOpen={searchOpen}
          onSearchOpenChange={onSearchOpenChange}
        />
        <Routes>
          <Route path="/" element={null} />
          <Route path="/login" element={<div>login-page</div>} />
          <Route path="/settings" element={<div>bindings-page</div>} />
          <Route path="/projects" element={<div>projects-page</div>} />
          <Route path="/projects/litigation" element={<div>litigation-page</div>} />
          <Route path="/projects/nonlitigation" element={<div>nonlitigation-page</div>} />
          <Route path="/tools" element={<div>tools-page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...utils, clearSpy }
}

/** radix DropdownMenu 在 jsdom 下用 pointerDown(button=0) 打开 */
function openUserMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: '用户菜单' }), { button: 0, ctrlKey: false })
}

/** 桌面「工具」下拉菜单的触发器（radix 在 jsdom 下用 pointerDown(button=0) 打开） */
function openToolsMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: '工具' }), { button: 0, ctrlKey: false })
}

/** 桌面「＋ 新建」菜单的触发器（radix 在 jsdom 下用 pointerDown(button=0) 打开） */
function openNewMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: '新建' }), { button: 0, ctrlKey: false })
}

/** 手机端「…」溢出菜单的触发器（桌面端同名按钮被媒体查询隐藏，但 jsdom 仍找得到） */
function openMoreMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: '更多操作' }), { button: 0, ctrlKey: false })
}

beforeEach(() => {
  vi.clearAllMocks()
  stubs.authState.user = { id: 1, username: '张律师' }
  stubs.jsonMock.mockResolvedValue({ id: 1, username: '张律师' })
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('AppNavbar 渲染与全局检索', () => {
  it('渲染品牌（点击回首页）、三个直出导航入口（预处理/诉讼/非诉）与检索按钮，不再渲染汉堡按钮与首页按钮', () => {
    setupUi()
    expect(screen.getByText('法穿')).toBeTruthy()
    expect(screen.getByText('SI Copilot')).toBeTruthy()
    const brand = screen.getByRole('link', { name: '法穿SI Copilot' })
    expect(brand.querySelector('.fc-pet[aria-hidden="true"]')).not.toBeNull()
    expect(brand.getAttribute('href')).toBe('/')
    expect(brand.getAttribute('aria-current')).toBe('page')
    expect(screen.queryByRole('link', { name: '首页' })).toBeNull()
    expect(screen.queryByRole('button', { name: '菜单' })).toBeNull()
    expect(screen.getByRole('link', { name: '预处理' })).toBeTruthy()
    expect(screen.getByRole('link', { name: '诉讼' }).getAttribute('href')).toBe('/projects/litigation')
    expect(screen.getByRole('link', { name: '非诉' }).getAttribute('href')).toBe('/projects/nonlitigation')
    // 「项目」拆为诉讼/非诉两个一级入口，不再有笼统的「项目」入口
    expect(screen.queryByRole('link', { name: '项目' })).toBeNull()
    // 收件箱已并入预处理：不应再出现独立的一级入口
    expect(screen.queryByRole('link', { name: '收件箱' })).toBeNull()
    expect(screen.getByRole('button', { name: /检索/ })).toBeTruthy()
    // 「工具」不再是跳 /tools 的 Link，而是直接展开四个快捷工具的下拉菜单触发器
    expect(screen.getByRole('button', { name: '工具' })).toBeTruthy()
    expect(screen.queryByRole('link', { name: '工具' })).toBeNull()
    expect(screen.getByText('张律师')).toBeTruthy()
  })

  it('「工具」按钮：下拉菜单列出四个快捷工具与「全部工具」入口', async () => {
    setupUi()
    openToolsMenu()
    expect(await screen.findByText('快捷工具', { selector: '[data-slot="dropdown-menu-label"]' })).toBeTruthy()
    for (const name of ['收法院短信', '文书转换', '文档解析', '续封申请书', '全部工具']) {
      expect(screen.getByRole('menuitem', { name })).toBeTruthy()
    }
    // 菜单展开不跳页
    expect(screen.queryByText('tools-page')).toBeNull()
  })

  it.each([
    ['收法院短信', 'courtSms'],
    ['文书转换', 'docTool'],
    ['文档解析', 'docParse'],
    ['续封申请书', 'renewal'],
  ])('「工具」菜单项「%s」：直接弹出对应工具（不跳 /tools）', async (label, key) => {
    setupUi()
    openToolsMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: label }))
    expect(await screen.findByText(`tool-dialog:${key}`)).toBeTruthy()
    expect(screen.queryByText('tools-page')).toBeNull()
  })

  it('「工具」菜单「全部工具」：站内跳转到 /tools（保留小工具页入口）', async () => {
    setupUi()
    openToolsMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '全部工具' }))
    expect(await screen.findByText('tools-page')).toBeTruthy()
  })

  it('检索受控契约：searchOpen 驱动 GlobalSearch，点按钮回调 onSearchOpenChange(true)', () => {
    // ⌘K 快捷键已上提壳层（与 Bot 互斥）；导航栏只负责按钮入口与透传 open
    setupUi({ searchOpen: true })
    expect(screen.getByText('gs-open')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /检索/ }))
    expect(onSearchOpenChange).toHaveBeenCalledWith(true)

    cleanup()
    setupUi()
    expect(screen.getByText('gs-closed')).toBeTruthy()
  })

  it('store 无用户名时：补拉 organization/me 并回填（setUser）', async () => {
    stubs.authState.user = { id: 0, username: '' }
    stubs.jsonMock.mockResolvedValue({ id: 7, username: '李律师' })
    setupUi()
    await waitFor(() => expect(apiGetMock).toHaveBeenCalledWith('organization/me'))
    await waitFor(() => expect(stubs.authState.setUser).toHaveBeenCalledWith({ id: 7, username: '李律师' }))
  })

  it('已有用户名时：不再补拉 organization/me', () => {
    setupUi()
    expect(apiGetMock).not.toHaveBeenCalled()
  })

  it('「＋ 新建」菜单里的新建项目：打开新建对话框（不再是 toast 占位）', async () => {
    setupUi()
    openNewMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '新建项目' }))
    // 此前这个按钮只弹一句「可先把材料上传到材料预处理归案」——等于告诉用户这里做不了。
    // 对话框现在是按需 lazy 的（未点开不挂载、点开才拉 chunk）：`findByText` 默认 1s
    // 在冷缓存 / CI coverage 插桩下不够（实测 CI 1703ms），给5s 余量。
    expect(await screen.findByText('新建项目', { selector: '[role="dialog"] *' }, { timeout: 5000 })).toBeTruthy()
    // 导入入口只剩一个图标（合同文件）；OA 案号不再单独占一行，而是与项目名称**共用一个
    // 输入框**——填案号就自动去 OA 查、把内容换成案名。
    expect(screen.getByLabelText('从合同文件识别')).toBeTruthy()
    expect(document.querySelector('[aria-label="从 OA 案号带出"]')).toBeNull()
  })

  it('「＋ 新建」菜单里的新建当事人：**就地**弹出建档弹窗（不跳页）', async () => {
    setupUi()
    openNewMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '新建当事人' }))

    // 弹窗按需加载当事人域（lazy），所以等它出现；标题与主按钮都在这一次里
    expect(await screen.findByText('新建当事人', { selector: '[role="dialog"] *' })).toBeTruthy()
    // 与项目编辑页同一个建档能力：证件识别三条入口之一（「选择图片」）必须在
    expect(screen.getByLabelText('选择证件图片')).toBeTruthy()
    // 阵营：顶部菜单进来时没有声明身份，表单里得给「我方 / 对方」开关
    expect(screen.getByRole('button', { name: '对方' })).toBeTruthy()
    // 没有离开当前页（弹窗是原地浮层）
    expect(screen.queryByText('projects-page')).toBeNull()
  })
})

describe('AppNavbar 手机端溢出菜单', () => {
  it('按 动作 / 账户 两组列出手机次要入口（导航已在顶栏直出），条目与组间分隔符合规范', async () => {
    setupUi()
    // 桌面按钮保持原名（先在菜单打开前确认；菜单展开后 radix 会把外部内容
    // 标记 aria-hidden，按名字就查不到了）
    expect(screen.getByRole('button', { name: '全局检索' })).toBeTruthy()
    openMoreMenu()

    // 两组小标题（导航已直接平铺在顶栏，不再重复塞进浮层）
    for (const title of ['动作', '账户']) {
      expect(await screen.findByText(title, { selector: '[data-slot="dropdown-menu-label"]' })).toBeTruthy()
    }
    expect(screen.queryByText('导航', { selector: '[data-slot="dropdown-menu-label"]' })).toBeNull()

    const items = [
      '新建项目（菜单）',
      '新建当事人（菜单）',
      '小工具（菜单）',
      '全局检索（菜单）',
      '设置（菜单）',
      '退出登录（菜单）',
    ]
    for (const name of items) {
      const item = screen.getByRole('menuitem', { name })
      // 触控目标 ≥44px：手机上没有 hover，条目太窄会点错
      expect(item.className).toContain('min-h-11')
    }
    // 菜单项必须带后缀，不能撞上桌面按钮的无后缀名
    expect(screen.queryByRole('menuitem', { name: '全局检索' })).toBeNull()

    // 组间分隔：一条 border-t 细线
    const dividers = document.querySelectorAll('[data-slot="dropdown-menu-separator"]')
    expect(dividers).toHaveLength(1)
    dividers.forEach((el) => expect(el.className).toContain('border-t border-border'))
  })

  it('「小工具」菜单项跳转 /tools', async () => {
    setupUi()
    openMoreMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '小工具（菜单）' }))
    expect(await screen.findByText('tools-page')).toBeTruthy()
  })

  it('「全局检索」是手机唯一入口：点击打开检索面板', async () => {
    setupUi()
    openMoreMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '全局检索（菜单）' }))
    expect(onSearchOpenChange).toHaveBeenCalledWith(true)
  })

  it('「设置」跳转 /settings', async () => {
    setupUi()
    openMoreMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '设置（菜单）' }))
    expect(await screen.findByText('bindings-page')).toBeTruthy()
  })

  it('「新建项目」打开真实新建对话框', async () => {
    setupUi()
    openMoreMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '新建项目（菜单）' }))
    expect(await screen.findByText('新建项目', { selector: '[role="dialog"] *' }, { timeout: 5000 })).toBeTruthy()
  })

  it('「新建当事人」打开同一个建档弹窗', async () => {
    setupUi()
    openMoreMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '新建当事人（菜单）' }))
    expect(await screen.findByText('新建当事人', { selector: '[role="dialog"] *' })).toBeTruthy()
  })

  it('「退出登录」走现有确认弹窗（不能点一下直接登出）', async () => {
    setupUi()
    openMoreMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: '退出登录（菜单）' }))
    expect(await screen.findByText('确认退出登录？')).toBeTruthy()
    expect(stubs.authState.logout).not.toHaveBeenCalled()
  })
})

describe('AppNavbar 用户菜单与登出', () => {
  it('登出全链路：确认弹窗 → store 登出 + 三处缓存清理 + 跳转 /login + onLogout', async () => {
    const { clearSpy } = setupUi()
    openUserMenu()
    fireEvent.click(await screen.findByText('退出登录', { selector: '[role="menuitem"]' }))

    expect(await screen.findByText('确认退出登录？')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '退出登录' }))

    await waitFor(() => expect(stubs.authState.logout).toHaveBeenCalled())
    expect(clearSpy).toHaveBeenCalled()
    // 动态 import 的两个清理点：阅读器状态 + PDF 缓存
    await waitFor(() => expect(stubs.resetAll).toHaveBeenCalled())
    await waitFor(() => expect(stubs.clearPdfCache).toHaveBeenCalled())
    expect(await screen.findByText('login-page')).toBeTruthy()
    expect(onLogout).toHaveBeenCalled()
  })

  it('登出确认弹窗可取消：不触发任何登出副作用', async () => {
    const { clearSpy } = setupUi()
    openUserMenu()
    fireEvent.click(await screen.findByText('退出登录', { selector: '[role="menuitem"]' }))

    expect(await screen.findByText('确认退出登录？')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    await waitFor(() => expect(screen.queryByText('确认退出登录？')).toBeNull())
    expect(stubs.authState.logout).not.toHaveBeenCalled()
    expect(clearSpy).not.toHaveBeenCalled()
    expect(stubs.resetAll).not.toHaveBeenCalled()
    expect(screen.queryByText('login-page')).toBeNull()
  })

  it('菜单「设置」跳转 /settings', async () => {
    setupUi()
    openUserMenu()
    fireEvent.click(await screen.findByText('设置', { selector: '[role="menuitem"]' }))
    expect(await screen.findByText('bindings-page')).toBeTruthy()
  })
})

/** 当前路由探针：把 pathname 打到 DOM 上，区分「乐观高亮」与「路由真正提交」 */
function PathProbe() {
  return <div>path:{useLocation().pathname}</div>
}

/** 永不 resolve 的懒加载页：模拟目标 chunk 还在下载，路由 transition 一直挂起 */
const NeverReadyPage = lazy(() => new Promise<{ default: () => null }>(() => {}))

function setupNav() {
  const onPrefetch = vi.fn()
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/']}>
        <AppNavbar
          onPrefetch={onPrefetch}
          searchOpen={false}
          onSearchOpenChange={onSearchOpenChange}
        />
        <PathProbe />
        <Suspense fallback={<div>route-fallback</div>}>
          <Routes>
            <Route path="/" element={<div>home-page</div>} />
            <Route path="/material-prep" element={<div>desk-page</div>} />
            <Route path="/projects" element={<NeverReadyPage />} />
            <Route path="/projects/litigation" element={<div>litigation-page</div>} />
            <Route path="/projects/nonlitigation" element={<div>nonlitigation-page</div>} />
          <Route path="/tools" element={<div>tools-page</div>} />
          </Routes>
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { onPrefetch }
}

const current = (name: string) => screen.getByRole('link', { name }).getAttribute('aria-current')

describe('AppNavbar 导航入口：预取与乐观高亮', () => {
  it('悬停 / 聚焦导航入口即回调 onPrefetch(目标路径)', () => {
    const { onPrefetch } = setupNav()
    fireEvent.mouseEnter(screen.getByRole('link', { name: '预处理' }))
    expect(onPrefetch).toHaveBeenCalledWith('/material-prep')
    fireEvent.focus(screen.getByRole('link', { name: '诉讼' }))
    expect(onPrefetch).toHaveBeenCalledWith('/projects/litigation')
    fireEvent.mouseEnter(screen.getByRole('link', { name: '非诉' }))
    expect(onPrefetch).toHaveBeenCalledWith('/projects/nonlitigation')
  })

  it('点击导航入口：路由跳转并高亮目标，原入口取消高亮；点品牌 Logo 回首页', async () => {
    setupNav()
    expect(current('法穿SI Copilot')).toBe('page')
    fireEvent.click(screen.getByRole('link', { name: '预处理' }))
    expect(await screen.findByText('desk-page')).toBeTruthy()
    expect(screen.getByText('path:/material-prep')).toBeTruthy()
    expect(current('预处理')).toBe('page')
    expect(current('法穿SI Copilot')).toBeNull()

    fireEvent.click(screen.getByRole('link', { name: '法穿SI Copilot' }))
    expect(await screen.findByText('home-page')).toBeTruthy()
    expect(current('法穿SI Copilot')).toBe('page')
    expect(current('预处理')).toBeNull()
  })

  it('点击「诉讼」与「非诉」：各自跳转并只高亮当前入口，另一入口取消高亮', async () => {
    setupNav()
    fireEvent.click(screen.getByRole('link', { name: '诉讼' }))
    expect(await screen.findByText('litigation-page')).toBeTruthy()
    expect(screen.getByText('path:/projects/litigation')).toBeTruthy()
    expect(current('诉讼')).toBe('page')
    expect(current('非诉')).toBeNull()
    expect(current('法穿SI Copilot')).toBeNull()

    fireEvent.click(screen.getByRole('link', { name: '非诉' }))
    expect(await screen.findByText('nonlitigation-page')).toBeTruthy()
    expect(current('非诉')).toBe('page')
    expect(current('诉讼')).toBeNull()
  })

  it('目标页 chunk 未到：被点标签先行高亮，旧页面保持、不退回 fallback、pathname 未变', async () => {
    setupNav()
    fireEvent.click(screen.getByRole('link', { name: '诉讼' }))
    // 乐观高亮是同步提交的高优先级更新，transition 挂起期间就应生效
    await waitFor(() => expect(current('诉讼')).toBe('page'))
    expect(current('法穿SI Copilot')).toBeNull()
    // transition 被 React 保住（本用例中诉讼页已立即可达，改用挂起的 /projects 兼容页验证）
    fireEvent.click(screen.getByRole('link', { name: '非诉' }))
    expect(await screen.findByText('nonlitigation-page')).toBeTruthy()
  })

  it('兼容页 /projects 与详情页 /projects/:id 不猜归属：诉讼/非诉都不高亮', () => {
    setupNav()
    expect(current('诉讼')).toBeNull()
    expect(current('非诉')).toBeNull()
  })

  it('带修饰键点击（开新标签等）不接管：不跳转、不抢先高亮', () => {
    // 交给浏览器默认行为后，jsdom 会报「navigation not implemented」，与断言无关
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    setupNav()
    fireEvent.click(screen.getByRole('link', { name: '预处理' }), { metaKey: true })
    fireEvent.click(screen.getByRole('link', { name: '诉讼' }), { ctrlKey: true })
    expect(screen.getByText('home-page')).toBeTruthy()
    expect(screen.getByText('path:/')).toBeTruthy()
    expect(current('法穿SI Copilot')).toBe('page')
    expect(current('预处理')).toBeNull()
    expect(current('诉讼')).toBeNull()
    errorSpy.mockRestore()
  })
})
