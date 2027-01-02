/**
 * Bot 与「前店后厂」协作编组工作区（输入框上方常驻入口）。
 *
 * 既支持传统「单兵专业 Bot」，也支持：
 * - 一键套用「前店后厂编组（BotTeam）」；
 * - 自由多选 2~5 个不同模型、不同知识库（威科/法宝/企查查/天眼查/私有库）、不同角色的 Bot 同窗并答；
 * - 直接打开「知识库中心」「编组产线」「新建 Bot」。
 */

import { useCallback, useEffect, useState } from 'react'
import { ChevronDown, Database, Layers, Plus, Users, X } from 'lucide-react'

import { fetchBots } from '../bot-api'
import type { RecipientHost } from '../hooks/use-recipient'
import { fetchKnowledgeBases } from '../kb-api'
import type { KnowledgeBaseOut } from '../kb-types'
import { fetchBotTeams, type BotTeamOut } from '../team-api'
import { useCopilot } from '../store'
import { APPROVAL_TIER_LABEL, STAGE_ROLE_LABEL, type BotOut } from '../bot-types'
import { MAX_ANSWERS } from '../domain'
import { BotTeamDialog } from './BotTeamDialog'
import { KnowledgeBaseDialog } from './kb/KnowledgeBaseDialog'

export function ProfessionalBots({ recipient }: { recipient: RecipientHost }) {
  const [expanded, setExpanded] = useState(false)
  const [kbOpen, setKbOpen] = useState(false)
  const [teamOpen, setTeamOpen] = useState(false)
  const [bots, setBots] = useState<BotOut[]>([])
  const [botsPending, setBotsPending] = useState(false)
  const [botsError, setBotsError] = useState(false)
  const [kbs, setKbs] = useState<KnowledgeBaseOut[]>([])
  const [teams, setTeams] = useState<BotTeamOut[]>([])

  const session = useCopilot((s) => s.sessionId)
  const selected = useCopilot((s) => s.selectedBotId)
  const agents = useCopilot((s) => s.answerAgents)
  const roundtableBots = useCopilot((s) => s.roundtableBots) ?? []
  const activeTeamId = useCopilot((s) => s.activeTeamId) ?? null
  const activeTeamReviewerIds = useCopilot((s) => s.activeTeamReviewerIds) ?? []
  const toggleRoundtableBot = useCopilot((s) => s.toggleRoundtableBot)
  const applyBotTeam = useCopilot((s) => s.applyBotTeam)
  const clearRoundtable = useCopilot((s) => s.clearRoundtable)

  const needData = expanded || Boolean(selected) || roundtableBots.length > 0 || teamOpen

  const loadWorkspaceData = useCallback(() => {
    setBotsPending(true)
    setBotsError(false)
    void fetchBots()
      .then((list) => setBots(list ?? []))
      .catch(() => setBotsError(true))
      .finally(() => setBotsPending(false))
    void fetchKnowledgeBases()
      .then((list) => setKbs(list ?? []))
      .catch(() => {})
    void fetchBotTeams()
      .then((list) => setTeams(list ?? []))
      .catch(() => {})
  }, [])

  useEffect(() => {
    if (!needData) return
    loadWorkspaceData()
  }, [needData, loadWorkspaceData])

  const bot = bots.find((item) => item.bot_id === selected)
  const activeTeam = teams.find((t) => t.team_id === activeTeamId)
  const kbNameMap = new Map(kbs.map((k) => [k.kb_id, k.name]))
  const botNameMap = new Map(bots.map((b) => [b.bot_id, b.name]))

  const hasRoundtable = roundtableBots.length > 0

  return (
    <>
      <div className="flex-none space-y-1.5 border-t border-border/50 px-3 pt-1.5 pb-1 text-small" data-testid="bot-workspace-bar">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            aria-expanded={expanded}
            className="flex min-w-0 items-center gap-1.5 py-0.5 text-muted-foreground hover:text-foreground pointer-coarse:min-h-11"
            onClick={() => setExpanded(!expanded)}
          >
            {hasRoundtable ? <Users className="h-3.5 w-3.5 shrink-0 text-foreground" /> : null}
            <span className="truncate font-medium text-foreground">
              {hasRoundtable
                ? activeTeam
                  ? `前店后厂编组 · ${activeTeam.name}（${roundtableBots.length} 栏生产）`
                  : `多 Bot 同窗协作（已选 ${roundtableBots.length}/${MAX_ANSWERS}）`
                : bot
                  ? `专业 Bot · ${bot.name}`
                  : 'Bot 协作与知识库'}
            </span>
            <ChevronDown className="h-3 w-3 shrink-0" aria-hidden />
          </button>

          <div className="flex flex-none items-center gap-1">
            {hasRoundtable && (
              <button
                type="button"
                className="inline-flex items-center gap-0.5 rounded-ctl border border-border px-1.5 py-0.5 text-meta text-muted-foreground hover:bg-secondary hover:text-foreground"
                onClick={clearRoundtable}
                title="清空当前多 Bot 协作组"
              >
                <X className="h-3 w-3" />
                退出编组
              </button>
            )}
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded-ctl border border-border px-1.5 py-0.5 text-meta text-muted-foreground hover:bg-secondary hover:text-foreground"
              onClick={() => setKbOpen(true)}
              data-testid="open-kb-dialog"
            >
              <Database className="h-3 w-3" />
              知识库
            </button>
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded-ctl border border-border px-1.5 py-0.5 text-meta text-muted-foreground hover:bg-secondary hover:text-foreground"
              onClick={() => setTeamOpen(true)}
              data-testid="open-team-dialog"
            >
              <Layers className="h-3 w-3" />
              编组产线
            </button>
            <button
              type="button"
              className="inline-flex items-center gap-0.5 rounded-ctl border border-border px-1.5 py-0.5 text-meta text-muted-foreground hover:bg-secondary hover:text-foreground"
              onClick={recipient.onCreateBot}
            >
              <Plus className="h-3 w-3" />
              新建 Bot
            </button>
          </div>
        </div>

        {/* 前店后厂产线胶囊预览条：多 Bot 激活时一眼看出「生产车间（模型+知识库）→ 评审车间」 */}
        {hasRoundtable && (
          <div className="flex flex-wrap items-center gap-1.5 rounded-ctl bg-secondary/40 px-2 py-1 text-meta">
            <span className="font-medium text-foreground">生产车间：</span>
            {roundtableBots.map((item) => {
              const kbs = (item.knowledge_base_ids ?? [])
                .map((id) => kbNameMap.get(id))
                .filter(Boolean)
                .slice(0, 2)
              return (
                <span
                  key={item.bot_id}
                  className="inline-flex items-center gap-1 rounded-tag border border-border bg-card px-1.5 py-0.5 text-micro text-foreground"
                >
                  <span className="font-medium">{item.name}</span>
                  {item.model && <span className="text-muted-foreground">· {item.model}</span>}
                  {kbs.length > 0 && <span className="text-muted-foreground">· [{kbs.join('+')}]</span>}
                </span>
              )
            })}
            <span className="text-muted-foreground">→ 评审质控：</span>
            <span className="rounded-tag border border-border bg-background px-1.5 py-0.5 text-micro text-muted-foreground">
              {activeTeamReviewerIds.length > 0
                ? activeTeamReviewerIds.map((id) => botNameMap.get(id) ?? '评审官').join(' + ')
                : '交叉质证 + Rubric 陪审团 + 威科核验'}
            </span>
          </div>
        )}

        {/* 单兵 Bot 摘要（兼容旧行为） */}
        {!hasRoundtable && bot && (
          <div className="truncate text-meta text-muted-foreground">
            {[
              bot.scope_title,
              bot.agent_kind,
              bot.model,
              APPROVAL_TIER_LABEL[bot.approval_tier],
              (bot.knowledge_base_ids?.length ?? 0) > 0
                ? `知识库：${bot.knowledge_base_ids!.map((id) => kbNameMap.get(id)).filter(Boolean).join('、')}`
                : '',
              agents?.length ? '本轮以显式选栏为准' : '',
            ]
              .filter(Boolean)
              .join(' · ')}
          </div>
        )}

        {/* 展开抽屉：单兵选择 + 前店后厂编组快捷套用 + 多 Bot 同窗自由勾选 */}
        {expanded && (
          <div className="space-y-2 rounded-card border border-border bg-card/90 p-2">
            {/* 单兵模式选择器（保留旧测试与习惯） */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-meta text-muted-foreground">单兵收件人：</span>
              {botsError ? (
                <button type="button" onClick={loadWorkspaceData}>
                  清单加载失败，重试
                </button>
              ) : (
                <select
                  aria-label="专业 Bot"
                  className="h-7 min-w-0 flex-1 rounded-ctl border border-border bg-background px-2 pointer-coarse:h-11"
                  disabled={botsPending}
                  value={selected ?? ''}
                  onChange={(event) => {
                    recipient.onSelectBot(event.target.value || null)
                    setExpanded(false)
                  }}
                >
                  <option value="">{botsPending ? '加载中…' : '不指定（部署默认）'}</option>
                  {bots.map((item) => (
                    <option key={item.bot_id} value={item.bot_id}>
                      {item.name} · {item.scope_title || '通用'} · {item.agent_kind}
                    </option>
                  ))}
                </select>
              )}
              {session && <span className="text-meta text-muted-foreground">切换将开启新对话</span>}
            </div>

            {/* 已保存的前店后厂编组 */}
            {teams.length > 0 && (
              <div className="space-y-1 border-t border-border/60 pt-1.5">
                <div className="text-meta font-medium text-muted-foreground">一键套用前店后厂编组：</div>
                <div className="flex flex-wrap gap-1">
                  {teams.map((team) => (
                    <button
                      key={team.team_id}
                      type="button"
                      onClick={() => applyBotTeam(team, bots)}
                      className={`rounded-ctl border px-2 py-0.5 text-meta transition-colors ${
                        activeTeamId === team.team_id
                          ? 'border-foreground bg-secondary font-medium text-foreground'
                          : 'border-border text-muted-foreground hover:bg-secondary/60 hover:text-foreground'
                      }`}
                    >
                      {team.name}（{team.producer_bot_ids.length}）
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* 多 Bot 同窗自由勾选 */}
            <div className="space-y-1 border-t border-border/60 pt-1.5">
              <div className="flex items-center justify-between text-meta">
                <span className="font-medium text-muted-foreground">
                  勾选多个 Bot 同窗并行协作（最多 {MAX_ANSWERS} 个，可同引擎不同模型/知识库）：
                </span>
              </div>
              {bots.length === 0 ? (
                <p className="text-meta text-muted-foreground">
                  暂无自建 Bot，点击右上「新建 Bot」为不同角色分别配置模型与知识库（如威科 / 北大法宝 / 企查查 / 天眼查）。
                </p>
              ) : (
                <div className="grid max-h-36 grid-cols-1 gap-1 overflow-y-auto sm:grid-cols-2">
                  {bots.map((item) => {
                    const checked = roundtableBots.some((b) => b.bot_id === item.bot_id)
                    const kbs = (item.knowledge_base_ids ?? [])
                      .map((id) => kbNameMap.get(id))
                      .filter(Boolean)
                    return (
                      <label
                        key={item.bot_id}
                        className={`flex cursor-pointer items-start gap-1.5 rounded-ctl border px-2 py-1 text-meta ${
                          checked
                            ? 'border-foreground bg-secondary/60 text-foreground'
                            : 'border-border text-muted-foreground hover:bg-secondary/40'
                        }`}
                      >
                        <input
                          type="checkbox"
                          className="mt-0.5"
                          checked={checked}
                          disabled={!checked && roundtableBots.length >= MAX_ANSWERS}
                          onChange={() => toggleRoundtableBot(item)}
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1">
                            <span className="truncate font-medium text-foreground">{item.name}</span>
                            <span className="shrink-0 rounded-tag border border-border px-1 text-micro">
                              {STAGE_ROLE_LABEL[item.stage_role ?? 'producer']}
                            </span>
                          </div>
                          <div className="truncate text-micro text-muted-foreground">
                            {[item.model || item.agent_kind, kbs.length ? `库：${kbs.join('+')}` : '']
                              .filter(Boolean)
                              .join(' · ')}
                          </div>
                        </div>
                      </label>
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {kbOpen && <KnowledgeBaseDialog open={kbOpen} onClose={() => setKbOpen(false)} />}
      {teamOpen && (
        <BotTeamDialog
          open={teamOpen}
          onClose={() => setTeamOpen(false)}
          bots={bots}
          onApplyTeam={(team) => applyBotTeam(team, bots)}
        />
      )}
    </>
  )
}
