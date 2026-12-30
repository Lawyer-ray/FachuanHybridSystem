// @vitest-environment jsdom
/**
 * 路由表里两处**有语义**的行为（jsdom）。
 *
 * 只测这两处、不测整张路由表：其余路由都是「路径 → 页面组件」的直连，
 * 真正行为在页面自己身上（各自有测试）。而下面两处藏着真故障：
 *
 * 1. `LegacyBindingsRedirect` 必须**保留 query**。旧账号绑定链接是
 *    `/settings/bindings?bound=1`，`bound=` 由设置页里的绑定面板消费；前转时
 *    丢掉 query，用户授权回来看到的是一个静默的设置页——「我到底绑上没有？」
 * 2. `RequireAuth` 的拒绝分支必须把 `pathname + search + hash` **原样**放进
 *    `state.from`：那是「登录后回原页」的唯一数据来源，漏掉 search/hash 就落到别处。
 *
 * 上述逻辑都在模块内（`RequireAuth` 也是私有的），所以用真实路由表驱动：
 * - `./shell/AppShell` 换成带 `<Outlet />` 的薄桩（用它自己的 `<Routes>` 会把
 *   子路由吃掉，父路由上的页面根本渲染不出来）；
 * - `./preload` 与 `@/features/auth` 也换桩：真实懒加载 chunk 会拉 pdfjs 等
 *   重依赖，而本文件只关心路由算出来的值；
 * - **ErrorBoundary 保留真实实现**：它的 `useLocation()` 需要跑在 router 上下文
 *   里，mock 掉反而会让整棵树在 context 缺失时抛错并显示「页面出错了」。
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Outlet, useLocation, useParams } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// 守卫判据是 hasUsableSession（而不是「有没有 token 字符串」）：默认「已登录」，
// 要跑拒绝分支的用例自己翻成 false（beforeEach 复位）
const session = vi.hoisted(() => ({ usable: true }))
vi.mock('@/lib/token', () => ({
  hasUsableSession: () => session.usable,
}))

/** 让某个页面桩按需抛错（模拟懒加载 chunk 拉取失败 / 页面渲染崩溃） */
const crash = vi.hoisted(() => ({ message: '' }))
vi.mock('@/features/auth', async () => {
  const { useLocation } = await import('react-router')
  return {
    LoginPage: () => <div data-testid="login">登录页</div>,
    // 把 RequireAuth 塞进 state.from 的原地址打出来：页面桩只要证明「值传到了」，
    // 真正的跳转由 features/auth/LoginRoute.dom.test.tsx 负责
    LoginRoute: () => {
      const state = useLocation().state as { from?: string } | null
      return <div data-testid="login">{state?.from ?? '(无原地址)'}</div>
    },
    RegisterPage: () => <div data-testid="register">注册页</div>,
    SocialCallbackPage: () => <div data-testid="social">回调页</div>,
  }
})

vi.mock('./preload', () => ({
  AssistantPageLazy: () => <AssistantParams />,
  EditProjectPageLazy: () => <ProjectEditParams />,
  // 首页桩带抛错开关：chunk 拉取失败时 AppRouter 外层的 ErrorBoundary 必须接住
  HomePageLazy: () => {
    if (crash.message) throw new Error(crash.message)
    return <div data-testid="home">首页</div>
  },
  ClientUploadPageLazy: () => <div data-testid="upload">上传页</div>,
  // 中泰非诉演示（/demo 入口页 + /demo/cn-th 剧本页）：桩只要能被路由渲染出来，
  // 剧本本身的行为由 features/demo 的用例负责
  DemoPageLazy: () => <div data-testid="demo">演示首页</div>,
  DemoCollabPageLazy: () => <div data-testid="demo-collab">中泰演示</div>,
  DeskPageLazy: () => <div data-testid="desk">预处理页</div>,
  ProjectDetailPageLazy: () => <div data-testid="project">项目详情</div>,
  CaseDetailPageLazy: () => <CaseDetailParams />,
  WorkbenchPageLazy: () => <div data-testid="workbench">工作台</div>,
  SettingsPageLazy: () => <LocationTag testid="settings" />,
  ToolsPageLazy: () => <div data-testid="tools">工具页</div>,
  ReviewWorkbenchPageLazy: () => <div data-testid="review">复审台</div>,
  PartyListPageLazy: () => <div data-testid="party-list">当事人库</div>,
  PartyDetailPageLazy: () => <div data-testid="party-detail">当事人</div>,
}))

vi.mock('./shell/AppShell', () => ({
  // 必须渲染 <Outlet />：父路由上的页面（本文件测的这几条）靠它出现
  AppShell: () => (
    <div data-testid="shell">
      <Outlet />
    </div>
  ),
}))

/**
 * 把当前 location（含 search）打到页面上，用于验证前转保留了 query。
 *
 * 必须用 `useLocation()` 而不是 `window.location`：MemoryRouter 不碰真实
 * history，只有 router 内部的 location 反映前转结果。
 */
