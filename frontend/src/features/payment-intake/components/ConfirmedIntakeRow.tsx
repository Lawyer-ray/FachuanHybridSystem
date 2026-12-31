import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2, ReceiptText } from 'lucide-react'
import { toast } from 'sonner'

import { formatAmount } from '../constants'
import { ROW_BTN } from '@/components/shared/panel-styles'
import { BrowserTakeoverDialog } from '@/features/browser-takeover'
import { getContract } from '@/features/workbench'
import { openInvoiceRequest, resolveOaGuid } from '@/lib/invoice-oa-open'
import { cn } from '@/lib/utils'

/**
 * 刚认领完、还留在列表里的那一行（换成「金额 + 项目名 + 申请开票」形态）。
 *
 * ## 为什么这行要存在
 *
 * 认领完最想做的下一件事通常是**给这个项目申请开票**。如果认领后行立刻消失，
 * 用户就得绕到项目页右栏去找「申请开票」——多跳两三次，动作被打断。
 *
 * ## 为什么只留在内存里
 *
 * 这只是**本次浏览期间的临时展示**：数据来自确认时的 intake 与所选项目，
 * 存在组件 state 里，刷新页面即消失。绝不能靠数据库状态承载它——那会让
 * 「待认领」永久堆着已处理项（与待认领发票侧 `ConfirmedInvoiceRow` 同一取舍）。
 *
 * ## 为什么开票要走 `openInvoiceRequest`
 *
 * 与工作台右栏「申请开票」/「办理」抽屉共用唯一实现：
 * 调 `invoice-takeover` 建无头预填会话（有律所ID 直达，没有则按案号搜案），
 * 再在本页 `BrowserTakeoverDialog` 里远程接管。律所ID 只挂在合同上，
 * 所以按 contractId 预取合同。
 *
 * ## 边界
 *
 * **不自动提交 OA 表单、不改缓存、不标已开票**：开票成功后金额不会自己变
 * （票要律师从 OA 拿到 pdf 再上传识别），这里只报结果。
 */
/** 一行「刚认领完」的记录（纯前端内存态，刷新即弃） */
export interface ConfirmedIntakeRowData {
  intakeId: number
  contractId: number
  contractName: string
  amount: string
}

export function ConfirmedIntakeRow({ row }: { row: ConfirmedIntakeRowData }) {
  const [applying, setApplying] = useState(false)
  /** 已建好的无头预填接管会话（非空即弹 BrowserTakeoverDialog 让律师接管） */
  const [takeover, setTakeover] = useState<{ sessionId: string; url: string } | null>(null)

  /** 合同信息（律所ID / OA 链接）不在 intake 行上，按合同取一次；同合同共用缓存 */
  const oaQuery = useQuery({
    queryKey: ['invoice-intake-contract-oa', row.contractId],
    queryFn: () => getContract(row.contractId),
    staleTime: 5 * 60_000,
  })

  /** 与 `openInvoiceRequest` 内部同一条判定：契约字段优先，老数据从 OA 链接抠 */
  const oaGuid = resolveOaGuid({
    oaGuid: oaQuery.data?.law_firm_oa_guid,
    oaUrl: oaQuery.data?.law_firm_oa_url,
  })

  /**
   * 禁用原因一律写进 title，**不许静默失败**：律师点不动时要能分辨是
   * 「合同信息还没读到」还是「读取失败」。合同没有律所ID **不**禁用——
   * `openInvoiceRequest` 自带服务端兜底，与工作台「申请开票」一致。
   */
  const blockedReason = (() => {
    if (oaQuery.isError) return '项目信息读取失败，稍后重试'
    if (!oaQuery.data) return '正在读取项目信息…'
    return ''
  })()

  const readyTitle = oaGuid
    ? '由服务端无头浏览器预填 OA 开票申请页（律所ID 直达），本页远程接管核对后点保存'
    : '无律所ID：由服务端无头浏览器按案号搜案并预填（较慢）'

  const apply = async () => {
    if (applying || blockedReason) return
    setApplying(true)
    try {
      const r = await openInvoiceRequest({
        id: row.contractId,
        oaGuid: oaQuery.data?.law_firm_oa_guid ?? null,
        oaUrl: oaQuery.data?.law_firm_oa_url ?? null,
      })
      if (r.ok && r.sessionId) setTakeover({ sessionId: r.sessionId, url: r.url })
      else toast.error(r.message)
    } finally {
      setApplying(false)
    }
  }

  return (
    <div className="rounded-card border border-status-green/25 border-l-2 border-l-status-blue/60 bg-status-green-bg/40 px-2.5 py-2">
      {/* 类型标签 + 金额 + 项目名 + 已认领标记 */}
      <div className="flex items-center gap-1.5">
        <span className="flex-none rounded-tag border border-status-blue/25 bg-status-blue-bg px-1.5 py-0.5 text-micro leading-none font-semibold text-status-blue">
          收款
        </span>
        <span className="text-body leading-none font-semibold tabular-nums text-muted-foreground">
          {formatAmount(row.amount)}
        </span>
        <span className="min-w-0 flex-1 truncate text-micro text-muted-foreground" title={row.contractName}>
          {row.contractName}
        </span>
        <span className="ml-auto flex-none rounded-pill border border-status-green/30 bg-status-green-bg px-[7px] py-[1px] text-micro font-semibold text-status-green-fg">
          已认领
        </span>
      </div>

      <div className="mt-[7px] flex items-center gap-1.5">
        <button
          type="button"
          disabled={applying || blockedReason !== ''}
          onClick={() => void apply()}
          className={cn(ROW_BTN, 'font-semibold')}
          title={blockedReason || readyTitle}
          aria-label="申请开票"
        >
          {applying ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden /> : <ReceiptText className="h-3 w-3" aria-hidden />}
          申请开票
        </button>
      </div>
      {takeover && (
        <BrowserTakeoverDialog
          open={!!takeover}
          url={takeover.url}
          sessionId={takeover.sessionId}
          onClose={() => setTakeover(null)}
        />
      )}
    </div>
  )
}
