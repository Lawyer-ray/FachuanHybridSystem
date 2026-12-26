/**
 * 空态欢迎页：渐变 orb 身份 + 可点的快捷任务卡（点击即发送）。
 *
 * 2026 AI 产品的空态不是「无数据」占位，而是第一次引导——把「它能干什么」
 * 变成可点的卡片，比一行「问点什么」的转化率高得多。建议项按业务范围
 * （案件/合同内 vs 全局 Bot）分两套，点击直接走 store.send（与回车同路径）。
 */

import { Briefcase, CalendarClock, FileText, FolderSearch, Inbox, ListTodo, Scale, Sparkles, Wallet, type LucideIcon } from 'lucide-react'

import { useCopilot } from '../store'

/**
 * Bot 的显示名：产品名「法穿」与职级「SI 超级助理」都不是主体名，对外用它。
 * 名字仍待定——标题从它派生，改名只改这一行。
 */
const BOT_NAME = '阿穿'

type Suggestion = { icon: LucideIcon; label: string; prompt: string }

const CONTEXT_SUGGESTIONS: Suggestion[] = [
  { icon: FolderSearch, label: '梳理材料', prompt: '请浏览绑定文件夹的全部材料，梳理案情要点与现有证据，给我一份摘要。' },
  { icon: ListTodo, label: '进展与下一步', prompt: '总结本案目前的进展，并列出下一步行动建议与对应的期限。' },
  { icon: Scale, label: '对方风险检索', prompt: '请检索各方当事人的公开涉诉与经营风险信息，重点看对方当事人。' },
  { icon: FileText, label: '文书起草思路', prompt: '结合现有材料，为下一步程序起草一份文书思路和提纲。' },
]

const GENERAL_SUGGESTIONS: Suggestion[] = [
  { icon: Briefcase, label: '我的案件', prompt: '列一下我名下的在办案件和各自的最新进展。' },
  { icon: CalendarClock, label: '到期期限', prompt: '近两周有哪些到期的期限？按紧急程度排一下。' },
  { icon: Wallet, label: '未收款汇总', prompt: '汇总一下未收款的合同和对应金额。' },
  { icon: Inbox, label: '今日待跟进', prompt: '我今天有什么该跟进的事？' },
]

export function CopilotWelcome() {
  const context = useCopilot((s) => s.context)
  const send = useCopilot((s) => s.send)
  const unit = context ? (context.origin === 'case' ? '本案' : '本委托') : null
  const suggestions = context ? CONTEXT_SUGGESTIONS : GENERAL_SUGGESTIONS

  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 px-5 py-8 text-center">
      <div className="relative flex items-center justify-center">
        <span className="copilot-orb relative flex h-11 w-11 items-center justify-center rounded-panel">
          <Sparkles className="h-5 w-5 text-background" strokeWidth={2.2} />
        </span>
      </div>
      <div className="max-w-72">
        <p className="text-lead font-semibold text-foreground">你好，我是{BOT_NAME}</p>
        <p className="text-meta text-muted-foreground/80 mt-0.5">
          法穿 Bot · {unit ? `${unit}助理` : '跨项目助理'}
        </p>
        <p className="mt-1.5 text-small leading-relaxed text-muted-foreground">
          {unit
            ? `${unit}的材料、期限、文书初稿归我；报价和对外发送不归我。文件也能直接拖进来。`
            : '案件、合同、期限、财务的材料与初稿归我；对外发送和报价不归我。文件也能直接拖进来。'}
        </p>
      </div>
      {/* 320px 手机上两列每张卡只剩 123px，五个字的「今日待跟进」已被截断；<360 改单列 */}
      <div className="grid w-full max-w-sm grid-cols-1 gap-1.5 min-[360px]:grid-cols-2">
        {suggestions.map((s) => (
          <button
            key={s.label}
            type="button"
            className="group flex items-center gap-2.5 rounded-panel border border-border bg-card px-3 py-2.5 text-left shadow-sm transition-all hover:-translate-y-px hover:border-foreground/25"
            onClick={() => void send(s.prompt)}
            aria-label={s.label}
            title={s.prompt}
          >
            <span className="copilot-orb flex h-7 w-7 flex-none items-center justify-center rounded-card">
              <s.icon className="h-3.5 w-3.5 text-background" strokeWidth={2.2} />
            </span>
            <span className="min-w-0 flex-1 truncate text-small font-medium text-foreground">{s.label}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
