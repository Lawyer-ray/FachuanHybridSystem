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

import { ArrowRight, ShieldCheck } from 'lucide-react'

import { cn } from '@/lib/utils'

import { Card } from '../../ui'
import type { RenewSuggestion, RenewVerdict } from './advisor-domain'

const VERDICT_TONE: Record<RenewVerdict, { box: string; bar: string; text: string; label: string }> = {
  renew: { box: 'border-status-green/40 bg-status-green-bg/60', bar: 'border-l-status-green', text: 'text-status-green-fg', label: '原价续签' },
  renegotiate: {
    box: 'border-status-yellow/40 bg-status-yellow-bg/60',
    bar: 'border-l-status-yellow',
    text: 'text-status-yellow-fg',
    label: '调价续签',
  },
  hold: { box: 'border-border bg-secondary/60', bar: 'border-l-border', text: 'text-secondary-foreground', label: '暂缓续签' },
}

export function AdvisorRenewCard({ suggestion }: { suggestion: RenewSuggestion | null }) {
  // 合同没有到期日：剩余天数算不出来，「该不该续签」就是猜。直接出空态。
  if (!suggestion) {
    return (
      <Card className="px-[18px] py-[15px]">
        <div className="flex items-baseline gap-2">
          <h3 className="text-body font-[620]">续签提醒</h3>
          <span className="text-meta text-muted-foreground">合同剩余天数 → 交付情况 → 续签建议</span>
        </div>
        <div className="mt-2.5 flex items-start gap-2 rounded-card border border-dashed border-border-light bg-secondary/20 px-3 py-2.5 text-meta leading-[1.7] text-muted-foreground">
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
        <h3 className="text-body font-[620]">续签提醒</h3>
        <span className="text-meta text-muted-foreground">合同剩余天数 → 交付情况 → 续签建议</span>
        <span
          className={cn('ml-auto rounded-ctl border px-2 text-meta leading-[1.7] font-[620]', tone.box, tone.text)}
        >
          {tone.label}
        </span>
      </div>

      {/* 三条检测信号（值全部来自真实合同与真实事项）。原来写死 `grid-cols-2` 而信号恒为
          3 条 → 第三格独占左半边、右边留一个空洞，看着像少画了一格。改成三列，
          格与格之间只留一条竖线，不再每格套一个近白的小盒子。 */}
      <div className="mt-2.5 grid grid-cols-3 divide-x divide-border max-[900px]:grid-cols-1 max-[900px]:divide-x-0 max-[900px]:divide-y">
        {suggestion.signals.map((sig) => (
          <div
            key={sig.key}
            className="min-w-0 px-3 py-0.5 first:pl-0 last:pr-0 max-[900px]:px-0 max-[900px]:py-2 max-[900px]:first:pt-0 max-[900px]:last:pb-0"
          >
            <div className="flex items-baseline gap-2">
              <span className="text-micro text-muted-foreground">{sig.label}</span>
              <span
                className={cn(
                  'ml-auto text-small font-[620] tabular-nums',
                  sig.tone === 'red'
                    ? 'text-status-red-fg'
                    : sig.tone === 'yellow'
                      ? 'text-status-yellow-fg'
                      : sig.tone === 'green'
                        ? 'text-status-green-fg'
                        : 'text-secondary-foreground',
                )}
              >
                {sig.value}
              </span>
            </div>
            <p className="mt-0.5 text-micro leading-[1.55] text-muted-foreground">{sig.reason}</p>
          </div>
        ))}
      </div>

      {/* 结论：只留左侧一道 2px 竖条，不铺整块底色。
          原来这里是半个卡宽的浅绿面（`bg-status-green-bg/60` + 绿边 + 绿字三层绿），
          一屏里最抢眼的一块却说着一件"还没有发生"的建议。字号也顺带提上来——
          11.5px 比下面服务事项表的 13px 还小，最该被读的一句反而最小。 */}
      <div className={cn('mt-3 border-l-2 pl-2.5', tone.bar)}>
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className={cn('text-small font-[650] leading-[1.6]', tone.text)}>{suggestion.headline}</span>
          {suggestion.suggestedFee != null ? (
            <span className="ml-auto flex-none text-meta tabular-nums text-secondary-foreground">
              建议报价 {suggestion.suggestedFee.toLocaleString('zh-CN')} 元
            </span>
          ) : null}
        </div>
        <ul className="mt-1.5 flex flex-col gap-[3px]">
          {suggestion.actions.map((a) => (
            <li key={a} className="flex items-start gap-1.5 text-meta leading-[1.6] text-secondary-foreground">
              <ArrowRight className="mt-[3px] size-2.5 flex-none opacity-60" />
              <span>{a}</span>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  )
}