function LocationTag({ testid }: { testid: string }) {
  const loc = useLocation()
  return <div data-testid={testid}>{`${loc.pathname}${loc.search}`}</div>
}

/**
 * 助手页桩：把路由吐给它的 `:sessionId` 打到页面上。
 *
 * 两条 Route（`/bot` 与 `/bot/:sessionId`）必须指向**同一个页面
 * 组件**，所以这里也共用同一个桩——它读得到 id，就说明 id 是由 URL 交给页面的，
 * 页面自己不需要再解析一次路径。
 */
function AssistantParams() {
  const { sessionId } = useParams()
  return <div data-testid="assistant">{sessionId ?? '(无会话)'}</div>
}

/**
 * 项目编辑页桩：把路由给的 `:id` 打出来。
 *
 * 编辑页与详情页共用 `/projects/:id` 前缀，只多一段静态 `edit`——这条用例就是
 * 钉住「静态段不会被 `:id` 抢走」。
 */
function ProjectEditParams() {
  const { id } = useParams()
  return <div data-testid="project-edit">{id ?? '(无 id)'}</div>
}

/**
 * 案件详情页桩：把路由给的案件 id 打出来（嵌套 `/projects/:id/cases/:caseId` 取
 * `:caseId`；孤案 `/cases/:id` 取 `:id`）。
 */
function CaseDetailParams() {
  const { id, caseId } = useParams()
  return <div data-testid="case-detail">{caseId ?? id ?? '(无 id)'}</div>
}

import { ROUTES, botSession } from './paths'
import { AppRouter } from './router'

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRouter />
    </MemoryRouter>,
  )
}

/** 带 location.state 的入口（登录页要靠 `state.from` 回原页，这条链路只能这么起） */
function renderAtState(entry: { pathname: string; state?: unknown }) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <AppRouter />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  session.usable = true
  crash.message = ''
  // 静音 React 对边界内抛错的真实输出（只留断言用）
  vi.spyOn(console, 'error').mockImplementation(() => {})
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('RequireAuth 拒绝分支', () => {
  it('未登录访问受保护页 → 前转 /login，并原样带上 pathname+search+hash', () => {
    session.usable = false
    renderAt('/projects/7?tab=x#top')

    // 「登录后回原页」唯一的数据来源：拼错（漏 search / 漏 hash）就回不到原页
    expect(screen.getByTestId('login').textContent).toBe('/projects/7?tab=x#top')
  })
})

describe('未知路径兜底', () => {
  it('未知路径回首页（不能白屏）', () => {
    renderAt('/some/unknown/path')
    expect(screen.getByTestId('home')).toBeTruthy()
  })
})

describe('Bot 独立页路由', () => {
  it('ROUTES.bot 渲染助手页（路径模板只在 paths.ts 里定义）', () => {
    renderAt(ROUTES.bot)
    expect(screen.getByTestId('assistant').textContent).toBe('(无会话)')
  })

  it('ROUTES.botSession 把 :sessionId 交给**同一个**助手页', () => {
    renderAt(botSession('s-1'))
    expect(screen.getByTestId('assistant').textContent).toBe('s-1')
  })

  it('id 里的保留字符绕一圈回到页面是原样（botSession 编码 ↔ 路由解码）', () => {
    renderAt(botSession('a/b c'))
    expect(screen.getByTestId('assistant').textContent).toBe('a/b c')
  })
})

describe('Bot 页旧路径前转（/assistant → /bot）', () => {
  // 为什么这两条必须有测试：它们保护的是**已经发出去的东西** —— 律师的收藏夹、
  // 微信里贴给同事的会话链接。前转一旦漏掉，旧链接就是 404；只前转到 /bot 而不带
  // sessionId，那条链接会默默变成一个新对话，比 404 更难发现。

  it('/assistant 前转到 Bot 页（旧书签、外链落地不掉 404）', () => {
    renderAt(ROUTES.legacyAssistant)
    expect(screen.getByTestId('assistant').textContent).toBe('(无会话)')
  })

  it('/assistant/<id> 前转时必须把 :sessionId 带过去（只回 /bot 等于把链接变成新对话）', () => {
    renderAt('/assistant/s-1')
    expect(screen.getByTestId('assistant').textContent).toBe('s-1')
  })

  it('旧会话 id 里的保留字符同样原样带回（前转不得二次编码）', () => {
    renderAt('/assistant/a%2Fb%20c')
    expect(screen.getByTestId('assistant').textContent).toBe('a/b c')
  })
})

/**
 * 中泰非诉演示（2026-12-07 从 `ace406814` 挑回来，只带回非诉线）。
 *
 * 两句断言钉住的是**壳层归属**，不是页面内容：入口页故意不在 AppShell 里（它只是
 * 一个片单 + 「哪些是真的」的说明），剧本页必须在 AppShell 里（律师侧要真实导航栏，
 * 客户上传那一段由页面自己用全屏浮层盖住）。把两条弄反，页面仍然能打开，
 * 但会多一條空导航栏 / 少一通导航——只能靠测试看。
 */
