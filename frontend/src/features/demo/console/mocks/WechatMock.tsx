/**
 * 外部系统 mock ③：微信桌面端（投递机器人把文书推到律师自己的微信）。
 *
 * ## 这个文件干什么
 * 一个微信窗口：左会话列表 3 条（文件传输助手高亮）、右消息区（自己发的绿气泡 + PDF 文件卡）、
 * 底部投递证据条（job id / status / exit / G1 G2 G3）。
 *
 * ## 边界在哪
 * - **纯展示**：不连微信、不发消息、不 import 任何 `@/features` 模块。
 * - **不画「已读」、不画「正在输入」**：投递机器人只能证明自己发出去了，证明不了对端已读，
 *   画了就是把系统拿不到的事实编给观众看。
 * - `job.status` 与 `job.id` 原样显示（`sent` 这类机器码不翻译）：这条是证据条，不是话术条。
 * - 左侧列表写死三条、只高亮一条：演示只演「推到文件传输助手」这一条路径，不假装是真实会话。
 *
 * ## 为什么不那样做
 * - 不贴真实微信截图：联系人、头像、手机号会跟着录屏一起流出去；画窗口只承诺「消息长这样」。
 * - 除微信自己的气泡绿 `#95ec69` 外不写任何 hex，其余颜色一律走设计令牌（暗色主题才跟得上）。
 * - 不做输入框：能打字就会被当成真能发消息，而这条链路只允许机器人单向下发。
 */

import { Check, FileText, Search, X } from 'lucide-react'

import { cn } from '@/lib/utils'

/** 素材包里的投递目标会话：机器人只往这一个会话发 */
const PRIMARY_CHAT = '文件传输助手'

interface WechatConversation {
  name: string
  /** 做不出头像，用一个字占位 */
  initial: string
  /** 列表里的最后一条消息摘要 */
  preview: string
}

const WECHAT_CONVERSATIONS: WechatConversation[] = [
  { name: PRIMARY_CHAT, initial: '助', preview: '法院文书 · 2 份 PDF' },
  { name: '张律师', initial: '张', preview: '收到，我转给当事人' },
  { name: '立案协作群', initial: '群', preview: '明天上午十点碰一下' },
]

/** 投递门禁三关的顺序（与后端 job 的 g1/g2/g3 一一对应） */
const DELIVERY_GATES: { key: 'g1' | 'g2' | 'g3'; label: string }[] = [
  { key: 'g1', label: 'G1' },
  { key: 'g2', label: 'G2' },
  { key: 'g3', label: 'G3' },
]

interface WechatMockProps {
  /** 当前会话名（素材包里是「文件传输助手」） */
  chat: string
  /** 消息气泡：`text` 普通文本、`file` 文件卡片 */
  bubbles: { kind: 'text' | 'file'; text: string; meta?: string }[]
  /** 投递作业的证据字段 */
  job: { id: string; status: string; exitCode: number; g1: boolean; g2: boolean; g3: boolean }
}

