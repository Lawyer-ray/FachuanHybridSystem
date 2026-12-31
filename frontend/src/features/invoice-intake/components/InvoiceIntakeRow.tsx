import { ArrowRightLeft, Check, Info } from 'lucide-react'

import { MATCH_KIND_STYLES, PAYMENT_PICK_LABELS, RED_TONE } from '../constants'
import { amountText, canConfirm, invoiceHeadline, isRed, redHeadline, visibleExcludedHints } from '../domain'
import type { InvoiceIntake } from '../types'
import { ROW_BTN } from '@/components/shared/panel-styles'
import { cn } from '@/lib/utils'

/**
 * 首页「待认领发票」里的单行。
 *
 * 侧栏很窄，所以只放最关键的四件事：**多少钱、谁买的、建议哪个项目、能不能确认**；
 * 与 `payment-intake/components/IntakeRow.tsx` 同一套视觉语言（同字号层级、
 * 同 ROW_BTN、同卡内卡边框），通过左上「发票」标签与紫色左描边（红票用红边）
 * 与「收款」行一眼区分。
 *
 * 注意：这里展示的是**已经开出来的发票本体**，不放「去开票」按钮——申请开票属于
 * 款项认领后的下游动作（见 `payment-intake/components/ConfirmedIntakeRow.tsx`）。
 *
 * 被排除的线索（已结案/已归档的项目）只在**没有可信建议**时才单独给一行灰底小字：
 * 它常是解开「为什么这张票匹配不上」的钥匙。已有可信建议时一律不展示，否则
 * 「确定性匹配」的结论旁边再挂一串可疑项目，只会让人把已匹配的结论重新怀疑一遍。
 * 红票例外：它不是「匹配成功」，线索仍可能影响冲红怎么走，照旧保留。
 */
export function InvoiceIntakeRow({
  intake,
  busy,
  onConfirm,
  onChange,
  onDetail,
}: {
  intake: InvoiceIntake
  busy: boolean
  /** 采纳系统建议直接绑定（仅 canConfirm 为真时可用） */
  onConfirm: () => void
  /** 打开「换个项目」弹窗 */
  onChange: () => void
  onDetail: () => void
}) {
  // 红票单独一行时（组不成 RedGroup）也必须一眼看出它是红的：不能沿用
  // 「确定性匹配 ✓」那一套——那会被读成「这张票匹配成功、可以入账」，
  // 而红票的语义恰好相反（D5 的核心误读）。
  const red = isRed(intake)
  // 徽标表达「系统最看重哪一条信号」，取候选里最高等级的那档
  const rows = intake.candidates ?? []
  const kind = red ? null : (rows.find((c) => c.kind === 'project_code')?.kind ?? rows[0]?.kind)
  const style = kind ? MATCH_KIND_STYLES[kind] : null
  const hints = visibleExcludedHints(intake)
  const headline = red ? redHeadline(intake) : invoiceHeadline(intake)
  const hasSuggestion = !red && intake.suggested_contract_id != null
  const confidence = intake.payment_pick_confidence

  return (
    <div
      className={cn(
        'rounded-card border border-border border-l-2 bg-card px-2.5 py-2 transition-colors hover:border-zinc-300',
        red ? 'border-l-destructive/70' : 'border-l-status-purple/60',
      )}
    >
      {/* 第一行：类型标签 + 金额 + 开票日期 + 匹配信号徽标 */}
      <div className="flex items-center gap-1.5">
        <span className="flex-none rounded-tag border border-status-purple/25 bg-status-purple-bg px-1.5 py-0.5 text-micro leading-none font-semibold text-status-purple">
          发票
        </span>
        <span className="text-body leading-none font-semibold tabular-nums">{amountText(intake)}</span>
        <span className="text-micro text-muted-foreground">{intake.invoice_date ?? '日期未识别'}</span>
        {(style || red) && (
          <span
            className={cn(
              'ml-auto flex-none rounded-pill border px-[7px] py-[1px] text-micro font-semibold',
              red ? RED_TONE.chip : style!.chip,
            )}
          >
            {red ? RED_TONE.label : style!.label}
          </span>
        )}
      </div>

      {/* 第二行：购买方（后端已脱敏，去掉了「（个人）」） */}
      <div className="mt-[3px] truncate text-meta text-secondary-foreground">{intake.buyer_name || '购买方未识别'}</div>

      {/* 第三行：结论 */}
      <div
        className={cn(
          'mt-[5px] flex items-start gap-1 text-meta leading-[1.35]',
          hasSuggestion ? 'text-foreground' : 'text-muted-foreground',
        )}
      >
        {red ? (
          <Info className={cn('mt-[1px] h-3 w-3 flex-none', RED_TONE.tone)} aria-hidden />
        ) : hasSuggestion ? (
          <Check className="mt-[1px] h-3 w-3 flex-none text-status-green-fg" aria-hidden />
        ) : (
          <Info className="mt-[1px] h-3 w-3 flex-none opacity-50" aria-hidden />
        )}
        <span className="min-w-0 break-words">{headline}</span>
      </div>

      {/* 预选收款的确定性：金额不符是最需要提示的一档，单独染黄 */}
      {confidence && (
        <div
          className={cn(
            'mt-[2px] truncate pl-4 text-micro',
            confidence === 'amount_mismatch'
              ? 'text-status-yellow-fg'
              : confidence === 'red_unmatched'
                ? RED_TONE.tone
                : 'text-muted-foreground',
          )}
        >
          {PAYMENT_PICK_LABELS[confidence]}
          {intake.payment_pick_note && confidence !== 'exact' ? `（${intake.payment_pick_note}）` : ''}
        </div>
      )}

      {/* 被排除的线索：一句话灰字，常是理解「为什么没匹配上」的关键 */}
      {hints.length > 0 && (
        <div className="mt-[4px] rounded-ctl bg-secondary/60 px-1.5 py-[3px] text-micro text-muted-foreground">
          {/* 先给「原因」再给合同名：这一块的唯一用途是解释“为什么排除了它”，
              而合同名往往很长（几十字的案名），单行 truncate 会把原因整个裁掉，
              变成只剩名字、答非所问（实测如此）。所以排因在前、名字在后并截断。 */}
          {hints.map((h) => (
            <div key={h.contract_id} className="truncate" title={`${h.note}：${h.contract_name}`}>
              ⓘ {h.note}：{h.contract_name}
            </div>
          ))}
        </div>
      )}

      {/* 动作行。这里**只有待确认态**：确认完该行立刻从「待认领」消失
          （列表接口只返回 pending），复制入口改挂在确认成功的 toast 上。 */}
      {(
        <div className="mt-[7px] flex items-center gap-1.5">
          <button
            type="button"
            disabled={busy || !canConfirm(intake)}
            onClick={onConfirm}
            className={cn(ROW_BTN, 'font-semibold')}
            title={
              red
                ? '红字发票不能走普通确认，请用「冲红并确认重开」'
                : hasSuggestion
                  ? '采纳系统建议，绑定到该项目'
                  : '系统未给出可信建议，请选「换个项目」'
            }
          >
            <Check className="h-3 w-3" aria-hidden />
            确认绑定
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
      )}
    </div>
  )
}
