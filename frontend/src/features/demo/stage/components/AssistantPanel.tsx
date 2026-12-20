import { useEffect, useRef } from 'react'

import { Send } from 'lucide-react'

import { cn } from '@/lib/utils'

import { DEMO_TARGETS } from '../../types'

/** 一条助手会话消息：演示里只有律师与 AI 两方，没有第三人插话 */
export interface AssistantMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
}

/**
 * 右栏助手：消息列表 + 受控输入框 + 发送。
 *
 * 输入框必须受控：剧本要往**真输入框**里逐字打（引擎写 native setter + input 事件），
 * 输入值归页面所有，组件只报 onChange。发送按钮的两条禁用条件对应两种正当理由：
 * 没内容可发、AI 还在回——都不是「按钮坏了」。
 */
export function AssistantPanel({
  messages,
  value,
  onChange,
  onSend,
  streaming,
}: {
  messages: AssistantMessage[]
  /** 受控输入值（剧本逐字输入的落点） */
  value: string
  onChange: (value: string) => void
  onSend: () => void
  /** AI 正在回复：尾部光标闪烁，发送按钮禁用 */
  streaming: boolean
}) {
  const canSend = value.trim().length > 0 && !streaming
  const lastRole = messages[messages.length - 1]?.role
  // 新消息/流式光标出现时把列表滚到底：演示里消息是自动长出来的，不滚就看不到
  const endRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [messages.length, streaming])
  return (
    <section className="flex h-full min-h-0 flex-col overflow-hidden rounded-panel border border-border bg-card shadow-sm">
      <div className="flex flex-none items-center gap-2 border-b border-border-light px-3.5 py-2.5">
        <span className="text-small font-semibold">助手</span>
        <span className="truncate text-micro text-muted-foreground">人做判断，AI 只跑腿</span>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-3.5 py-3">
        {messages.map((message) => (
          <div
            key={message.id}
            className={cn('flex', message.role === 'user' ? 'justify-end' : 'justify-start')}
          >
            <div
              className={cn(
                'max-w-[86%] rounded-card px-2.5 py-2 text-small leading-[1.6] whitespace-pre-wrap',
                message.role === 'user'
                  ? 'bg-foreground text-background'
                  : 'bg-secondary text-secondary-foreground',
              )}
            >
              {message.text}
              {streaming && message.id === messages[messages.length - 1]?.id && message.role === 'assistant' && (
                <span className="ml-0.5 inline-block animate-pulse" aria-hidden>
                  ▍
                </span>
              )}
            </div>
          </div>
        ))}

        {/* 流式刚开始、正文还没落下来：只给一个光标，不留空白气泡 */}
        {streaming && lastRole !== 'assistant' && (
          <div className="flex justify-start">
            <span className="rounded-card bg-secondary px-2.5 py-2 text-small">
              <span className="animate-pulse" aria-hidden>
                ▍
              </span>
            </span>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <div className="flex-none border-t border-border-light px-3.5 py-2.5">
        <div className="flex items-center gap-1.5 rounded-ctl border border-border bg-background px-2 py-1.5">
          <input
            data-demo={DEMO_TARGETS.assistantInput}
            aria-label="给助手下指令"
            value={value}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={(event) => {
              // 中文输入法用 Enter 选词不是发送
              if (event.key !== 'Enter' || event.nativeEvent.isComposing) return
              event.preventDefault()
              if (canSend) onSend()
            }}
            placeholder="给 AI 下指令（例：按《外商经营法》第 8 条改第 4 条）"
            className="min-w-0 flex-1 bg-transparent text-meta outline-none placeholder:text-muted-foreground"
          />
          <button
            type="button"
            data-demo={DEMO_TARGETS.assistantSend}
            aria-label="发送"
            disabled={!canSend}
            onClick={onSend}
            className="grid size-6 flex-none place-items-center rounded-tag bg-foreground text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-35"
          >
            <Send className="size-3" aria-hidden />
          </button>
        </div>
      </div>
    </section>
  )
}
