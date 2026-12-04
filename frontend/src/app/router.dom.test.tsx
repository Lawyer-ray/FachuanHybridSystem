// @vitest-environment jsdom
/**
 * 路由表里三处**有语义**的行为（jsdom）。
 *
 * 只测这三处、不测整张路由表：其余路由都是「路径 → 页面组件」的直连，
 * 真正行为在页面自己身上（各自有测试）。而下面三处藏着真故障：
 *
 * 1. `LegacyBindingsRedirect` 必须**保留 query**。旧账号绑定链接是
 *    `/settings/bindings?bound=1`，`bound=` 由设置页里的绑定面板消费；前转时
 *    丢掉 query，用户授权回来看到的是一个静默的设置页——「我到底绑上没有？」
 * 2. `BankLitigationCaseRoute` 用 `Number()` 而非 `parseInt`。
 *    `parseInt('12abc')` 得到 **12**，于是 `/bank-litigation/12abc` 悄悄打开
 *    第 12 个案子（合同/案件两套 id 各自独立自增，传错不报错、可能打开到
 *    别人家的案子）。`Number()` 给 NaN，走「案件不存在」分支才对。
 * 3. `RequireAuth` 的拒绝分支必须把 `pathname + search + hash` **原样**放进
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
/** 演示栈自动登录换回来的票据（setTokens 的入参都记在这里，用例据此断言「真的存了」） */
const tokensSet = vi.hoisted(() => [] as Array<{ access: string; refresh: string }>)
vi.mock('@/lib/token', () => ({
  hasUsableSession: () => session.usable,
  setTokens: (tokens: { access: string; refresh: string }) => {
    tokensSet.push(tokens)
    // 真实实现把票据写进 localStorage，之后 hasUsableSession() 为真；桩也照着翻，
    // 否则后续每条受保护路由都会再自动登录一遍（桩与真实现的分歧会掩盖真问题）
    session.usable = true
  },
}))

/**
 * 演示栈判定（`isDemoStack()`）与演示页 chunk 都换成可控桩：
 * - 真实实现按端口/sessionStorage 判断，jsdom 里改全局状态会让用例互相污染；
 * - 真实演示页 chunk 会拉控制台全家桶（倒计时、幕次卡），与路由守卫无关。
 */
const demo = vi.hoisted(() => ({ stack: false }))
vi.mock('@/features/demo', () => ({
  DemoCollabPageLazy: () => <div data-testid="demo-collab">协同演示</div>,
  DemoConsolePageLazy: () => <div data-testid="demo-console">演示控制台</div>,
  DemoDeckPageLazy: () => <div data-testid="demo-deck">展示帧</div>,
  DemoActorLazy: () => null,
  DemoLivePageLazy: () => <div data-testid="demo-live">终态展厅</div>,
  DemoPageLazy: () => <div data-testid="demo">演示入口</div>,
  isDemoStack: () => demo.stack,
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
    SocialCallbackPage: () => <div data-testid="social">回调页</div>,
  }
})

/** 路由实际交给页面的入参（每次挂载追加一条） */
const seen = vi.hoisted(() => ({ caseIds: [] as Array<number | null> }))

