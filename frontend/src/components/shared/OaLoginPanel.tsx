/**
 * 「登录律所 OA」块 —— **就地渲染**，不再另开一个叠在新建项目上面的弹窗。
 *
 * ═══ 为什么不能是第二个弹窗 ═══
 * 触发场景永远发生在**另一个对话框里**（新建项目 / 编辑项目）：利冲没查成 → 浮出扫码窗。
 * 两层弹窗叠在一起时，律师看到的是「新建项目」被压暗、扫码窗浮在中间，关掉哪一层都像
 * 丢了东西；而且二维码本来只需要占屏幕一列，完全可以在同一个窗口里放到右边。
 *
 * 所以这里是**纯内容块**：调用方决定放哪（新建项目对话框右栏 = `variant="inline"`；
 * 独立弹窗 = `variant="dialog"`，由 `OaLoginDialog` 套 Dialog 外壳）。
 * 扫码协议只有一份，在 `use-oa-login-session`。
 *
 * ═══ 三条不糊弄 ═══
 * 1. 二维码是后端**截帧**推来的（无头浏览器），必须真的渲染出来——桌面上已经没有窗口可找；
 * 2. 状态用图标 + 人话，成功调 `onSuccess`（由调用方重查利冲），失败不假装成功；
 * 3. 一直没出二维码（不是 failed，是不动了）也给「重新打开登录窗口」，别让人干等。
 */

import { CheckCircle2, Loader2, RefreshCw, ScanLine, XCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

import { useOaLoginSession } from './use-oa-login-session'

const DESCRIPTION = '利冲预查用的是你本人的 OA 登录态。用企业微信扫下面的码，扫完自动登录并重查。'

export function OaLoginPanel({
  open,
  onSuccess,
  variant = 'inline',
  className,
}: {
  open: boolean
  /** 登录成功：调用方在这里重查刚失败的那次利冲 */
  onSuccess: () => void
  /** `inline`：嵌在别的对话框/抽屉里的一列；`dialog`：自己就是弹窗的内容 */
  variant?: 'inline' | 'dialog'
  className?: string
}) {
  const session = useOaLoginSession({ open, onSuccess })
  const inDialog = variant === 'dialog'
  // 后端 `idle` = 这个进程上根本没有登录会话（多 worker / 后端重启后 GET 落到别的进程），
  // 它不是「正在加载」：不能一直转圈干等，必须立刻给出「重新打开登录窗口」这个出口
  const idle = session.state === 'idle'
  // 等待扫码时二维码下面已有「企业微信 › 扫一扫」，不再复述一遍后端的状态文案；
  // 只在失败 / 成功这类需要说明结果的时候露出状态条
  const showStatus = session.state === 'failed' || session.state === 'success'

  const statusIcon =
    session.state === 'success' ? (
      <CheckCircle2 className="size-4 flex-none text-status-green-fg" />
    ) : (
      <XCircle className="size-4 flex-none text-status-red-fg" />
    )

  const retryButton = (session.state === 'failed' || idle || session.stuck) && (
    <Button
      type="button"
      variant="outline"
      size={inDialog ? 'default' : 'sm'}
      onClick={() => void session.restart()}
      disabled={session.restarting}
    >
      <RefreshCw className={cn('size-3.5', session.restarting && 'animate-spin')} />
      重新打开登录窗口
    </Button>
  )

  return (
    <div
      className={cn(
        inDialog
          ? 'flex flex-col gap-4'
          : 'flex flex-col gap-3 rounded-card border border-border bg-card p-3.5',
        className,
      )}
    >
      {inDialog ? (
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <ScanLine className="size-4" />
            登录律所 OA
          </DialogTitle>
          <DialogDescription>{DESCRIPTION}</DialogDescription>
        </DialogHeader>
      ) : (
        <div className="flex flex-col gap-1">
          <span className="flex items-center gap-2 text-small font-[600] text-secondary-foreground">
            <ScanLine className="size-4 text-muted-foreground" aria-hidden />
            登录律所 OA
          </span>
          <p className="text-meta leading-[1.6] text-muted-foreground">{DESCRIPTION}</p>
        </div>
      )}

      {/* 二维码就地铺开：律师在网页上扫，不用去桌面找窗口 */}
      <div className="flex flex-col items-center gap-2">
        {session.qr ? (
          <img
            src={session.qr}
            alt="律所 OA 登录二维码"
            className="size-[220px] rounded-panel border border-border bg-white object-contain p-1.5"
          />
        ) : (
          <div className="grid size-[220px] place-items-center rounded-panel border border-dashed border-border bg-secondary/40">
            {session.state === 'success' ? (
              <CheckCircle2 className="size-6 text-status-green-fg" aria-hidden />
            ) : session.state === 'failed' ? (
              <XCircle className="size-6 text-status-red-fg" aria-hidden />
            ) : idle ? (
              <ScanLine className="size-6 text-muted-foreground" aria-hidden />
            ) : (
              <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />
            )}
          </div>
        )}
        <p className="text-meta text-muted-foreground">企业微信 › 扫一扫</p>
        {/* 扫码的三个跃迁此前只靠颜色 + 图标表达（读屏全程静默）：running 态的播报区挂在这里 */}
        {session.state === 'running' && (
          <p role="status" aria-live="polite" className="sr-only">
            {session.qr ? '二维码已就绪，请用企业微信扫一扫' : '正在打开 OA 登录窗口…'}
          </p>
        )}
      </div>

      {showStatus && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-start gap-2 rounded-card border border-border-light bg-secondary/40 px-3 py-2.5"
        >
          <span className="mt-0.5 flex-none">{statusIcon}</span>
          <p className="min-w-0 text-small leading-[1.6] text-secondary-foreground">{session.message}</p>
        </div>
      )}

      {session.state === 'failed' && (
        <p className="text-meta leading-[1.6] text-muted-foreground">
          没扫成不影响其它操作；需要在 OA 里查利冲时，再点一次「重新打开登录窗口」即可。
        </p>
      )}
      {idle && (
        <p className="text-meta leading-[1.6] text-muted-foreground">
          没拿到 OA 登录会话（多半是上一次的登录窗口已经关掉）。点「重新打开登录窗口」重来一次。
        </p>
      )}
      {session.stuck && session.state === 'running' && (
        <p className="text-meta leading-[1.6] text-muted-foreground">
          二维码一直没出来，多半是这次会话卡住了。点「重新打开登录窗口」重来一次。
        </p>
      )}

      {retryButton &&
        (inDialog ? (
          <DialogFooter>{retryButton}</DialogFooter>
        ) : (
          <div className="flex flex-wrap items-center justify-end gap-2">{retryButton}</div>
        ))}
    </div>
  )
}
