import { useEffect, useRef, useState, type KeyboardEvent } from 'react'

/**
 * 案件详情页右侧「案件 Agent」面板（纯前端本地状态，暂不接后端会话）。
 *
 * 布局：根容器撑满 AgentRailColumn 顶栏以下的剩余高度（`h-full` + `min-h-0`），
 * 消息区 `flex-1 min-h-0 overflow-y-auto` 独立滚动，底部 composer 固定不动。
 * 此前 AgentColumnHost 没传 children，落到占位 div 只剩一行字，且 aside 无高度
 * 约束导致整列塌缩。
 *
 * 交互：空态给引导与 4 个示例 chip（点击只填入输入框、不自动发送）；Enter 发送、
 * Shift+Enter 换行、空白不发送；Esc 收起（宿主 `AgentColumnHost` 通过 `onCollapse` 注入）。
 */
const SUGGESTIONS = ['本案争议焦点', '举证清单', '时限提醒', '下一步建议'] as const

interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
}

export function CaseAgentPanel({ onCollapse }: { onCollapse?: () => void }) {
  const [value, setValue] = useState('')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const nextId = useRef(1)
  const listRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  // 新消息追加后滚到底部，保证最新气泡与输入区可见。
  useEffect(() => {
    const el = listRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages.length])

  const send = () => {
    const text = value.trim()
    if (!text) return
    setMessages((prev) => [...prev, { id: nextId.current++, role: 'user', content: text }])
    setValue('')
  }

  const pickSuggestion = (text: string) => {
    setValue(text)
    inputRef.current?.focus()
  }

  const onInputKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // PIT-006：中文输入法选词那一次 Enter（isComposing / keyCode 229）不提交。
    if (e.key !== 'Enter' || e.shiftKey) return
    if (e.nativeEvent.isComposing || e.keyCode === 229) return
    e.preventDefault()
    send()
  }

  const onRootKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape' && !e.nativeEvent.isComposing) onCollapse?.()
  }

  return (
    <div
      data-testid="case-agent-panel"
      className="flex h-full min-h-0 flex-1 flex-col"
      onKeyDown={onRootKeyDown}
    >
      <div
        ref={listRef}
        data-testid="case-agent-messages"
        className="min-h-0 flex-1 overflow-y-auto"
      >
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-4 py-6 text-center">
            <p className="text-body font-[600] text-foreground">向案件 Agent 提问</p>
            <p className="text-meta text-muted-foreground">点一个常见问题填入输入框，或直接在下方输入</p>
            <div role="group" aria-label="示例问题" className="flex flex-wrap justify-center gap-2">
              {SUGGESTIONS.map((text) => (
                <button
                  key={text}
                  type="button"
                  onClick={() => pickSuggestion(text)}
                  className="cursor-pointer rounded-pill border border-border bg-background px-3 py-1.5 text-small text-foreground transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11"
                >
                  {text}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div role="log" aria-label="案件 Agent 对话" className="flex flex-col gap-2 p-3">
            {messages.map((m) => (
              <div key={m.id} data-role={m.role} className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                <div
                  className={`max-w-[85%] whitespace-pre-wrap break-words rounded-card px-3 py-2 text-body ${
                    m.role === 'user' ? 'bg-primary text-primary-foreground' : 'bg-muted text-foreground'
                  }`}
                >
                  {m.content}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="flex-none border-t border-border-light p-3">
        <div className="flex items-end gap-2 rounded-card border border-border bg-background p-2 focus-within:border-ring">
          <textarea
            ref={inputRef}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={onInputKeyDown}
            rows={2}
            placeholder="在当前会话里继续提问…"
            aria-label="向案件 Agent 提问"
            className="min-h-11 flex-1 resize-none bg-transparent text-body text-foreground outline-none placeholder:text-muted-foreground"
          />
          <button
            type="button"
            onClick={send}
            disabled={!value.trim()}
            className="inline-flex h-8 flex-none cursor-pointer items-center justify-center rounded-ctl bg-primary px-3 text-small font-[600] text-primary-foreground transition-opacity outline-none hover:opacity-90 focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 pointer-coarse:h-11 pointer-coarse:px-4"
          >
            发送
          </button>
        </div>
      </div>
    </div>
  )
}
