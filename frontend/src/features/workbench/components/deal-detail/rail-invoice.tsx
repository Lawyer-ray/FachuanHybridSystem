/**
 * 发票按收款分组的行级 UI：分组眉头 + 发票行 + 归属动作按钮。
 *
 * 归属按钮的显示规则（教训：曾只在一笔收款时渲染，结果页面上根本没有入口）：
 * - **未归属**的票：一定给「关联」按钮。只有一笔收款时它直接指向那一笔（不让人选，
 *   但必须能点）；多笔时才出现「关联 ¥X」的分歧。
 * - **已归属**的票：多笔收款时给「改挂」，单笔时没有别的去处不给按钮；
 *   「解除关联」始终保留，这是挂错的出口。
 */

import { useState } from 'react'
import { ExternalLink, FileText, Loader2, Trash2, Unlink } from 'lucide-react'
import { toast } from 'sonner'

import type { PaymentInvoice } from '../../api'
import type { WorkbenchDeal } from '../../types'
import { CopyInvoiceFileButton } from './PaymentInvoiceZone'
import { BrowserTakeoverDialog } from '@/features/browser-takeover'
import { openInvoiceRequest } from '@/lib/invoice-oa-open'

/**
 * 「申请开票」按钮 = admin 合同财务页那颗按钮的等价物（发票这条线的发起口）。
 *
 * 触发全在 `lib/invoice-oa-open.ts`（调 `invoice-takeover` 建无头预填会话，再在本页
 * `BrowserTakeoverDialog` 里远程接管：律师看到预填好的 OA 开票页并自己点保存），
 * 这里只管按钮态、接管弹窗与结果提示。
 * 开票成功后金额**不会自己变**：票要律师从 OA 拿到 pdf 再拖进发票区
 * （识别归档后才计入已开票），所以这里不改缓存也不刷合同。
 */
export function InvoiceApplyButton({ deal }: { deal: Pick<WorkbenchDeal, 'id' | 'oaGuid' | 'oaUrl'> }) {
  const [applying, setApplying] = useState(false)
  /** 已建好的无头预填接管会话（非空即弹 BrowserTakeoverDialog 让律师接管） */
  const [takeover, setTakeover] = useState<{ sessionId: string; url: string } | null>(null)

  const apply = async () => {
    if (applying) return
    setApplying(true)
    try {
      const r = await openInvoiceRequest(deal)
      if (r.ok && r.sessionId) {
        setTakeover({ sessionId: r.sessionId, url: r.url })
      } else {
        toast.error(r.message)
      }
    } finally {
      setApplying(false)
    }
  }

  return (
    <>
      <button
        type="button"
        title="由服务端无头浏览器预填 OA 开票申请页（普票/金额/备注），在本页远程接管核对后点保存"
        aria-label="申请开票"
        disabled={applying}
        onClick={() => void apply()}
        className="-my-1 flex items-center gap-[3px] rounded-tag px-1.5 py-0.5 text-micro font-[620] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-60"
      >
        {applying ? <Loader2 className="size-3 animate-spin" /> : <ExternalLink className="size-3" />}
        申请开票
      </button>
      {takeover && (
        <BrowserTakeoverDialog
          open={!!takeover}
          url={takeover.url}
          sessionId={takeover.sessionId}
          onClose={() => setTakeover(null)}
        />
      )}
    </>
  )
}

/** 分组眉头：票挂在哪笔收款下面（金额 + 日期），未归属的用一句话说明待处理 */
export function InvoiceGroupHead({
  count,
  amount,
  date,
  unlinked,
}: {
  count: number
  amount: string | null
  date: string | null
  unlinked: boolean
}) {
  if (unlinked) {
    return (
      <div className="mt-1 mb-[3px] flex items-baseline gap-1.5 text-micro">
        <span className="font-[620] text-status-yellow-fg">未关联收款</span>
        <span className="tabular-nums text-muted-foreground">· {count} 张待处理</span>
      </div>
    )
  }
  return (
    <div className="mt-1 mb-[3px] flex items-baseline gap-1.5 text-micro text-muted-foreground">
      <span className="font-[620]">归 · {amount ?? '—'}</span>
      {date && <span className="tabular-nums text-muted-foreground">{date}</span>}
      <span className="tabular-nums text-muted-foreground">· {count} 张</span>
    </div>
  )
}

