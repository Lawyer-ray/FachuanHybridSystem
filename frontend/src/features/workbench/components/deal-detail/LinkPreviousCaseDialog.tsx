import { useEffect, useMemo, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { errMessage } from '@/lib/errors'

import { setPreviousCase } from '../../api'
import type { DealCase } from '../../types'
import { wouldCycle } from './detail-domain'

/**
 * 补录 / 修正案件的「前序案件」。
 *
 * 为什么需要这个弹窗：新建下一程序案件时只在**来源唯一**时自动接血缘（见
 * `nextCaseSource`），而真实数据里大多是多条平行程序线——两个被告各走一审+执行、
 * 系列案十几个案子。那种情况页面故意**留空**（不猜），留空之后总得有个地方能补，
 * 否则顶部的「多条程序线」就永远画不回来。
 *
 * 三条硬规则（前两条是给律师看得见的约束，第三条是兜底）：
 * - 只能选**本委托**下的案件（后端跨委托会 400：`PREVIOUS_CASE_OTHER_CONTRACT`）；
 * - 不能选自己和自己的下游（成环，后端 `PREVIOUS_CASE_CYCLE`）——这里直接不列出来，
 *   比让人选完再报错好；
 * - 「不关联」= 显式发 `null`，真的清空（后端 `exclude_unset`：不传才是不动）。
 */
export function LinkPreviousCaseDialog({
  open,
  current,
  cases,
  onClose,
  onSaved,
}: {
  open: boolean
  /** 正在补血缘的案件；null = 没选中（弹窗关闭态） */
  current: DealCase | null
  /** 本委托下的全部案件（候选来源，顺序由页面按程序序给） */
  cases: DealCase[]
  onClose: () => void
  /** 保存成功：页面重新取合同+案件，顶部的形态会跟着从「多条线」变成「一条线」 */
  onSaved: () => void
}) {
  const [picked, setPicked] = useState<number | null>(current?.prev ?? null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 弹窗由父级常驻挂载、只在 current 之间切换：不随 current?.id 重置的话，
  // picked 会停在首个案件的 prev，打开下一个案件时会把旧选中值发出去（误清空 / 串案），
  // error / busy 也会跨案件残留
  useEffect(() => {
    setPicked(current?.prev ?? null)
    setBusy(false)
    setError(null)
  }, [current?.id, current?.prev])

  /**
   * 候选：排除自己、排除自己的下游（会成环）。本委托以外的案件根本不在这份列表里
   * （页面只传本委托的案件）。顺序沿用传入的程序序，读起来就是「一审 → 二审 → 执行」。
   */
  const candidates = useMemo(() => {
    if (!current) return []
    return cases.filter((c) => c.id !== current.id && !wouldCycle(cases, current.id, c.id))
  }, [cases, current])

  if (!current) return null

  const changed = (current.prev ?? null) !== picked

  async function submit() {
    if (!current || busy || !changed) return
    setBusy(true)
    setError(null)
    try {
      await setPreviousCase(current.id, picked)
      toast.success(picked == null ? '已解除前序案件' : '已关联前序案件')
      onSaved()
      onClose()
    } catch (e) {
      // 后端在这里会给「前序案件会形成环 / 属于其他项目」这类具体话，原样展示
      setError(errMessage(e, '关联失败，请重试'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && !busy && onClose()}>
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle>关联前序案件</DialogTitle>
          <DialogDescription>
            把「{current.proc}·{current.name}」接到它前面那一程的案件上。关联后顶部程序线会把两者画成同一条，
            不再算两条互不相干的线。
          </DialogDescription>
        </DialogHeader>

        <div className="max-h-[calc(var(--app-vh)*46)] overflow-y-auto rounded-card border border-border-light">
          <button
            type="button"
            onClick={() => setPicked(null)}
            className={
              'flex w-full items-center gap-2 px-3 py-2 text-left text-body transition-colors hover:bg-secondary ' +
              (picked == null ? 'bg-secondary font-[620]' : '')
            }
          >
            <Radio on={picked == null} />
            不关联（独立的一条程序线）
          </button>
          {candidates.map((c) => (
            <button
              key={c.id}
              type="button"
              onClick={() => setPicked(c.id)}
              className={
                'flex w-full items-center gap-2 border-t border-border-light px-3 py-2 text-left transition-colors hover:bg-secondary ' +
                (picked === c.id ? 'bg-secondary' : '')
              }
            >
              <Radio on={picked === c.id} />
              <span className="flex-none text-meta font-[620] text-secondary-foreground">{c.proc}</span>
              <span className="min-w-0 flex-1 truncate text-body" title={c.name}>
                {c.name}
              </span>
              <span className="flex-none text-meta text-muted-foreground">{c.from || ''}</span>
            </button>
          ))}
          {candidates.length === 0 && (
            <div className="border-t border-border-light px-3 py-3 text-small text-muted-foreground">
              本委托下没有可以当它前序的案件（自己与自己的下游不能选）。
            </div>
          )}
        </div>

        {error && <p className="text-small text-status-red-fg">{error}</p>}

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button onClick={() => void submit()} disabled={busy || !changed}>
            {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" />}
            保存
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** 单选小圆点（原生 radio 在这套列表里对齐不好，且要整行可点） */
function Radio({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden
      className={
        'relative size-[13px] flex-none rounded-full border transition-colors ' +
        (on ? 'border-foreground' : 'border-border')
      }
    >
      {on && <span className="absolute inset-[3px] rounded-full bg-foreground" />}
    </span>
  )
}
