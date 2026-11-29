/**
 * 收件人弹层：「这一摊活儿交给谁」。
 *
 * ## 只做弹层，chip 在 CopilotHeader
 *
 * 范围 + 收件人合成的那枚 chip 属于 header（它和标题、会话栏开关是同一行控件），
 * 这里只负责点开之后的清单：换人、新建 Bot、以及「回到通用对话」那个出口。触发器
 * 通过 {@link RecipientMenuProps.triggerRef} 交进来——关闭判定要认得它（见下），
 * Escape 之后焦点也要还给它。
 *
 * 旧版把 chip 与弹层塞在同一个组件里，chip 上还并排放着 ✕（退出业务范围）：同一枚
 * 控件两个可点语义，用户按下去之前无法预判会发生哪一件（真实反馈：「我只想换个人
 * 问，结果退出了整个案件」）。现在点击 chip 只做一件事——打开这张清单；退出范围
 * 降级成清单里的一行。
 *
 * ## 关闭时机（与 AnswerAgentMenu 同一套）
 *
 * 选一行就关（选完即走，没有第二步），此外：
 *
 * - 点弹层外部空白 → 关（`document` 上的 `pointerdown`，判 ref 的 `contains`）；
 * - `Escape` → 关并把焦点还给触发器（只做这一条键盘路径，不做 roving focus）；
 * - 再点一次触发器 → 关（它自己的 toggle）。
 *
 * 外部判定把**触发器**也算「内部」：只认弹层会先判成外部关掉、再被 onClick 翻回
 * 打开，那枚 chip 就再也关不掉弹层了。
 *
 * 弹层是 chip 的**兄弟**而不是子节点（chip 是 `role=button` 的按钮，弹层里全是
 * 按钮，套进去就是交互元素嵌套）。清单是 `role=listbox`，每行一个 `role=option`
 * 的按钮：整行可点，不是行里再套一颗小按钮。
 *
 * ## 数据
 *
 * Bot 清单与宿主的 chip 后缀名共用一份查询（{@link botsQueryOptions}，同 key 同
 * 取数）。内置的排前面：服务端的 ordering 是 `is_builtin` 升序（非内置在前），
 * 照单直出会把全所默认的那几条沉到律师自建项后面。
 */

import { useEffect, useRef, type RefObject } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, X } from 'lucide-react'

import { SCOPE_ORIGIN_LABEL } from '../types'
import type { BotOut, CopilotContext } from '../types'
import { botsQueryOptions } from '../hooks/use-recipient'

/** 一行的右侧灰字：后端 + 模型（模型为空 = 该后端的默认模型，只写后端） */
function agentMeta(bot: BotOut): string {
  return [bot.agent_kind, bot.model].filter(Boolean).join(' · ')
}

/** 一行左侧的小字：服务端注水的范围名；取不到就退回范围中文标签 */
function scopeName(bot: BotOut): string {
  return bot.scope_title || SCOPE_ORIGIN_LABEL[bot.scope_origin]
}

export interface RecipientMenuProps {
  /** 业务范围（案件/委托页打开）；null = 通用对话（没有「回到通用对话」那一行） */
  context: CopilotContext | null
  /**
   * 当前收件人（store 的 `selectedBotId`）：对应行打勾；缺省按「不指定」打勾。
   *
   * 下面这几个回调与 `triggerRef` 在宿主装配里**全部会传**（见 `hooks/use-recipient`）；
   * 写成可缺省只是为了让「只读宿主 / 单测直接渲染」也能挂载——缺哪个就不给哪个
   * 可点入口，不造点了没反应的行。
   */
  selectedBotId?: string | null
  /** 选中一个收件人（`null` = 不指定，后端走部署默认）；缺省时清单行不可点 */
  onSelectBot?: (botId: string | null) => void
  /** 「＋ 新建 Bot」的落点：向导由宿主挂载（`BotWizardDialog`）；缺省时不渲染这条 */
  onCreateBot?: () => void
  /** 退出业务范围、回到通用对话；缺省时不渲染这一行 */
  onExitContext?: () => void
  /** 关闭弹层（外部点击 / Escape / 选完一行）；缺省时只渲染、不接管关闭 */
  onClose?: () => void
  /** 触发器（header 的 chip）：外部判定算「内部」，Escape 后焦点还给它 */
  triggerRef?: RefObject<HTMLButtonElement | null>
}