describe('中泰非诉演示路由', () => {
  it('/demo 入口页不进 AppShell', () => {
    renderAt(ROUTES.demo)
    expect(screen.getByTestId('demo')).toBeTruthy()
    expect(screen.queryByTestId('shell')).toBeNull()
  })

  it('/demo/cn-th 剧本页在 AppShell 里', () => {
    renderAt(ROUTES.demoCollab)
    expect(screen.getByTestId('demo-collab')).toBeTruthy()
    expect(screen.getByTestId('shell')).toBeTruthy()
  })
})

describe('LegacyBindingsRedirect', () => {
  it('ROUTES.projectEdit 渲染编辑页，并把 :id 交给它（静态段不被 :id 抢走）', () => {
    renderAt('/projects/7/edit')
    expect(screen.getByTestId('project-edit').textContent).toBe('7')
    // 详情页不应该同时渲染
    expect(screen.queryByTestId('project')).toBeNull()
  })

  it('保留 query 前转到 /settings（bound=1 丢了就不弹绑定成功提示）', () => {
    renderAt('/settings/bindings?bound=1')
    // 断言最终 location 而不是「有没有调用 navigate」：query 是否保留是用户
    // 可见的结果，也是这条前转唯一容易写错的地方
    expect(screen.getByTestId('settings').textContent).toBe('/settings?bound=1')
  })

  it('没有 query 时前转成干净路径，不留孤零零的 ?', () => {
    renderAt('/settings/bindings')
    expect(screen.getByTestId('settings').textContent).toBe('/settings')
  })
})

describe('LoginEntryRoute：/login 的已登录前转', () => {
  it('已有可用会话：进 /login 直接进首页（不再要求重复登录）', () => {
    renderAt(ROUTES.login)

    expect(screen.getByTestId('home')).toBeTruthy()
  })

  it('已有可用会话 + state.from：回到原来那一页', () => {
    renderAtState({ pathname: ROUTES.login, state: { from: '/projects/7' } })

    expect(screen.getByTestId('project')).toBeTruthy()
  })

  it('state.from 指向 /login 自己时回落首页（否则自我跳转成死循环）', () => {
    renderAtState({ pathname: ROUTES.login, state: { from: ROUTES.login } })

    expect(screen.getByTestId('home')).toBeTruthy()
  })

  it('没有可用会话：直接给登录表单', () => {
    session.usable = false
    renderAt(ROUTES.login)

    expect(screen.getByTestId('login')).toBeTruthy()
  })
})

describe('RegisterEntryRoute：/register 的未登录入口', () => {
  it('未登录：渲染注册页', () => {
    session.usable = false
    renderAt(ROUTES.register)

    expect(screen.getByTestId('register')).toBeTruthy()
  })

  it('已有可用会话：不进注册页，直接回首页', () => {
    renderAt(ROUTES.register)

    expect(screen.getByTestId('home')).toBeTruthy()
    expect(screen.queryByTestId('register')).toBeNull()
  })
})

describe('小工具页路由', () => {
  it('ROUTES.tools 在 AppShell 里渲染小工具页', () => {
    renderAt(ROUTES.tools)
    expect(screen.getByTestId('tools')).toBeTruthy()
    expect(screen.getByTestId('shell')).toBeTruthy()
  })
})

describe('旧收件箱路径前转', () => {
  it('/inbox 前转到预处理页（收件箱已是该页的默认阶段）', () => {
    renderAt(ROUTES.inbox)

    expect(screen.getByTestId('desk')).toBeTruthy()
  })
})

describe('懒加载页面失败兜底', () => {
  // 部署新版本后旧 chunk 会 404，此时浏览器抛的是「Failed to fetch dynamically
  // imported module」。整棵路由树外面那层 ErrorBoundary 就是为这一刻存在的：
  // 没有它，律师看到的是白屏。
  it('页面 chunk 拉不到：整站显示「页面资源加载失败」+ 重新加载，不白屏', async () => {
    crash.message = 'Failed to fetch dynamically imported module: /assets/Home-old.js'

    renderAt(ROUTES.home)

    expect(await screen.findByText('页面资源加载失败')).toBeTruthy()
    expect(screen.getByRole('button', { name: '重新加载' })).toBeTruthy()
    expect(screen.queryByTestId('home')).toBeNull()
  })

  it('页面渲染异常：走通用兜底文案（与 chunk 失败区分，排查方向不同）', async () => {
    crash.message = 'Cannot read properties of undefined'

    renderAt(ROUTES.home)

    expect(await screen.findByText('页面出错了')).toBeTruthy()
    expect(screen.queryByText('页面资源加载失败')).toBeNull()
  })
})
