/**
 * 常年顾问 · 续签提醒
 *
 * 常法合同到期前如果不主动发起续签，客户往往就流失了；但「什么时候提、提多少钱」
 * 不能凭感觉——它取决于**还剩多少天**和**这一年实际交付了多少**。这里把两个真实
 * 信号合成一条可执行的建议。
 *
 * ═══ 已下线的部分 ═══
 * 原来卡底有一个「生成续签方案」按钮，点下去播一段 6 步进度条 + 假重试，最后弹
 * toast 说「续签函草稿已写入合同文件夹」——后端并没有这个端点，文件也不会出现。
 * 已删除；建议本身是算出来的（`buildRenewSuggestion`，可单测），要不要写函
 * 由律师自己决定。
 */

import { ArrowRight, ShieldCheck, Sparkles } from 'lucide-react'

import { cn } from '@/lib/utils'

import { Card } from '../../ui'
import type { RenewSuggestion, RenewVerdict } from './advisor-domain'

const VERDICT_TONE: Record<RenewVerdict, { box: string; text: string; label: string }> = {
  renew: { box: 'border-status-green/40 bg-status-green-bg/60', text: 'text-status-green', label: '原价续签' },
  renegotiate: { box: 'border-status-yellow/40 bg-status-yellow-bg/60', text: 'text-status-yellow', label: '调价续签' },
  hold: { box: 'border-border bg-secondary/60', text: 'text-secondary-foreground', label: '暂缓续签' },
}

export function AdvisorRenewCard({ suggestion }: { suggestion: RenewSuggestion | null }) {
  // 合同没有到期日：剩余天数算不出来，「该不该续签」就是猜。直接出空态。
  if (!suggestion) {
    return (
      <Card className="px-[18px] py-[15px]">
        <div className="flex items-baseline gap-2">
          <h3 className="text-[13px] font-[620]">续签提醒</h3>
          <span className="text-[11px] text-muted-foreground">合同剩余天数 → 交付情况 → 续签建议</span>
        </div>
        <div className="mt-2.5 flex items-start gap-2 rounded-[8px] border border-dashed border-border-light bg-secondary/20 px-3 py-2.5 text-[11px] leading-[1.7] text-muted-foreground">
          <ShieldCheck className="mt-[2px] size-3.5 flex-none" />
          <span>
            合同还没填<b className="font-[620] text-foreground">到期日</b>，无法计算剩余天数，续签窗口判断不出来。
            在「编辑项目」里补上到期日后，这张卡会自动给出续签建议。
          </span>
        </div>
      </Card>
    )
  }

  const tone = VERDICT_TONE[suggestion.verdict]

  return (
    <Card className="px-[18px] py-[15px]">
      <div className="flex flex-wrap items-baseline gap-2">
        <h3 className="text-[13px] font-[620]">续签提醒</h3>
        <span className="text-[11px] text-muted-foreground">合同剩余天数 → 交付情况 → 续签建议</span>
        <span
          className={cn('ml-auto rounded-[6px] border px-2 text-[11px] leading-[1.7] font-[620]', tone.box, tone.text)}
        >
          {tone.label}
        </span>
      </div>

      {/* 两条检测信号（值全部来自真实合同与真实事项） */}
      <div className="mt-2.5 grid grid-cols-2 gap-1.5 max-[820px]:grid-cols-1">
        {suggestion.signals.map((sig) => (
          <div key={sig.key} className="rounded-[8px] border border-border-light bg-background px-2.5 py-1.5">
            <div className="flex items-baseline gap-2">
              <span className="text-[10px] text-muted-foreground">{sig.label}</span>
              <span
                className={cn(
                  'ml-auto text-[12px] font-[620] tabular-nums',
                  sig.tone === 'red'
                    ? 'text-status-red'
                    : sig.tone === 'yellow'
                      ? 'text-status-yellow'
                      : sig.tone === 'green'
                        ? 'text-status-green'
                        : 'text-secondary-foreground',
                )}
              >
                {sig.value}
              </span>
            </div>
            <p className="mt-0.5 text-[10px] leading-[1.55] text-muted-foreground">{sig.reason}</p>
          </div>
        ))}
      </div>

      {/* 结论 */}
      <div className={cn('mt-2.5 rounded-[9px] border px-3 py-2', tone.box)}>
        <div className="flex items-baseline gap-2">
          <Sparkles className={cn('size-3 flex-none', tone.text)} />
          <span className={cn('text-[11.5px] font-[620] leading-[1.6]', tone.text)}>{suggestion.headline}</span>
          {suggestion.suggestedFee != null ? (
            <span className="ml-auto flex-none text-[11px] tabular-nums text-secondary-foreground">
              建议报价 {suggestion.suggestedFee.toLocaleString('zh-CN')} 元
            </span>
          ) : null}
        </div>
        <ul className="mt-1.5 flex flex-col gap-[3px]">
          {suggestion.actions.map((a) => (
            <li key={a} className="flex items-start gap-1.5 text-[10.5px] leading-[1.6] text-secondary-foreground">
              <ArrowRight className="mt-[3px] size-2.5 flex-none opacity-60" />
              <span>{a}</span>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  )
}
