/**
 * 收件人（Bot）在两个宿主里的同一份装配：chip 后缀名、选择动作、新建向导的默认范围。
 *
 * 为什么抽出来：Bot有两个宿主——壳层抽屉（CopilotPanel）与独立页（AssistantPage）。
 * 收件人这件事两边都要做同样三件：把当前 `selectedBotId` 变成 chip 上那个名字、把点击
 * 写回 store、按当前业务范围给新建向导预填范围。页面若各写一遍，加一条规则（比如建完
 * 要失效清单）就得改两处，漏掉的那处表现为「同一个 chip 在两个宿主里不是一回事」——
 * 与 `useActiveSession` 同一条理由（见该文件头）。
 *
 * ## 名字从同一份 Bot 清单缓存里找，不另开请求
 *
 * 会话只带 `bot_id`（见 `types.ts` 的 `AgentSession.bot_id`），名字只有 `GET agent/bots`
 * 有。这里用的就是收件人弹层那个查询（{@link botsQueryOptions}），同 key 同取数：弹层
 * 开过一次之后宿主直接从缓存里读，不会为 chip 的后缀多发一条请求。`enabled` 只在
 * **有收件人**时打开——新对话（未选）chip 只写范围，不必为它拉清单。
 *
 * 名字查不到（清单未到 / Bot 已被删）时返回 `undefined`：chip 只写范围，不编一个名字。
 * 会话上的 `bot_id` 是历史事实、不是外键，Bot 删了旧会话仍留着这个 id。
 */

import { useState } from 'react'
import { toast } from 'sonner'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { fetchBots } from '../bot-api'
import { useCopilot } from '../store'
import type { BotOut, BotScopeOrigin } from '../types'

/**
 * Bot 清单的查询键：收件人弹层（`RecipientMenu`）与上面的名字查找**必须同键**。
 * 同 key 在 react-query 里只有一份缓存，先挂载者的取数函数决定内容——这里两边用的
 * 都是 `fetchBots`，所以只在这里写一次键，别处 import。
 */
export const BOTS_QUERY_KEY = ['agent', 'bots'] as const

/**
 * Bot 清单查询：律师手上的几份预设，量级本来就小（契约里没有分页/过滤）。
 *
 * `staleTime` 60s = 「刚建完/刚改完的 Bot 在这个窗口内可能还没出现」，代价可接受；
 * 打开弹层不额外重拉（每次开都拉等于给这个菜单配一条轮询）。
 */
export function botsQueryOptions() {
  return { queryKey: BOTS_QUERY_KEY, queryFn: fetchBots, staleTime: 60_000 }
}

/** 宿主交给 CopilotHeader 与 BotWizardDialog 的收件人装配 */
export interface RecipientHost {
  /** chip 后缀：当前收件人的名字；查不到时不传（chip 只写范围） */
  selectedBotName?: string
  /** 选中收件人（`null` = 不指定，后端走部署默认） */
  onSelectBot: (botId: string | null) => void
  /** 「＋ 新建 Bot」：打开向导 */
  onCreateBot: () => void
  /** 新建向导的开合（宿主本地状态，不是 store：没有第二个读者） */
  wizardOpen: boolean
  /** 取消 / 关闭向导 */
  onCloseWizard: () => void
  /** 向导建成功：新 Bot 就是新收件人，向导随即关窗 */
  onBotCreated: (bot: BotOut) => void
  /** 向导预填范围：当前业务范围；通用对话为 `global` */
  defaultScopeOrigin: BotScopeOrigin
  /** 范围实体 id（案件/合同）；`global` 时为 null */
  defaultScopeRefId: number | null
}

export function useRecipient(): RecipientHost {
  const context = useCopilot((s) => s.context)
  const selectedBotId = useCopilot((s) => s.selectedBotId)
  const selectBot = useCopilot((s) => s.selectBot)
  const queryClient = useQueryClient()
  const pick = (id: string | null) => {
    const state = useCopilot.getState()
    if (id === state.selectedBotId) return
    if (state.sending || state.streaming || state.uploadingAttachments) {
      toast.info('请等本轮结束再切换收件人')
      return
    }
    if (state.sessionId) {
      void state.switchSession(null, id)
      toast.info('已为新收件人开启新对话，原会话保留在历史中')
      return
    }
    selectBot(id)
  }
  const [wizardOpen, setWizardOpen] = useState(false)
  const { data: bots } = useQuery({ ...botsQueryOptions(), enabled: Boolean(selectedBotId) })

  return {
    selectedBotName: bots?.find((bot) => bot.bot_id === selectedBotId)?.name,
    onSelectBot: pick,
    onCreateBot: () => {
      const state = useCopilot.getState()
      if (state.backends.length === 0) void state.loadBackends()
      setWizardOpen(true)
    },
    wizardOpen,
    onCloseWizard: () => setWizardOpen(false),
    onBotCreated: (bot) => {
      queryClient.setQueryData<BotOut[]>(BOTS_QUERY_KEY, (old) => [bot, ...(old ?? []).filter((b) => b.bot_id !== bot.bot_id)])
      pick(bot.bot_id)
      // 弹层打开时已把清单缓存到新（staleTime 60s）：不失效的话，紧随其后的
      // selectBot 让 enabled 变 true 只会命中旧缓存，chip 查不到新 Bot 的名字，
      // 60s 内重开收件人菜单也看不到它
      void queryClient.invalidateQueries({ queryKey: BOTS_QUERY_KEY })
      setWizardOpen(false)
    },
    // 案件 → case、合同 → contract；通用对话没有范围，向导预填「全部」
    defaultScopeOrigin: context?.origin ?? 'global',
    defaultScopeRefId: context?.refId ?? null,
  }
}
