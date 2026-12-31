import { AlertTriangle, ArrowRightLeft, Check, Info } from 'lucide-react'

import { KIND_STYLES } from '../constants'
import {
  amountText,
  candidateReason,
  hasUsableSuggestion,
  intakeHeadline,
  intakeShape,
  visibleExcludedHints,
} from '../domain'
import type { Intake } from '../types'
import { ROW_BTN } from '@/components/shared/panel-styles'
import { cn } from '@/lib/utils'

/**
 * 首页「待认领款项」里的单行。
 *
 * 侧栏很窄，所以只放最关键的四件事：**多少钱、谁付的、建议哪个项目、能不能直接确认**。
 *
 * 被排除的线索（已收齐的项目）只在**没有可信建议**时展示一行灰字，它常是解开
 * 「为什么匹配不上」的钥匙（例如"那个项目已经收满了"）。有「高度匹配」结论时
 * 一律不展示（见 `visibleExcludedHints`）：结论已经说清，再摆一串可疑候选只是噪声。
 * 多余的候选 / 排除线索在「换个项目」弹窗与项目详情里照旧可查，不是丢信息。
 */
export function IntakeRow({
  intake,
  busy,
  onConfirm,
  onChange,
  onDetail,
}: {
  intake: Intake
  busy: boolean
  /** 采纳系统建议直接确认（仅 hasUsableSuggestion 为真时可用） */
  onConfirm: () => void
  /** 打开「换个项目」弹窗 */
  onChange: () => void
  onDetail: () => void
}) {
  const shape = intakeShape(intake)
  const top = intake.candidates[0]
  const style = top ? KIND_STYLES[top.kind] : null
  const headline = intakeHeadline(intake)
  const hints = visibleExcludedHints(intake)
  // 第二道防线：只认实名命中的建议（domain.ts 的 hasUsableSuggestion 注释解释了为何 amount_only / ai_suggested 不可一键确认）
  const canConfirm = hasUsableSuggestion(intake)

  return (
    <div className="rounded-card border border-border border-l-2 border-l-status-blue/60 bg-card px-2.5 py-2 transition-colors hover:border-zinc-300">
      {/* 第一行：类型标签 + 金额 + 日期 + 判定徽标 */}
      <div className="flex items-center gap-1.5">
        <span className="flex-none rounded-tag border border-status-blue/25 bg-status-blue-bg px-1.5 py-0.5 text-micro leading-none font-semibold text-status-blue">
          收款
        </span>
        <span className="text-body leading-none font-semibold tabular-nums">{amountText(intake)}</span>
        <span className="text-micro text-muted-foreground">{intake.received_at}</span>
        {style && (
          <span
            className={cn(
              'ml-auto flex-none rounded-pill border px-[7px] py-[1px] text-micro font-semibold',
              style.chip,
            )}
          >
            {style.label}
          </span>
        )}
      </div>

      {/* 第二行：付款人（代付时带出代付方） */}
      <div className="mt-[3px] truncate text-meta text-secondary-foreground">{intake.display_payer}</div>

      {/* 第三行：结论 */}
      <div
        className={cn(
          'mt-[5px] flex items-start gap-1 text-meta leading-[1.35]',
          shape === 'amountOnly' ? 'text-status-yellow-fg' : shape === 'unmatched' ? 'text-muted-foreground' : 'text-foreground',
        )}
      >
        {shape === 'amountOnly' ? (
          <AlertTriangle className="mt-[1px] h-3 w-3 flex-none" aria-hidden />
        ) : (
          <Info className="mt-[1px] h-3 w-3 flex-none opacity-50" aria-hidden />
        )}
        <span className="min-w-0 break-words">{headline}</span>
      </div>

      {/* 候选理由（有就展示，人靠它判断"系统凭什么是这么想的"） */}
      {top && candidateReason(top) && (
        <div className="mt-[2px] truncate pl-4 text-micro text-muted-foreground">{candidateReason(top)}</div>
      )}

      {/* 被排除的线索：一句话灰字，常是理解"为什么没匹配上"的关键 */}
      {hints.length > 0 && (
        <div className="mt-[4px] rounded-ctl bg-secondary/60 px-1.5 py-[3px] text-micro text-muted-foreground">
          {hints.map((h) => (
            <div key={h.contract_id} className="truncate" title={`${h.contract_name}｜${h.note}`}>
              ⓘ {h.contract_name}：{h.note}
            </div>
          ))}
        </div>
      )}

      {/* 动作行 */}
      <div className="mt-[7px] flex items-center gap-1.5">
        <button
          type="button"
          disabled={busy || !canConfirm}
          onClick={onConfirm}
          className={cn(ROW_BTN, 'font-semibold')}
          title={canConfirm ? '采纳系统建议，写入该项目的收款记录' : '系统未给出可信建议，请选「换个项目」'}
        >
          <Check className="h-3 w-3" aria-hidden />
          确认
        </button>
        <button type="button" disabled={busy} onClick={onChange} className={ROW_BTN}>
          <ArrowRightLeft className="h-3 w-3" aria-hidden />
          换个项目
        </button>
        <button
          type="button"
          onClick={onDetail}
          className="ml-auto rounded-ctl px-1 py-[2px] text-micro text-muted-foreground transition-colors hover:text-foreground"
        >
          详情
        </button>
      </div>
    </div>
  )
}