vi.mock('./preload', () => ({
  AssistantPageLazy: () => <AssistantParams />,
  EditProjectPageLazy: () => <ProjectEditParams />,
  // 首页桩带抛错开关：chunk 拉取失败时 AppRouter 外层的 ErrorBoundary 必须接住
  HomePageLazy: () => {
    if (crash.message) throw new Error(crash.message)
    return <div data-testid="home">首页</div>
  },
  ClientUploadPageLazy: () => <div data-testid="upload">上传页</div>,
  DeskPageLazy: () => <div data-testid="desk">预处理页</div>,
  ProjectDetailPageLazy: () => <div data-testid="project">项目详情</div>,
  WorkbenchPageLazy: () => <div data-testid="workbench">工作台</div>,
  SettingsPageLazy: () => <LocationTag testid="settings" />,
  ReviewWorkbenchPageLazy: () => <div data-testid="review">复审台</div>,
  PartyListPageLazy: () => <div data-testid="party-list">当事人库</div>,
  PartyDetailPageLazy: () => <div data-testid="party-detail">当事人</div>,
  BankLitigationPageLazy: ({ initialCaseId }: { initialCaseId?: number | null }) => {
    seen.caseIds.push(initialCaseId ?? null)
    return <div data-testid="bank-litigation">{String(initialCaseId ?? 'null')}</div>
  },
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

/** 演示栈自动登录接口的桩（`POST /api/v1/demo/litigation/auto-login`） */
const fetchMock = vi.fn<typeof fetch>()

/** 像真后端一样回一对票据 */
function autoLoginOk(payload: { access?: string; refresh?: string } = { access: 'a-token', refresh: 'r-token' }) {
  fetchMock.mockResolvedValue({ ok: true, json: async () => payload } as unknown as Response)
}

beforeEach(() => {
  seen.caseIds.length = 0
  session.usable = true
  tokensSet.length = 0
  demo.stack = false
  crash.message = ''
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  // 静音 React 对边界内抛错的真实输出（只留断言用）
  vi.spyOn(console, 'error').mockImplementation(() => {})
})

afterEach(() => {
  vi.unstubAllGlobals()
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

describe('BankLitigationCaseRoute', () => {
  it('/bank-litigation/12 把 12 传给页面', () => {
    renderAt('/bank-litigation/12')
    expect(screen.getByTestId('bank-litigation').textContent).toBe('12')
  })

  it("'12abc' 解出 null 而不是 12（parseInt 会悄悄打开第 12 个案子）", () => {
    renderAt('/bank-litigation/12abc')
    // 注释里点名的真实故障：parseInt('12abc') === 12。两套 id 各自独立自增，
    // 传错不一定报错、可能打开到别人家的合同/案件
    expect(screen.getByTestId('bank-litigation').textContent).toBe('null')
    expect(seen.caseIds).toEqual([null])
  })

  it('纯非数字同样为 null（走「案件不存在」分支）', () => {
    renderAt('/bank-litigation/abc')
    expect(seen.caseIds).toEqual([null])
  })
})

describe('RequireAuth：演示栈自动登录', () => {
  // 为什么这几条必须有测试：演示现场**没有人会去输密码**。自动登录失败时如果守卫生
  // 停在加载态，评委看到的是一个转圈的屏幕；如果放行，后面每个请求都 401。
  // 所以三条出口（成功放行 / 被拒回登录 / 网络炸回登录）都得钉住。

  it('未登录进 /demo：自动登录成功后直接放行，并把票据存下来', async () => {
    session.usable = false
    demo.stack = true
    autoLoginOk()

    renderAt(ROUTES.demo)

    expect(await screen.findByTestId('demo')).toBeTruthy()
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/demo/litigation/auto-login', { method: 'POST' })
    expect(tokensSet).toEqual([{ access: 'a-token', refresh: 'r-token' }])
  })

  it('自动登录被后端拒绝（res.ok=false）→ 回登录页，不把空票据当成功', async () => {
    session.usable = false
    demo.stack = true
    fetchMock.mockResolvedValue({ ok: false, json: async () => ({}) } as unknown as Response)

    renderAt(ROUTES.demo)

    // 回登录页时仍要带 from，人工登录后还能回到演示页
    expect(await screen.findByTestId('login')).toBeTruthy()
    expect(screen.getByTestId('login').textContent).toBe(ROUTES.demo)
    expect(tokensSet).toEqual([])
  })

  it('响应缺 refresh 视为失败（只有 access 撑不过 30 天，等于让人进去再被踢出来）', async () => {
    session.usable = false
    demo.stack = true
    autoLoginOk({ access: 'a-token' })

    renderAt(ROUTES.demo)

    expect(await screen.findByTestId('login')).toBeTruthy()
    expect(tokensSet).toEqual([])
  })

  it('自动登录请求抛错 → 回登录页（不能停在转圈里）', async () => {
    session.usable = false
    demo.stack = true
    fetchMock.mockRejectedValue(new Error('network down'))

    renderAt(ROUTES.demo)

    expect(await screen.findByTestId('login')).toBeTruthy()
  })

  it('自动登录在途时显示路由级加载块（不是白屏、也不是先闪一下登录框）', async () => {
    session.usable = false
    demo.stack = true
    fetchMock.mockImplementation(() => new Promise<Response>(() => undefined))

    renderAt(ROUTES.demo)

    expect(await screen.findByRole('status')).toBeTruthy()
    expect(screen.getByText('正在加载…')).toBeTruthy()
    expect(screen.queryByTestId('login')).toBeNull()
  })

  it('演示栈上的真业务页也自动补登录态（isDemoStack 分支，不只看 /demo 前缀）', async () => {
    session.usable = false
    demo.stack = true
    autoLoginOk()

    renderAt('/projects/7')

    expect(await screen.findByTestId('project')).toBeTruthy()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('非演示栈 + 非 /demo 路径：一次自动登录都不打（dev/正式库会 403，白响一次网络）', () => {
    session.usable = false
    renderAt('/projects/7')

    expect(fetchMock).not.toHaveBeenCalled()
    expect(screen.getByTestId('login')).toBeTruthy()
  })
})

describe('DemoAwareLoginRoute：/login 在演示栈上的自动放行', () => {
  it('已有可用会话：进 /login 直接进首页（不再要求重复登录）', async () => {
    renderAt(ROUTES.login)

    expect(await screen.findByTestId('home')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('已有可用会话 + state.from：回到原来那一页', async () => {
    renderAtState({ pathname: ROUTES.login, state: { from: '/projects/7' } })

    expect(await screen.findByTestId('project')).toBeTruthy()
  })

  it('state.from 指向 /login 自己时回落首页（否则自我跳转成死循环）', async () => {
    renderAtState({ pathname: ROUTES.login, state: { from: ROUTES.login } })

    expect(await screen.findByTestId('home')).toBeTruthy()
  })

  it('演示栈 + 无会话：自动登录成功后进首页', async () => {
    session.usable = false
    demo.stack = true
    autoLoginOk()

    renderAt(ROUTES.login)

    expect(await screen.findByTestId('home')).toBeTruthy()
    expect(tokensSet).toEqual([{ access: 'a-token', refresh: 'r-token' }])
  })

  it('演示栈 + 自动登录失败：退回登录表单（现场还能人工登录）', async () => {
    session.usable = false
    demo.stack = true
    autoLoginOk({})

    renderAt(ROUTES.login)

    expect(await screen.findByTestId('login')).toBeTruthy()
    // 失败时不能再带 from（这里是登录页自己，带上去就是环）
    expect(screen.getByTestId('login').textContent).toBe('(无原地址)')
  })

  it('演示栈 + 自动登录在途：先显示加载块', async () => {
    session.usable = false
    demo.stack = true
    fetchMock.mockImplementation(() => new Promise<Response>(() => undefined))

    renderAt(ROUTES.login)

    expect(await screen.findByRole('status')).toBeTruthy()
    expect(screen.queryByTestId('login')).toBeNull()
  })

  it('正式库（非演示栈）+ 无会话：直接给登录表单', () => {
    session.usable = false
    renderAt(ROUTES.login)

    expect(screen.getByTestId('login')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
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

describe('自动登录在途时离开页面', () => {
  /**
   * 自动登录是「进页面时顺手发一次」的请求，用户完全可能立刻切走（演示现场点错、
   * 或者一进来就被别的链接带走）。响应回来时组件已经卸载：此时再 setStatus /
   * setTokens 都是往一棵已经不存在的树上写，票据还会被默默存进 localStorage。
   * `alive` 守卫就是这两件事的唯一拦截点，两个组件（守卫与登录页）各有一份。
   */
  it('守卫：卸载后到的成功响应不再写凭证', async () => {
    session.usable = false
    demo.stack = true
    let finish: (res: Response) => void = () => undefined
    fetchMock.mockImplementation(() => new Promise<Response>((resolve) => (finish = resolve)))

    const { unmount } = renderAt(ROUTES.demo)
    await screen.findByRole('status')
    unmount()

    finish({ ok: true, json: async () => ({ access: 'a', refresh: 'r' }) } as unknown as Response)
    await Promise.resolve()

    expect(tokensSet).toEqual([])
  })

  it('守卫：卸载后到的失败不再改状态（不炸、不复活页面）', async () => {
    session.usable = false
    demo.stack = true
    let fail: (e: unknown) => void = () => undefined
    fetchMock.mockImplementation(
      () => new Promise<Response>((_resolve, reject) => (fail = reject)),
    )

    const { unmount } = renderAt(ROUTES.demo)
    await screen.findByRole('status')
    unmount()

    fail(new Error('boom'))
    await Promise.resolve()

    // 树已卸载、也没有被「复活」出任何内容
    expect(document.body.textContent).toBe('')
  })

  it('登录页：卸载后到的成功响应不再写凭证', async () => {
    session.usable = false
    demo.stack = true
    let finish: (res: Response) => void = () => undefined
    fetchMock.mockImplementation(() => new Promise<Response>((resolve) => (finish = resolve)))

    const { unmount } = renderAt(ROUTES.login)
    await screen.findByRole('status')
    unmount()

    finish({ ok: true, json: async () => ({ access: 'a', refresh: 'r' }) } as unknown as Response)
    await Promise.resolve()

    expect(tokensSet).toEqual([])
  })

  it('登录页：卸载后到的失败不再改状态', async () => {
    session.usable = false
    demo.stack = true
    let fail: (e: unknown) => void = () => undefined
    fetchMock.mockImplementation(
      () => new Promise<Response>((_resolve, reject) => (fail = reject)),
    )

    const { unmount } = renderAt(ROUTES.login)
    await screen.findByRole('status')
    unmount()

    fail(new Error('boom'))
    await Promise.resolve()

    // 树已卸载、也没有被「复活」出任何内容
    expect(document.body.textContent).toBe('')
  })
})