export function WechatMock({ chat, bubbles, job }: WechatMockProps) {
  /** `chat` 不在写死的三条里时回落高亮文件传输助手，避免「一条都不亮」看起来像坏了 */
  const activeChat = WECHAT_CONVERSATIONS.some((conv) => conv.name === chat) ? chat : PRIMARY_CHAT

  return (
    <div className="overflow-hidden rounded-[6px] border border-border bg-card text-[12px] text-foreground">
      {/* 窗口标题条 */}
      <div className="flex items-center gap-1.5 border-b border-border bg-secondary/60 px-2.5 py-1.5">
        <span className="size-2.5 flex-none rounded-full bg-status-red" aria-hidden />
        <span className="size-2.5 flex-none rounded-full bg-status-yellow" aria-hidden />
        <span className="size-2.5 flex-none rounded-full bg-status-green" aria-hidden />
        <span className="ml-1 text-[11.5px] font-semibold">微信</span>
        <span className="ml-auto rounded-[2px] border border-border bg-status-red-bg px-1.5 text-[10.5px] font-semibold text-status-red">
          演示页 · 未连接微信
        </span>
      </div>

      <div className="flex h-[360px]">
        {/* 左：会话列表 */}
        <aside className="flex w-[152px] flex-none flex-col border-r border-border bg-secondary/60">
          <div className="flex flex-none items-center gap-1 border-b border-border px-2 py-1.5 text-[10.5px] text-muted-foreground">
            <Search className="size-3 flex-none" aria-hidden />
            搜索
          </div>
          <ul className="flex-1 overflow-auto py-0.5">
            {WECHAT_CONVERSATIONS.map((conv) => {
              const active = conv.name === activeChat
              return (
                <li key={conv.name} className={cn('flex items-center gap-1.5 px-2 py-1.5', active && 'bg-card')}>
                  <span
                    className={cn(
                      'flex size-6 flex-none items-center justify-center rounded-[3px] text-[10px] font-semibold',
                      active ? 'bg-status-green-bg text-status-green' : 'bg-secondary/60 text-muted-foreground',
                    )}
                  >
                    {conv.initial}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[11.5px] font-medium">{conv.name}</span>
                    <span className="block truncate text-[10px] text-muted-foreground">{conv.preview}</span>
                  </span>
                </li>
              )
            })}
          </ul>
          <p className="flex-none border-t border-border px-2 py-1 text-[10px] text-muted-foreground">
            仅 3 条演示会话
          </p>
        </aside>

        {/* 右：消息区 */}
        <div className="flex min-w-0 flex-1 flex-col bg-secondary/60">
          <div className="flex flex-none items-center gap-1.5 border-b border-border bg-card px-3 py-1.5">
            <span className="font-semibold">{chat}</span>
            <span className="text-[10.5px] text-muted-foreground">单向下发 · 无回执</span>
            <span className="ml-auto text-[10.5px] tabular-nums text-muted-foreground">{bubbles.length} 条</span>
          </div>

          <div className="flex-1 space-y-2 overflow-auto px-3 py-2.5">
            {bubbles.map((bubble, index) => (
              <div key={`${bubble.kind}-${index}`} className="flex justify-end">
                {bubble.kind === 'file' ? (
                  /* 文件卡片：微信里自己发的文件是「绿气泡里嵌一张白卡」 */
                  <div className="max-w-[300px] rounded-[6px] bg-[#95ec69] p-[3px]">
                    <div className="flex items-center gap-2 rounded-[4px] border border-border bg-card px-2 py-1.5">
                      <FileText className="size-7 flex-none text-status-red" aria-hidden />
                      <div className="min-w-0">
                        <p className="break-all text-[11.5px] leading-[1.35]">{bubble.text}</p>
                        {bubble.meta && <p className="text-[10.5px] text-muted-foreground">{bubble.meta}</p>}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="max-w-[300px] rounded-[6px] bg-[#95ec69] px-2.5 py-1.5">
                    <p className="whitespace-pre-wrap text-[12.5px] leading-[1.5]">{bubble.text}</p>
                    {bubble.meta && <p className="mt-0.5 text-[10.5px] text-muted-foreground">{bubble.meta}</p>}
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* 投递证据条：证明「发出去了」的四个字段 */}
          <div className="flex flex-none flex-wrap items-center gap-1.5 border-t border-border bg-card px-2.5 py-1.5 text-[10.5px]">
            <span className="text-muted-foreground">投递证据</span>
            <span className="rounded-[2px] border border-border bg-secondary/60 px-1.5 tabular-nums">{job.id}</span>
            <span className="rounded-[2px] border border-border bg-secondary/60 px-1.5">{job.status}</span>
            <span
              className={cn(
                'flex items-center gap-0.5 rounded-[2px] border border-border px-1.5 tabular-nums',
                job.exitCode === 0 ? 'bg-status-green-bg text-status-green' : 'bg-status-red-bg text-status-red',
              )}
            >
              exit {job.exitCode}
            </span>
            {DELIVERY_GATES.map((gate) => (
              <span
                key={gate.key}
                className={cn(
                  'flex items-center gap-0.5 rounded-[2px] border border-border px-1.5',
                  job[gate.key] ? 'bg-status-green-bg text-status-green' : 'bg-status-red-bg text-status-red',
                )}
              >
                {gate.label}
                {job[gate.key] ? <Check className="size-2.5" aria-hidden /> : <X className="size-2.5" aria-hidden />}
              </span>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
