import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown } from 'lucide-react'

import { botsQueryOptions, type RecipientHost } from '../hooks/use-recipient'
import { useCopilot } from '../store'
import { APPROVAL_TIER_LABEL } from '../bot-types'

/** 通用对话的输入区入口。业务页沿用 header 收件人；不把第二个模型选择器放进标题。 */
export function ProfessionalBots({ recipient }: { recipient: RecipientHost }) {
  const [expanded, setExpanded] = useState(false)
  const session = useCopilot((s) => s.sessionId)
  const selected = useCopilot((s) => s.selectedBotId)
  const agents = useCopilot((s) => s.answerAgents)
  const query = useQuery({ ...botsQueryOptions(), enabled: expanded || Boolean(selected) })
  const bot = query.data?.find((item) => item.bot_id === selected)
  if (session && !selected) return null
  return (
    <div className="flex-none space-y-1 px-3 pt-1 text-small">
      <button type="button" aria-expanded={expanded} className="flex max-w-full items-center gap-1 py-1 text-muted-foreground hover:text-foreground pointer-coarse:min-h-11"
        onClick={() => setExpanded(!expanded)}>
        <span className="truncate">{bot ? `专业 Bot · ${bot.name}` : '选择专业 Bot'}</span>
        <ChevronDown className="h-3 w-3 shrink-0" aria-hidden />
      </button>
      {bot && <div className="truncate text-meta text-muted-foreground">
        {[bot.scope_title, bot.agent_kind, bot.model, APPROVAL_TIER_LABEL[bot.approval_tier],
          agents?.length ? '本轮以显式选栏为准' : ''].filter(Boolean).join(' · ')}
      </div>}
      {expanded && (
        <div className="flex flex-wrap items-center gap-2">
          {query.isError ? <button type="button" onClick={() => void query.refetch()}>清单加载失败，重试</button> :
            <select aria-label="专业 Bot" className="h-7 min-w-0 flex-1 rounded-ctl border border-border bg-card px-2 pointer-coarse:h-11"
              disabled={query.isPending} value={selected ?? ''} onChange={(event) => {
                recipient.onSelectBot(event.target.value || null)
                setExpanded(false)
              }}>
              <option value="">{query.isPending ? '加载中…' : '不指定（部署默认）'}</option>
              {query.data?.map((item) => <option key={item.bot_id} value={item.bot_id}>
                {item.name} · {item.scope_title || '通用'} · {item.agent_kind}
              </option>)}
            </select>}
          <button type="button" className="rounded-ctl border border-border px-2 py-1 hover:bg-secondary"
            onClick={recipient.onCreateBot}>新建 Bot</button>
          {session && <span className="text-meta text-muted-foreground">切换将开启新对话</span>}
        </div>
      )}
    </div>
  )
}
