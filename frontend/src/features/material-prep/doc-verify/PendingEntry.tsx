import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, ShieldAlert } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

import { listPending } from './api'
import { PendingRuns } from './PendingRuns'

/**
 * 材料准备页顶部的**全局**待核对入口。
 *
 * ## 为什么要有它
 *
 * 检出红线后，结论只躺在「归案 → 选中既有案件」那个弹窗里——律师不去归案就永远
 * 看不到。这一处把「还有多少回传件等着裁决」搬到律师每天都会经过的页面上。
 *
 * ## 为什么常驻、而不是只在有货时才出现
 *
 * 只在有货时出现，等于律师永远不知道该不该找它；常驻（0 时是灰的正常态）让他
 * 形成「这里会告诉我有没有事」的预期。0 时不可点，避免点开一个空弹窗。
 *
 * ## 为什么不再独占一行
 *
 * 常驻的理由成立，但不必用「一整行」来买：它只有 28px 高、内容右对齐，夹在页签
 * 行与主卡片之间时，等于凭空多出一条空白带，把本来一体的一屏切成两段——而它 0 时
 * 既不可点、也无信息量。现在它是页签行右侧动作区里的一个 chip（客户端链接左边），
 * 「一直看得见」没变，但不再拿走一整行的竖向空间。
 *
 * 本组件仍然自己取数、自己开弹窗：它跨案件、不归任何页面状态管，改成受控组件
 * 只会把 queryKey 和打开态一路往上抛。换成「只渲染节点」的是位置，不是职责。
 *
 * ## 为什么数据取 `listPending()` 而不是按案查
 *
 * 这一层不知道（也不该知道）当前在办哪个案子；后端按可见性收窄，前端只负责显示。
 */
export function PendingEntry() {
  const [open, setOpen] = useState(false)
  const [searchParams] = useSearchParams()
  const demoOpenedRef = useRef(false)
  const { data } = useQuery({
    queryKey: ['doc-verify-pending-entry'],
    queryFn: ({ signal }) => listPending(50, signal),
    // 后台切回来时刷新一次即可：这是「有没有事」的提示，不需要秒级轮询
    refetchOnWindowFocus: true,
  })
  const count = data?.length ?? 0

  // 演示模式带 `?demoOpenVerify=1` 时自动展开真实「回传件待核对」弹窗
  useEffect(() => {
    if (demoOpenedRef.current) return
    if (searchParams.get('demoOpenVerify') === '1' && count > 0) {
      demoOpenedRef.current = true
      setOpen(true)
    }
  }, [count, searchParams])

  return (
    <>
      {/* h-8 与同一行里的 Button size="sm" 齐平：它现在是动作区的一员，
          不是夹在两条横条之间的独立横条。 */}
      <button
        type="button"
        data-testid="pending-entry"
        onClick={() => count > 0 && setOpen(true)}
        disabled={count === 0}
        aria-label={count > 0 ? `回传件待核对 ${count} 份` : '没有待核对的回传件'}
        className={cn(
          'flex h-8 flex-none items-center gap-1.5 rounded-full border px-3 text-[12px] transition-colors',
          count > 0
            ? 'border-status-red/30 bg-status-red-bg font-medium text-status-red hover:bg-status-red-bg/70'
            : 'cursor-default border-border text-muted-foreground',
        )}
      >
        <ShieldAlert className="h-3.5 w-3.5" aria-hidden />
        回传件待核对
        <span className="tabular-nums">{count}</span>
        {count > 0 && <ChevronRight className="h-3.5 w-3.5" aria-hidden data-testid="pending-entry-chevron" />}
      </button>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[80vh] overflow-y-auto sm:max-w-2xl">
          <DialogTitle>回传件待核对</DialogTitle>
          <DialogDescription>
            客户回传件与出站基线不一致、或无法核对的那些件。采纳/退回都会留痕。
          </DialogDescription>
          <div className="mt-3">
            <PendingRuns />
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
