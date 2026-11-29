/**
 * `/login` 的入口闸门：**手里还有有效凭证就直接进系统，不要求重新登录**。
 *
 * 路由层只写 `<LoginRoute />`，由本组件决定渲染登录页还是重定向，原因见
 * `session-restore.ts` 的文件头：登录页自身不知道「我是被谁打开、手里有没有
 * 可用凭证」，把这套判定塞进 LoginPage 会让一个纯展示组件同时承担
 * 会话恢复与开场动画两套时序。
 *
 * 三态：
 * - `checking`：有可用凭证，正在（必要时先刷新）向服务端核实。**必须给一个
 *   稳定的中间态**——直接先渲染登录页再跳走，用户会看到一次「欢迎回来」闪屏，
 *   还以为自己的登录态丢了；
 * - `restored`：直接跳到原目标页（`RequireAuth` 记录过的地址优先）；
 * - `anonymous`：没有可用凭证（或用户在换人登录，见下方 `?switch=1`）→ 登录表单。
 *
 * 开场动画（约 8 秒）只在真正要输密码时播：恢复登录态时跳过，否则每次打开
 * 书签都要先看一遍粒子动画才进系统。
 */
import { useEffect, useState } from 'react'
import { Navigate, useLocation } from 'react-router'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { hasUsableSession } from '@/lib/token'

import './login.css'
import { LoginPage } from './LoginPage'
import { usePostLoginPath } from './post-login-path'
import { discardUnusableSession, restoreSessionOnce, type SessionRestoreResult } from './session-restore'

type GateState = SessionRestoreResult | 'checking'

/**
 * `?switch=1`：本人不想被自动放行，而是要在**同一台电脑上换一个人登录**。
 *
 * 两人共用一台工作站的场景（律所工位很常见）：A 还在登录态，B 打开 /login 想登自己的账号。
 * 默认行为（有凭证就进系统）会把 B 直接顶进 A 的会话——那不是 B 想要的。带这个参数进
 * 登录页即跳过自动恢复，直接给表单；B 登录成功后 localStorage 里的 token 被覆盖，
 * 自然就是「最新的那一份」。
 *
 * 注意：这里**不**预先清掉 A 的凭证——B 只是打开页面看一了眼就离开、或者密码输了
 * 一半，不该把 A 踢下线。真正的切换由 B 登录成功时的 `setTokens` 覆盖完成。
 */
const SWITCH_QUERY_KEY = 'switch'

/** 恢复中：沿用登录页的版式（同一张卡片、同一个品牌字标），只把表单换成状态提示 */
function RestoringSession() {
  return (
    <div className="fc-auth fc-auth--ready">
      <main className="fc-card">
        <header className="fc-mark">
          <strong>法穿</strong>
          <span className="fc-mark__meta">SI Copilot</span>
        </header>
        <LoadingBlock text="正在恢复登录态…" />
      </main>
    </div>
  )
}

export function LoginRoute() {
  const { search } = useLocation()
  const switchingUser = new URLSearchParams(search).get(SWITCH_QUERY_KEY) === '1'

  // 初始态**同步**判定：一份凭证都没有（或明确要换人登录）时直接出表单，不为一次
  // 必然失败的请求闪一层「正在恢复登录态…」。有凭证才进入异步核实。
  const [state, setState] = useState<GateState>(() =>
    !switchingUser && hasUsableSession() ? 'checking' : 'anonymous',
  )
  const target = usePostLoginPath()

  useEffect(() => {
    if (state !== 'checking') return undefined
    let cancelled = false
    void restoreSessionOnce()
      .then((result) => {
        if (!cancelled) setState(result)
      })
      .catch(() => {
        // 恢复链路意外抛错（正常情况下 session-restore 自己已兜成 anonymous，这里是最后一道）：
        // 不接住的话 state 永远停在 'checking'，用户被钉在「正在恢复登录态…」上只能手改地址
        if (!cancelled) setState('anonymous')
      })
    return () => {
      cancelled = true
    }
  }, [state])

  // 落到匿名态就把「已经进不去系统」的残留凭证清干净（过期半截 pair 不该赖在
  // localStorage 里冒充登录态）。放在 effect 而不是 render 里：渲染期不写存储。
  useEffect(() => {
    if (state === 'anonymous') discardUnusableSession()
  }, [state])

  if (state === 'checking') return <RestoringSession />
  if (state === 'restored') return <Navigate to={target} replace />
  return <LoginPage />
}
