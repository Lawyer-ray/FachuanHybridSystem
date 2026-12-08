import { Dialog, DialogContent } from '@/components/ui/dialog'

import { OaLoginPanel } from './OaLoginPanel'

/**
 * 「去登录律所 OA」——**独立弹窗**形态，只给「当前页面没有别的对话框」的场景用
 * （如项目编辑页）。新建项目那种「本来就在一个对话框里」的场景必须用 `OaLoginPanel`
 * 就地放到右栏：扫码窗叠在新建项目窗上时，律师看到两层浮层、关掉哪层都像丢了东西。
 *
 * ═══ 为什么非要有个登录入口 ═══
 * 后端只能告诉界面「OA 登录态已失效」，而律师对这个结论**没有可执行动作**：
 * 不知道去哪儿登、登完要不要回来重查。这块面板就是那个动作：拉起后端的无头浏览器 →
 * 企业微信扫码 → cookie 落盘 → 这里轮询到 success 后自动重查利冲。
 *
 * 扫码协议（拉起 / 轮询 / 重来）在 `use-oa-login-session`，与就地渲染的面板共用。
 */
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
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-[460px]">
        <OaLoginPanel open={open} onSuccess={onSuccess} onDismiss={onClose} variant="dialog" />
      </DialogContent>
    </Dialog>
  )
}
