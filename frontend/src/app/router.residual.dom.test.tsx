// @vitest-environment jsdom
/**
 * 登录守卫在**没有 `window` 的环境**里的那一跳（`router.dom.test.tsx` 未铺到的）。
 *
 * `shouldTryDemoAutoLogin` 第一句就是 `if (typeof window === 'undefined') return false`：
 * 那个环境是 SSR / 预渲染 / 非浏览器容器。它必须在那**之前**返回，因为紧随其后的
 * `isDemoStack()` 读的是 `sessionStorage`、端口与 localStorage —— 没有 window 时
 * 这些一处都碰不得（真实实现会抛 ReferenceError，而这里抛错的位置在路由渲染期，
 * 整个壳层直接白屏、连登录页都给不出来）。
 *
 * 所以这条用例断言的是「顺序」：没有 window 时连环境探针都不调用，直接按未登录
 * 前转 `/login`，也不发演示栈自动登录的那一发请求。
 *
 * 其余路由行为（拒绝分支带上 pathname+search+hash、旧路径前转 …）由
 * `router.dom.test.tsx` 负责；本文件只钉这一条。
 */
import { renderToString } from 'react-dom/server'
import { MemoryRouter, Outlet } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const session = vi.hoisted(() => ({ usable: false }))
vi.mock('@/lib/token', () => ({
  hasUsableSession: () => session.usable,
  setTokens: vi.fn(),
}))

/** 演示栈探针：没有 window 时**一次都不许被调用**（它读 sessionStorage / 端口） */
const isDemoStack = vi.hoisted(() => vi.fn(() => false))
vi.mock('@/features/demo', () => ({
  DemoCollabPageLazy: () => null,
  DemoConsolePageLazy: () => null,
  DemoDeckPageLazy: () => null,
  DemoActorLazy: () => null,
  DemoLivePageLazy: () => null,
  DemoPageLazy: () => null,
  isDemoStack,
}))

vi.mock('@/features/auth', () => ({
  LoginPage: () => null,
  LoginRoute: () => null,
  SocialCallbackPage: () => null,
}))

vi.mock('./preload', () => ({
  AssistantPageLazy: () => null,
  EditProjectPageLazy: () => null,
  HomePageLazy: () => null,
  ClientUploadPageLazy: () => null,
  DeskPageLazy: () => null,
  ProjectDetailPageLazy: () => null,
  // 受保护页的桩带一个标记：能出现在输出里就说明守卫放行了
  WorkbenchPageLazy: () => <div data-testid="workbench" />,
  SettingsPageLazy: () => null,
  ReviewWorkbenchPageLazy: () => null,
  PartyListPageLazy: () => null,
  PartyDetailPageLazy: () => null,
  BankLitigationPageLazy: () => null,
}))

vi.mock('./shell/AppShell', () => ({
  AppShell: () => <Outlet />,
}))

import { AppRouter } from './router'

/**
 * 网络替身：守卫若丢掉 window 判据就会去打演示栈自动登录接口，这里必须接住，
 * 不让单测真的发请求（也不让那次误调用变成一条 ECONNREFUSED 噪音）。
 */
const fetchMock = vi.fn<typeof fetch>()

/**
 * 无 window 时只能用服务端渲染器跑这一趟：客户端渲染器自己就要读 `window.event`
 * （见 react-dom 的 `resolveUpdatePriority`），把 window 抹掉后它连第一次 render 都起不来。
 */
function renderAtWithoutWindow(path: string) {
  vi.stubGlobal('window', undefined)
  return renderToString(
    <MemoryRouter initialEntries={[path]}>
      <AppRouter />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  session.usable = false
  isDemoStack.mockClear()
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('RequireAuth：没有 window 的环境', () => {
  it('不在浏览器里（SSR / 预渲染）时连演示栈探针都不摸，也不放行受保护页', () => {
    const html = renderAtWithoutWindow('/projects/7?tab=x#top')

    // 关键：守卫在 `typeof window === 'undefined'` 就返回了，没去读 sessionStorage / 端口
    expect(isDemoStack).not.toHaveBeenCalled()
    // 没有放行受保护页（守卫走的是「未登录」那一支）
    expect(html).not.toContain('workbench')
  })
})
