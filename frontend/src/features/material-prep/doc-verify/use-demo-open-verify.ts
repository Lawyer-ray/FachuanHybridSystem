import { useEffect } from 'react'
import { useSearchParams } from 'react-router'

import { isDemoStack } from '@/features/demo'

/**
 * 演示第 ⑥ 幕「回传验真」的直达参数：`/material-prep?demoOpenVerify=1`。
 *
 * 首页机器人卡那条汇报的第一项、演示控制台 ⑥ 的按钮、放映单都指向这个地址
 * （汇报行由 `backend/apps/contracts/management/commands/seed_demo_match.py` 写死在
 * 后端，前端只负责认这个参数）。改名或改语义时那几处要一起改。
 */
export const DEMO_OPEN_VERIFY_PARAM = 'demoOpenVerify'

/**
 * `?demoOpenVerify=1` → 进页面就把「回传件待核对」弹窗打开，并把这个参数从 URL 摘掉。
 *
 * 为什么要有它：这条链接以前落到收件箱就不管了，红标还得律师自己去点一下；而汇报里
 * 写的是「打开回传件待核对」，点进去什么都不弹等于那句汇报是假的。
 *
 * 四条刻意的边界：
 * 1. **只在演示栈生效**（`isDemoStack()`）：正常办案路径上带一个陌生参数不该自动弹窗。
 *    非演示栈既不弹、也不改 URL，行为一格不动。
 * 2. **有货才弹**：`pendingCount` 还是 0（取数未落 / 确实没有待裁决件）时不弹、也**不摘**
 *    参数——与入口「0 份不可点、点开不是空清单」同一条口径（见 PendingEntry.tsx 与它的
 *    测试）。数据晚到时 effect 会重跑；摘早了就再也不会弹。
 * 3. **摘参数用 replace**：弹窗已经开着，URL 上再留着 `?demoOpenVerify=1` 只会让刷新又弹
 *    一次（与 inbox 的 `?message=` 深链接同一手法，见 inbox/hooks/use-deep-link-message.ts）。
 * 4. **只删这一个键**：`stage` 等其它参数原样保留——stage 是页面状态而不是临时筛选
 *    （见 hooks/use-desk-route-sync.ts 的注释）。
 *
 * 为什么走 `useSearchParams` 而不是像 demoAnchor 那样读 `window.location.search`：
 * demoAnchor 只读不写；这里要**写回** URL，只有走 react-router 才能让其它读 search 的
 * 组件（`useDeskFilters` 的 stage）看到同一份真值。`window.history.replaceState` 不通知
 * router，下一次 navigate 会按 router 里的旧 search 把参数写回来。
 *
 * 幂等：摘掉参数后 `requested` 变 false，effect 重跑即空转；用户手动关掉弹窗后
 * 列表刷新（`refetchOnWindowFocus`）也不会再弹。
 */
export function useDemoOpenVerify(pendingCount: number, setOpen: (open: boolean) => void): void {
  const [params, setParams] = useSearchParams()
  const requested = params.get(DEMO_OPEN_VERIFY_PARAM) === '1'

  useEffect(() => {
    if (!requested || !isDemoStack() || pendingCount <= 0) return
    setOpen(true)
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        next.delete(DEMO_OPEN_VERIFY_PARAM)
        return next
      },
      { replace: true },
    )
  }, [requested, pendingCount, setOpen, setParams])
}
