import { lazy, Suspense, useEffect, useState, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router'

import { ErrorBoundary } from '@/components/shared/ErrorBoundary'
import { RouteFallback } from './shell/route-fallback'
import { hasUsableSession, setTokens } from '@/lib/token'
import { LoginRoute, SocialCallbackPage } from '@/features/auth'
import {
  DemoCollabPageLazy,
  DemoConsolePageLazy,
  DemoDeckPageLazy,
  DemoActorLazy,
  DemoLivePageLazy,
  DemoPageLazy,
  isDemoStack,
} from '@/features/demo'
import { AppShell } from './shell/AppShell'
import {
  AssistantPageLazy,
  EditProjectPageLazy,
  BankLitigationPageLazy,
  ClientUploadPageLazy,
  DeskPageLazy,
  HomePageLazy,
  PartyDetailPageLazy,
  PartyListPageLazy,
  ProjectDetailPageLazy,
  ReviewWorkbenchPageLazy,
  SettingsPageLazy,
  WorkbenchPageLazy,
} from './preload'
import { ROUTES, botSession, settings } from './paths'

/**
 * 顶层路由表：聚合各 feature 的页面（页面 chunk 在 ./preload 里 lazy 声明）。
 *
 * 路径字面量只允许出现在 ./paths.ts 的 ROUTES 里，这里一律引模板——改路由时
 * 想漏改一处都难。
 */

/**
 * 登录守卫。
 *
 * 判据是 `hasUsableSession()` 而不是「localStorage 里有没有 token 字符串」：
 * - access 过期、refresh 还活着（30 天）是**正常态**，api 层首个 401 会静默续期，
 *   此时把人甩回 /login 等于无故要求重新登录；
 * - 两份都过期时直接回登录页，省掉「先进壳层、再被 401 踢出来」的那次闪屏。
 *
 * 同时把原地址放进 `state.from`：登录（手输/通行密钥/静默恢复）成功后回到这一页，
 * 而不是一律回首页。
 */
function shouldTryDemoAutoLogin(pathname: string): boolean {
  if (typeof window === 'undefined') return false
  return (
    pathname.startsWith('/demo') || isDemoStack()
  )
}

function RequireAuth({ children }: { children: ReactNode }) {
  const location = useLocation()
  const authed = hasUsableSession()
  const canAutoLogin = !authed && shouldTryDemoAutoLogin(location.pathname)
  const [status, setStatus] = useState<'idle' | 'trying' | 'ok' | 'failed'>(() =>
    authed ? 'ok' : canAutoLogin ? 'trying' : 'failed',
  )

  useEffect(() => {
    if (authed) {
      setStatus('ok')
      return
    }
    if (!canAutoLogin) {
      setStatus('failed')
      return
    }
    let alive = true
    setStatus('trying')
    void fetch('/api/v1/demo/litigation/auto-login', { method: 'POST' })
      .then((res) => (res.ok ? (res.json() as Promise<{ access?: string; refresh?: string }>) : null))
      .then((data) => {
        if (!alive) return
        if (data?.access && data?.refresh) {
          setTokens({ access: data.access, refresh: data.refresh })
          setStatus('ok')
        } else {
          setStatus('failed')
        }
      })
      .catch(() => {
        if (alive) setStatus('failed')
      })
    return () => {
      alive = false
    }
  }, [authed, canAutoLogin])

  if (authed || status === 'ok') {
    return <>{children}</>
  }
  if (status === 'trying') {
    return <RouteFallback />
  }
  const from = `${location.pathname}${location.search}${location.hash}`
  return <Navigate to={ROUTES.login} replace state={{ from }} />
}

/** /settings/bindings → /settings：账号绑定页并入设置页后的旧路径前转（保留 query） */
function LegacyBindingsRedirect() {
  const { search } = useLocation()
  return <Navigate to={`${settings()}${search}`} replace />
}

/**
 * 旧收件箱路径 → 预处理页。收件箱现在是该页的默认阶段，故丢掉 search 也不会
 * 落错阶段（?stage=todo 之类的旧链接仍会由 materialPrep 的解析器兼容）。
 */
function LegacyInboxRedirect() {
  return <Navigate to={ROUTES.materialPrep} replace />
}

/** /assistant → /bot：Bot 页改名后的旧路径前转（旧书签、外链落地不掉 404） */
function LegacyBotRedirect() {
  return <Navigate to={ROUTES.bot} replace />
}

/**
 * /assistant/:sessionId → /bot/:sessionId：旧会话链接前转。
 *
 * `:sessionId` 必须带过去——只回 /bot 等于把「贴给别人的那条对话」默默变成新会话。
 * 取不到 id 时才回落列表页（与 BankLitigationCaseRoute 同一个 useParams 范式）。
 */
function LegacyBotSessionRedirect() {
  const { sessionId } = useParams()
  if (!sessionId) return <Navigate to={ROUTES.bot} replace />
  return <Navigate to={botSession(sessionId)} replace />
}

/**
 * 立案工作台（带案件 id）：把 URL 里的 `:id` 解出来交给页面。
 *
 * 页面对「id 从哪来」无感 —— 列表模式下它自己 setState，URL 模式下由这里注入。
 * 用 Number() 而非 parseInt：`parseInt('12abc')` 会得到 12，
 * 悄悄打开了另一个案子；Number 给 NaN，走「案件不存在」分支。
 */
function BankLitigationCaseRoute() {
  const { id } = useParams()
  const caseId = Number(id)
  return <BankLitigationPageLazy initialCaseId={Number.isFinite(caseId) ? caseId : null} />
}

/** 懒加载页统一包一层 RouteFallback（fallback 由 Suspense 兜） */
function lazyPage(node: ReactNode) {
  return <Suspense fallback={<RouteFallback />}>{node}</Suspense>
}

/**
 * 探针页路径。**唯一**允许出现在 paths.ts 之外的路径字面量，理由是它必须**不**进
 * `ROUTES`：`ui-tools/routes.ts` 的 navigate 白名单是由 ROUTES 编译出来的，进 ROUTES
 * 等于让 AI 能跳到一个 prod 里根本不存在的页面（被通配重定向回首页，白跳一次）。
 */
const DEV_UI_ACTION_PROBE_PATH = '/_dev/ui-action'

/**
 * 开发专用：界面动作探针页（`/_dev/ui-action`）。
 *
 * **为什么免登录、不在 RequireAuth 之下**：它只调用执行器、不发任何 API 请求。目的是让人
 * 在**真 Safari / Firefox** 上不登录就能验「点了按钮地址真的变了吗」「被拒的动作真的没动
 * 地址吗」——jsdom 证不了这一段（理由见 `features/copilot/dev/UiActionProbe.tsx` 文件头）。
 *
 * **prod 排除**：`import.meta.env.DEV` 在构建期被替换成 `false`，整个三元连同它包着的
 * `import()` 一起被摇掉，探针模块不进 dist（验证：`pnpm build` 后
 * `grep -rl "probe-loc" dist/` 必须无输出）。
 *
 * **为什么写相对路径而不是 `@/features/copilot/dev/UiActionProbe`**：ESLint 的跨 feature
 * 边界规则禁止深引别的 feature 内部文件；而把它放进 copilot 的桶出口，探针代码就会
 * 进 prod 的 copilot chunk —— 这正是本页唯一不能接受的事。
 */
const UiActionProbeLazy = import.meta.env.DEV
  ? lazy(() => import('../features/copilot/dev/UiActionProbe'))
  : null

function DemoAwareLoginRoute() {
  const location = useLocation()
  const onDemoStack = isDemoStack()
  const [status, setStatus] = useState<'trying' | 'ok' | 'form'>(() =>
    hasUsableSession() ? 'ok' : onDemoStack ? 'trying' : 'form',
  )

  useEffect(() => {
    if (status !== 'trying') return
    let alive = true
    void fetch('/api/v1/demo/litigation/auto-login', { method: 'POST' })
      .then((res) => (res.ok ? (res.json() as Promise<{ access?: string; refresh?: string }>) : null))
      .then((data) => {
        if (!alive) return
        if (data?.access && data?.refresh) {
          setTokens({ access: data.access, refresh: data.refresh })
          setStatus('ok')
        } else {
          setStatus('form')
        }
      })
      .catch(() => {
        if (alive) setStatus('form')
      })
    return () => {
      alive = false
    }
  }, [status])

  if (status === 'ok') {
    const state = location.state as { from?: string } | null
    return <Navigate to={state?.from && state.from !== ROUTES.login ? state.from : ROUTES.home} replace />
  }
  if (status === 'trying') return <RouteFallback />
  return <LoginRoute />
}

export function AppRouter() {
  return (
    <ErrorBoundary>
      <Routes>
        {/* 登录页：演示栈自动免登录放行；正式库正常渲染登录表单 */}
        <Route path={ROUTES.login} element={<DemoAwareLoginRoute />} />
        {/* 社交登录回调：飞书/微信授权后由后端 302 到此，用一次性码换 JWT */}
        <Route path={ROUTES.socialCallback} element={<SocialCallbackPage />} />
        {/* 客户材料上传（公开）：链接即凭证，不进 RequireAuth */}
        <Route path={ROUTES.clientUpload} element={lazyPage(<ClientUploadPageLazy />)} />
        {/* dev-only 界面动作探针页：与 /login 同层（不在 RequireAuth 之下），理由见上方声明处 */}
        {import.meta.env.DEV && UiActionProbeLazy && (
          <Route path={DEV_UI_ACTION_PROBE_PATH} element={lazyPage(<UiActionProbeLazy />)} />
        )}
        {/* 中泰全流程演示入口页：不进 AppShell（只是一个说明/入口页）。
            正式演示 /demo/cn-th 在 AppShell 里，律师侧要有真实导航栏；
            壳层对 /demo 隐藏 Copilot 抽屉与底部 pill，见 AppShell。 */}
        <Route path={ROUTES.demo} element={<RequireAuth>{lazyPage(<DemoPageLazy />)}</RequireAuth>} />
        <Route
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          {/* 中泰全流程演示：律师侧复用真实 AppShell 导航栏；客户上传链接视图
              在页面内用全屏浮层盖住导航栏（公开页本来就没有应用导航）。 */}
          <Route path={ROUTES.demoCollab} element={<DemoCollabPageLazy />} />
          {/* 诉讼线演示控制台：17 步单屏镜像 + 三档模式 + 4 个展示帧 + 3 个外部系统 mock。
              开场/收尾页在 public/demo-litigation/ 下（静态 HTML，不经路由）。 */}
          <Route path={ROUTES.demoLitigation} element={<DemoConsolePageLazy />} />
          <Route path={ROUTES.demoDeck} element={<DemoDeckPageLazy />} />
          {/* 诉讼线演示自由查看入口（/demo/live 终态展厅，直达真路由 + 软闸门） */}
          <Route path={ROUTES.demoLive} element={<DemoLivePageLazy />} />
          {/* 首页 · 今日工作台（home 域含工具坞弹窗全家桶，懒加载拆出首屏包） */}
          <Route path={ROUTES.home} element={<HomePageLazy />} />
          {/* 收件箱已并入预处理页的「收件箱」阶段（流水线第一段）。旧路径保留
              前转：收件箱正是该页的默认阶段，故不需要透传 query 也不会落错。 */}
          <Route path={ROUTES.inbox} element={<LegacyInboxRedirect />} />
          <Route path={ROUTES.materialPrep} element={<DeskPageLazy />} />
          {/* 详情页：/material-prep/:id —— 可刷新、可分享、支持前进后退 */}
          <Route path={ROUTES.materialPrepDetail} element={<DeskPageLazy />} />
          {/* 项目主页：合同大行流 + 详情抽屉。路由用 projects 而非 cases——本页是
              合同与案件融合展示，单说合同或案件都不准确；cases 在后端已明确指案件。 */}
          <Route path={ROUTES.projects} element={<WorkbenchPageLazy />} />
          {/* 项目详情：一条 URL（:id = 委托合同 id），按 deal.lit 分流左栏——
              诉讼走案件程序链、非诉走合同文件夹。不再用 /nonlit 后缀暴露分类词。 */}
          <Route path={ROUTES.projectDetail} element={<ProjectDetailPageLazy />} />
        {/* 静态段 `edit` 比 `:id` 更具体，react-router 按分段优先匹配，不会抢详情页 */}
        <Route path={ROUTES.projectEdit} element={<EditProjectPageLazy />} />
          {/* 银行批量诉讼（场景 2）：列表与立案工作台共用同一页组件，
              `:id` 有值时打开指定案件的工作台。两者必须同一条组件 ——
              工作台内的四个分区（起诉条件/要素式转换/OA/一张网）都依赖
              同一个 caseId 状态，拆成两个页面会让「从列表点进 B 案、
              另一个标签页还停在 A 案」成为可能。 */}
          <Route path={ROUTES.bankLitigation} element={lazyPage(<BankLitigationPageLazy />)} />
          <Route path={ROUTES.bankLitigationCase} element={lazyPage(<BankLitigationCaseRoute />)} />
          {/* 当事人库：**不进导航栏**（入口＝⌘K 检索命中 + 业务页的 PartyLink + 直接 URL），
              但没有导航入口不等于可以不建页——检索与业务页链接都要落到它。 */}
          <Route path={ROUTES.clients} element={<PartyListPageLazy />} />
          {/* 当事人 360：可外链、可收藏。静态段 /parties 由上面那条先匹配，两条不互抢。 */}
          <Route path={ROUTES.clientDetail} element={<PartyDetailPageLazy />} />
          {/* 合同复审工作台（发起审查后跳入；参数与 ReviewWorkbenchPage 的 useParams 对齐） */}
          <Route path={ROUTES.projectReview} element={<ReviewWorkbenchPageLazy />} />
          {/* Bot 独立页（全宽）：抽屉面板宽 600~1200px，多 agent 并排时每栏放不下。
              两者共用同一个 copilot store（切过去就是同一段对话）；/bot 上壳层
              不再渲染抽屉，避免同一段对话两个输入框同屏。

              `/bot/:sessionId` 与 `/bot` **必须指向同一个页面组件**：会话
              进 URL 只改 URL，对话区、流式与装配都还在同一份 store 上（hook 在页面里做
              双向同步，见 features/copilot/hooks/use-session-route）。拆成两个页面
              组件 = 两份 store 订阅 + 两套装配，切会话会重挂整棵对话树。 */}
          <Route path={ROUTES.bot} element={<AssistantPageLazy />} />
          <Route path={ROUTES.botSession} element={<AssistantPageLazy />} />
          {/* 旧路径前转：/assistant（含 :sessionId）→ /bot，见 LegacyBotRedirect /
              LegacyBotSessionRedirect 上的注释 */}
          <Route path={ROUTES.legacyAssistant} element={<LegacyBotRedirect />} />
          <Route path={ROUTES.legacyAssistantSession} element={<LegacyBotSessionRedirect />} />
          {/* 设置：系统状态 + 账号绑定 */}
          <Route path={ROUTES.settings} element={<SettingsPageLazy />} />
          {/* 旧路径迁移：账号绑定已并入设置页。保留 query 前转（bound= 绑定成功
              标记由设置页里的绑定面板消费，丢了就不弹成功提示） */}
          <Route path={ROUTES.legacyBindings} element={<LegacyBindingsRedirect />} />
        </Route>
        <Route path="*" element={<Navigate to={ROUTES.home} replace />} />
      </Routes>
      {/* 全站所有页面右下角 4:50 悬浮倒计时（默认可见、可隐藏、首次点击/空格启动） */}
      <Suspense fallback={null}>
        <DemoActorLazy />
      </Suspense>
    </ErrorBoundary>
  )
}
