import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, Loader2, ScanLine, XCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { errMessage } from '@/lib/errors'

import { getOaLoginStatus, qrDataUrl, startOaLogin, type OaLoginStatus } from '@/lib/oa-login'

/**
 * 「去登录律所 OA」——利冲没查成且原因是登录态失效时自动弹出。
 *
 * ═══ 为什么非要弹这个窗 ═══
 * 后端只能告诉界面「OA 登录态已失效」，而律师对这个结论**没有可执行动作**：
 * 不知道去哪儿登、登完要不要回来重查。这个弹窗就是那个动作：点一下拉起后端的有头
 * 浏览器 → 企业微信扫码 → cookie 落盘 → 这里轮询到 success 后自动重查利冲。
 *
 * ═══ 轮询而不是等一个长连接 ═══
 * 扫码是人工动作（后端最多等 180 秒），请求挂三个分钟必然被网关/浏览器掐掉。
 * 打开时 POST 一次拉起窗口，之后每 2.5 秒 GET 一次状态；关掉弹窗立即停止轮询
 * （浏览器窗口不会跟着关——用户可能正在扫）。
 */
const POLL_MS = 2500

export function OaLoginDialog({
  open,
  onClose,
  onSuccess,
}: {
  open: boolean
  onClose: () => void
  /** 登录成功：调用方在这里重查刚失败的那次利冲 */
  onSuccess: () => void
}) {
  const [status, setStatus] = useState<OaLoginStatus | null>(null)
  const [error, setError] = useState('')
  const successRef = useRef(onSuccess)
  // 成功回调放进 ref：轮询 effect 只依赖 `open`，不该因为父组件重渲染（回调是新函数）
  // 就重启一次会话。在 render 里写 ref 会触发 react-hooks 的「Cannot access refs during
  // render」，所以放 effect 里同步。
  useEffect(() => {
    successRef.current = onSuccess
  }, [onSuccess])

  useEffect(() => {
    if (!open) return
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
      } catch (e) {
        if (cancelled) return
        setError(errMessage(e, '查不到登录状态'))
        return
      }
      timer = window.setTimeout(() => void poll(), POLL_MS)
    }

    void (async () => {
      try {
        const started = await startOaLogin()
        if (cancelled) return
        setStatus(started)
        if (started.state === 'success') {
          successRef.current()
          return
        }
        timer = window.setTimeout(() => void poll(), POLL_MS)
      } catch (e) {
        if (!cancelled) setError(errMessage(e, '没能拉起 OA 登录窗口'))
      }
    })()

    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [open])

  const state = status?.state ?? (error ? 'failed' : 'running')
  // 二维码由后端截帧推过来（无头浏览器），这里直接渲染 —— 律师不必去桌面找窗口
  const qr = qrDataUrl(status)
  const message =
    error ||
    status?.message ||
    '正在打开 OA 登录窗口…'

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-[460px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <ScanLine className="size-4" />
            登录律所 OA
          </DialogTitle>
          <DialogDescription>
            利冲预查用的是你本人的 OA 登录态。用企业微信扫下面的码，扫完自动登录并重查。
          </DialogDescription>
        </DialogHeader>

        {state === 'running' && qr ? (
          <div className="flex flex-col items-center gap-2">
            <img
              src={qr}
              alt="律所 OA 登录二维码"
              className="size-[220px] rounded-panel border border-border bg-white object-contain p-1.5"
            />
            <p className="text-meta text-muted-foreground">企业微信 › 扫一扫</p>
          </div>
        ) : null}

        <div className="flex items-start gap-2 rounded-card border border-border-light bg-secondary/40 px-3 py-2.5">
          <span className="mt-0.5 flex-none">
            {state === 'success' ? (
              <CheckCircle2 className="size-4 text-status-green-fg" />
            ) : state === 'failed' ? (
              <XCircle className="size-4 text-status-red-fg" />
            ) : (
              <Loader2 className="size-4 animate-spin text-muted-foreground" />
            )}
          </span>
          <p className="min-w-0 text-small leading-[1.6] text-secondary-foreground">{message}</p>
        </div>

        {state === 'failed' && (
          <p className="text-meta leading-[1.6] text-muted-foreground">
            没扫成不影响其它操作；需要在 OA 里查利冲时，再点一次「重新打开登录窗口」即可。
          </p>
        )}

        <DialogFooter>
          {state === 'failed' && (
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setError('')
                setStatus(null)
                void startOaLogin().catch((e) => setError(errMessage(e, '没能重新拉起登录窗口')))
              }}
            >
              重新打开登录窗口
            </Button>
          )}
          <Button type="button" onClick={onClose}>
            {state === 'success' ? '知道了' : '先不管'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