/** 发票行：文件名 + 金额 + 归属操作 + 复制文件（微信 ⌘V 直发）+ 删除 */
export function InvoiceRow({
  inv,
  busy,
  locked = false,
  payments,
  onLink,
  onUnlink,
  onDelete,
}: {
  inv: PaymentInvoice
  /** 本行正在飞（图标转圈） */
  busy: boolean
  /** 别处正在飞：本行也得禁用——否则点了代码里直接 return，看着像按钮坏了 */
  locked?: boolean
  /** 可选目标收款（金额已格式化，直接进按钮文案/tooltip） */
  payments: Array<{ id: number; amount: string }>
  onLink: (paymentId: number) => void
  onUnlink: () => void
  onDelete: () => void
}) {
  const linked = inv.payment_id != null
  /** 删除确认就挂在行内：记录与磁盘文件一起删且不能撤销，一个图标点下去就没了 */
  const [confirming, setConfirming] = useState(false)
  /** 未归属：合同下有收款就能挂（单笔直接挂、多笔每笔一个候选）；已归属：仅多笔时可改挂 */
  const linkTargets = linked
    ? payments.length > 1
      ? payments.filter((p) => p.id !== inv.payment_id)
      : []
    : payments

  return (
    <li className="flex flex-wrap items-center gap-x-1.5 gap-y-1 border-b border-border-light py-[5px] text-meta last:border-b-0">
      <FileText className="size-3 flex-none text-muted-foreground" />
      <span className="min-w-[110px] flex-1 truncate" title={inv.display_filename}>
        {inv.display_filename}
      </span>
      <span className="flex-none whitespace-nowrap text-muted-foreground tabular-nums" title="价税合计">
        {inv.total_amount ? '¥' + inv.total_amount : '—'}
      </span>
      {linkTargets.map((p) => {
        const label = linked ? '改挂' : payments.length > 1 ? `关联 ${p.amount}` : '关联'
        const hint = `${linked ? '改挂' : '关联'}到 ${p.amount} 那笔收款`
        return (
          <button
            key={p.id}
            type="button"
            title={hint}
            aria-label={hint}
            className={
              'flex-none rounded-tag px-1.5 py-0.5 text-micro font-[620] transition-colors disabled:opacity-50 ' +
              (linked
                ? 'text-muted-foreground hover:bg-secondary hover:text-foreground'
                : 'bg-secondary text-secondary-foreground hover:bg-secondary/70')
            }
            disabled={busy || locked}
            onClick={() => onLink(p.id)}
          >
            {busy ? <Loader2 className="size-3 animate-spin" /> : label}
          </button>
        )
      })}
      {linked && (
        <button
          type="button"
          title="解除关联（发票退回未关联，重新挂到正确的收款）"
          aria-label="解除关联"
          className="flex-none rounded-tag p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-status-red-fg disabled:opacity-50"
          disabled={busy || locked}
          onClick={onUnlink}
        >
          {busy ? <Loader2 className="size-3 animate-spin" /> : <Unlink className="size-3" />}
        </button>
      )}
      <CopyInvoiceFileButton invoiceId={inv.id} filename={inv.display_filename} />
      {confirming ? (
        <span className="flex flex-none items-center gap-1">
          <span className="text-micro text-status-red-fg" title="记录与磁盘上的文件都会被删除，不能撤销">
            删除？
          </span>
          <button
            type="button"
            className="rounded-tag bg-status-red px-1.5 py-0.5 text-micro font-[620] text-white disabled:opacity-50"
            disabled={busy || locked}
            onClick={onDelete}
          >
            {busy ? <Loader2 className="size-3 animate-spin" /> : '删除'}
          </button>
          <button
            type="button"
            className="rounded-tag px-1.5 py-0.5 text-micro text-muted-foreground hover:bg-secondary disabled:opacity-50"
            disabled={busy || locked}
            onClick={() => setConfirming(false)}
          >
            取消
          </button>
        </span>
      ) : (
        <button
          type="button"
          title="删除这张发票（记录与文件都会被删除）"
          aria-label="删除这张发票"
          className="flex-none rounded-tag p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-status-red-fg disabled:opacity-50"
          disabled={busy || locked}
          onClick={() => setConfirming(true)}
        >
          <Trash2 className="size-3" />
        </button>
      )}
    </li>
  )
}
