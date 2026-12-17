/**
 * 律所 OA 扫码登录的**会话状态机**：拉起 → 轮询 → 成功 / 失败 → 重来。
 *
 * 为什么单独抽一个 hook：这段协议（POST 拉起 + 2.5 秒轮询 + 成功后回调重查）现在有
 * 三个地方要用——新建项目对话框的右侧栏、项目编辑页、独立弹窗。谁再抄一遍，就会有人
 * 只改了其中一份（比如加了 `restart`，另一份还在用裸 `start`）而界面上看不出差别。
 * 只收敛**逻辑**，长什么样交给调用方：`OaLoginPanel` 是就地渲染的卡片，
 * `OaLoginDialog` 是独立弹窗，两者共用这一份。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { errMessage } from '@/lib/errors'
import { getOaLoginStatus, qrDataUrl, startOaLogin, type OaLoginStatus } from '@/lib/oa-login'

/** 扫码是人工动作（后端最多等 180 秒），请求挂三分钟必然被网关掐掉，所以轮询而不是长连接 */
const POLL_MS = 2500

/**
 * 连续这么久还没拿到二维码 = 这次会话多半卡住了。
 * 实测真实链路要 ~20 秒（起浏览器 + 点同意 + 等 canvas），留一倍余量再催。
 */
const STUCK_MS = 45_000

export type OaLoginState = OaLoginStatus['state']

export interface OaLoginSession {
  /** 后端状态原文（`qrDataUrl` 要它） */
  status: OaLoginStatus | null
  state: OaLoginState
  /** 给人看的一句话：错误 / 后端 message / 默认「正在打开…」 */
  message: string
  /** 二维码 data URL；还没截到帧时是 null */
  qr: string | null
  /** 一直没出二维码（不是失败，是不动了）——给一个「重新打开」的出口 */
  stuck: boolean
  restarting: boolean
  /** 放弃当前会话重来（后端的 `restart=true`） */
  restart: () => Promise<void>
}

export function useOaLoginSession({
  open,
  onSuccess,
  openingMessage = '正在打开 OA 登录窗口…',
}: {
  /** false 就完全停手（关掉面板 = 停止轮询；后端浏览器窗口不跟着关，律师可能正在扫） */
  open: boolean
  /** 登录成功：调用方在这里重查刚失败的那次利冲 */
  onSuccess: () => void
  openingMessage?: string
}): OaLoginSession {
  const [status, setStatus] = useState<OaLoginStatus | null>(null)
  const [error, setError] = useState('')
  const [restarting, setRestarting] = useState(false)
  const [stuck, setStuck] = useState(false)
  // 每次重来 bump 一次：让下面那个 effect 重新「拉起 + 轮询」，
  // 而不是留着一个已经 return 掉的定时器（失败后按钮点了没反应）
  const [epoch, setEpoch] = useState(0)

  // 成功回调放进 ref：轮询 effect 只依赖 `open`/`epoch`，不该因为父组件重渲染
  // （回调是新函数）就重启一次会话。render 里写 ref 会触发 react-hooks 的
  // 「Cannot access refs during render」，所以放 effect 里同步。
  const successRef = useRef(onSuccess)
  useEffect(() => {
    successRef.current = onSuccess
  }, [onSuccess])

  useEffect(() => {
    if (!open) return
    let cancelled = false
    let timer: number | undefined

    const poll = async () => {
      let next: OaLoginStatus
      try {
        next = await getOaLoginStatus()
      } catch (e) {
        if (cancelled) return
        setError(errMessage(e, '查不到登录状态'))
        // 瞬时网络错误不能让轮询永久停摆：下一拍继续查，error 在成功后清掉
        timer = window.setTimeout(() => void poll(), POLL_MS)
        return
      }
      if (cancelled) return
      setStatus(next)
      setError('')
      if (next.state === 'success') {
        // 回调放在 try 之外：onSuccess 自身抛错不能被当成「查不到登录状态」
        successRef.current()
        return
      }
      if (next.state === 'failed') return
      timer = window.setTimeout(() => void poll(), POLL_MS)
    }

    void (async () => {
      let started: OaLoginStatus
      try {
        started = await startOaLogin()
      } catch (e) {
        if (!cancelled) setError(errMessage(e, '没能拉起 OA 登录窗口'))
        return
      }
      if (cancelled) return
      setStatus(started)
      setError('')
      if (started.state === 'success') {
        // 回调放在 try 之外：onSuccess 自身抛错不能被当成「没能拉起 OA 登录窗口」
        successRef.current()
        return
      }
      timer = window.setTimeout(() => void poll(), POLL_MS)
    })()

    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [open, epoch])

  const qr = qrDataUrl(status)
  const state = error ? 'failed' : (status?.state ?? 'running')

  useEffect(() => {
    if (!open || qr || state !== 'running') {
      setStuck(false)
      return
    }
    const timer = window.setTimeout(() => setStuck(true), STUCK_MS)
    return () => window.clearTimeout(timer)
  }, [open, qr, state])

  const restart = useCallback(async () => {
    setRestarting(true)
    setError('')
    setStuck(false)
    let next: OaLoginStatus | null = null
    try {
      // 必须带 `restart`：只发裸 POST，卡死的那个会话线程还活着，后端会原样把旧状态返回来
      next = await startOaLogin({ restart: true })
    } catch (e) {
      setError(errMessage(e, '没能重新拉起登录窗口'))
    } finally {
      setRestarting(false)
    }
    if (!next) return
    setStatus(next)
    setError('')
    if (next.state === 'success') {
      // 与初次 start / poll 的 success 分支一致：必须回调调用方重查利冲
      successRef.current()
      return
    }
    setEpoch((n) => n + 1)
  }, [])

  return {
    status,
    state,
    message: error || status?.message || openingMessage,
    qr,
    stuck,
    restarting,
    restart,
  }
}