export function RecipientMenu({
  context,
  selectedBotId = null,
  onSelectBot,
  onCreateBot,
  onExitContext,
  onClose,
  triggerRef,
}: RecipientMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null)
  const botsQuery = useQuery(botsQueryOptions())
  const bots = [...(botsQuery.data ?? [])].sort((a, b) => Number(b.is_builtin) - Number(a.is_builtin))

  useEffect(() => {
    const onDown = (event: Event) => {
      const target = event.target
      if (!(target instanceof Node)) return
      if (menuRef.current?.contains(target) || triggerRef?.current?.contains(target)) return
      onClose?.()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      onClose?.()
      // 弹层关掉后焦点不能留在已卸载的节点里：还给触发器，键盘用户不用从头 Tab
      triggerRef?.current?.focus()
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [onClose, triggerRef])

  const pick = (botId: string | null) => {
    onSelectBot?.(botId)
    onClose?.()
  }

  return (
    <div
      ref={menuRef}
      role="listbox"
      aria-label="收件人（Bot）"
      className="absolute top-full left-0 z-[120] mt-1 w-72 max-w-[calc(100vw-1.5rem)] rounded-[10px] border border-border bg-popover p-1 shadow-md"
    >
      {/* 第一行永远是「不指定」：新对话的初值，也是「不想让某条 Bot 替我跑」的出口 */}
      <button
        type="button"
        role="option"
        aria-selected={selectedBotId === null}
        aria-label={`不指定（部署默认）${selectedBotId === null ? '，当前收件人' : ''}`}
        disabled={!onSelectBot}
        onClick={() => pick(null)}
        className={`flex w-full items-center gap-1.5 rounded-[7px] px-2 py-1.5 text-left transition-colors hover:bg-secondary ${
          selectedBotId === null ? 'text-foreground' : 'text-muted-foreground'
        }`}
      >
        <span className="flex h-3 w-3 flex-none items-center justify-center">
          {selectedBotId === null && <Check className="h-3 w-3" />}
        </span>
        <span className="truncate text-[12.5px] font-medium text-foreground">不指定（部署默认）</span>
      </button>

      {botsQuery.isPending && (
        <p className="px-2 py-1.5 text-[11.5px] leading-relaxed text-muted-foreground">正在拉取 Bot 清单…</p>
      )}
      {botsQuery.isError && (
        <p className="px-2 py-1.5 text-[11.5px] leading-relaxed text-muted-foreground">
          Bot 清单没拉到；可直接发消息，会话按默认跑法开
        </p>
      )}
      {botsQuery.isSuccess && bots.length === 0 && (
        <p className="px-2 py-1.5 text-[11.5px] leading-relaxed text-muted-foreground">还没有可用的 Bot</p>
      )}

      {bots.map((bot) => {
        const picked = bot.bot_id === selectedBotId
        return (
          <button
            key={bot.bot_id}
            type="button"
            role="option"
            aria-selected={picked}
            // 勾选状态并用进无障碍名：`Check` 图标对屏幕阅读器是隐形的
            aria-label={`${bot.name}${picked ? '，当前收件人' : ''}`}
            disabled={!onSelectBot}
            onClick={() => pick(bot.bot_id)}
            className={`flex w-full items-center gap-1.5 rounded-[7px] px-2 py-1.5 text-left transition-colors hover:bg-secondary ${
              picked ? 'text-foreground' : 'text-muted-foreground'
            }`}
          >
            <span className="flex h-3 w-3 flex-none items-center justify-center">
              {picked && <Check className="h-3 w-3" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[12.5px] font-medium text-foreground">{bot.name}</span>
              <span className="block truncate text-[11px] text-muted-foreground">{scopeName(bot)}</span>
            </span>
            <span className="max-w-[45%] flex-none truncate text-right text-[10.5px] text-muted-foreground">
              {agentMeta(bot)}
            </span>
          </button>
        )
      })}

      {(onCreateBot || (context && onExitContext)) && <div className="my-1 border-t border-border" />}
      {onCreateBot && (
        <button
          type="button"
          onClick={() => {
            onClose?.()
            onCreateBot()
          }}
          className="flex w-full items-center gap-1.5 rounded-[7px] border border-dashed border-border px-2 py-1.5 text-[12px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          ＋ 新建 Bot
        </button>
      )}
      {context && onExitContext && (
        <button
          type="button"
          onClick={() => {
            onClose?.()
            onExitContext()
          }}
          aria-label="退出业务范围，回到通用对话"
          className="mt-0.5 flex w-full items-center gap-1.5 rounded-[7px] px-2 py-1.5 text-[12px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          title={`离开「${context.title}」，回到通用对话`}
        >
          <X className="h-3.5 w-3.5 flex-none" />
          回到通用对话
        </button>
      )}
    </div>
  )
}
