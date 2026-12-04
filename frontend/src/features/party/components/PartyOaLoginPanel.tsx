/**
 * 利冲抽屉里的「扫码登录 OA」块 —— **就地扫码**，不再另开一个弹窗。
 *
 * 为什么放进抽屉：利冲结论和「去登录」是同一个动作的两半。弹窗叠抽屉时，
 * 律师要关掉一层才能看见另一层，而且登完还得再找回来；就地渲染后，二维码、
 * 状态、刷新、自动重查都在同一块地方。
 *
 * 与 `components/shared/OaLoginDialog`（项目侧用的弹窗）共用 `@/lib/oa-login`
 * 的同一组端点，不重复实现协议。
 */

import { useEffect, useRef, useState } from 'react'
import { Loader2, RefreshCw, ScanLine } from 'lucide-react'

import { cn } from '@/lib/utils'
import {
  getOaLoginStatus,
  qrDataUrl,
  startOaLogin,
  type OaLoginStatus,
} from '@/lib/oa-login'

const POLL_MS = 2500

export function PartyOaLoginPanel({ onSuccess }: { onSuccess: () => void }) {
  const [status, setStatus] = useState<OaLoginStatus | null>(null)
  const [error, setError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [restarting, setRestarting] = useState(false)
  // 连续 15 秒没拿到二维码 = 这次会话卡住了，给一个「重新打开登录」的出口
  const [stuck, setStuck] = useState(false)
  const successRef = useRef(onSuccess)
  useEffect(() => {
    successRef.current = onSuccess
  }, [onSuccess])

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    const poll = async () => {
      try {
        const next = await getOaLoginStatus()
        if (cancelled) return
        setStatus(next)
        if (next.state === 'success') {
          successRef.current()
          return
        }
        if (next.state === 'failed') return
      } catch {
        if (!cancelled) setError('查不到登录状态，稍后自动重试')
      }
      timer = window.setTimeout(() => void poll(), POLL_MS)
    }
    void (async () => {
      try {
        const started = await startOaLogin()
        if (cancelled) return
        setStatus(started)
        timer = window.setTimeout(() => void poll(), POLL_MS)
      } catch {
        if (!cancelled) setError('没能拉起 OA 登录，请稍后重试')
      }
    })()
    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [])

  const state = status?.state ?? 'running'
  const qr = qrDataUrl(status)

  useEffect(() => {
    if (qr || state !== 'running') {
      setStuck(false)
      return
    }
    // 实测真实链路要 ~20 秒（起浏览器 + 点同意 + 等 canvas），给到 45 秒再提示重来
    const timer = window.setTimeout(() => setStuck(true), 45_000)
    return () => window.clearTimeout(timer)
  }, [qr, state])
  const message = error || status?.message || '正在打开登录页…'

  const refreshQr = async () => {
    setRefreshing(true)
    try {
      setStatus(await startOaLogin({ refresh: true }))
    } catch {
      setError('刷新二维码失败，请重新打开登录')
    } finally {
      setRefreshing(false)
    }
  }

  const restart = async () => {
    setRestarting(true)
    try {
      setStatus(await startOaLogin({ restart: true }))
      setStuck(false)
    } catch {
      setError('重新打开登录失败，请稍后重试')
    } finally {
      setRestarting(false)
    }
  }

  return (
    <section className="rounded-[10px] border border-border bg-card">
      <header className="flex items-center gap-2 border-b border-border-light px-3.5 py-2.5">
        <ScanLine className="size-3.5 text-muted-foreground" aria-hidden />
        <span className="text-[12.5px] font-[600]">登录律所 OA</span>
        <span className="ml-auto text-[11px] text-muted-foreground">扫完自动登录并重查</span>
      </header>

      <div className="flex flex-wrap items-start gap-4 px-3.5 py-3.5">
        <div className="flex-none">
          {qr ? (
            <img
              src={qr}
              alt="律所 OA 登录二维码"
              className="size-[176px] rounded-lg border border-border bg-white object-contain p-1.5"
            />
          ) : (
            <div className="grid size-[176px] place-items-center rounded-lg border border-dashed border-border bg-secondary/40">
              <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden />
            </div>
          )}
        </div>

        <div className="min-w-0 flex-1">
          <p className="text-[12.5px] leading-[1.7] text-secondary-foreground">
            用<b>企业微信</b>扫左边的码。二维码不会自己失效；看不清就点「刷新二维码」。
          </p>
          <div className="mt-2 flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <Loader2 className={cn('size-3', state === 'running' && 'animate-spin')} aria-hidden />
            <span className="min-w-0 truncate" title={message}>
              {message}
            </span>
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void refreshQr()}
              disabled={refreshing}
              className="inline-flex h-7 items-center gap-1.5 rounded-[7px] border border-border bg-card px-2.5 text-[11.5px] text-secondary-foreground transition-colors hover:bg-secondary disabled:opacity-50"
            >
              <RefreshCw className={cn('size-3', refreshing && 'animate-spin')} aria-hidden />
              刷新二维码
            </button>
            {stuck ? (
              <button
                type="button"
                onClick={() => void restart()}
                disabled={restarting}
                className="inline-flex h-7 items-center gap-1.5 rounded-[7px] border border-border bg-card px-2.5 text-[11.5px] text-secondary-foreground transition-colors hover:bg-secondary disabled:opacity-50"
              >
                <RefreshCw className={cn('size-3', restarting && 'animate-spin')} aria-hidden />
                重新打开登录
              </button>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  )
}
