import { useEffect, useState } from 'react'
import { Database, FileText } from 'lucide-react'

import { fetchKnowledgeBases } from '../kb-api'
import type { KnowledgeBaseOut } from '../kb-types'
import { fetchAgentSkills } from '../skill-api'
import type { AgentSkill } from '../skill-types'
import { STAGE_ROLES, STAGE_ROLE_LABEL, type BotStageRole } from '../types'

const templates = [
  ['我方代理律师', '你是【我方代理律师】：维护我方合法权益，梳理有利证据、诉请路径与抗辩策略，同时如实标明败诉风险。'],
  ['对方对抗律师', '你是【对方代理律师】：站在对方立场逐条挑战我方证据、法条适用与诉讼请求，找出最致命漏洞。'],
  ['审理法官视角', '你是【审理法官】：中立审慎，按构成要件与举证责任分配逐项推演裁判结果并说明依据。'],
  ['合同审查', '先确认我方立场；按风险、原文依据、修改建议逐条列出，区分讨论稿与已落笔修订。'],
  ['诉讼准备', '整理事实时间线、争议焦点、举证责任、证据缺口及对方可能的抗辩。结论逐条附来源。'],
  ['法律研究', '区分现行法、历史版本、裁判观点。核对法律效力和适用时间，明确列出未核验引用。'],
  ['执行与续封', '按每笔财产核对回执、冻结起止和期限，分清文书明示和推算。不一致时先列冲突并暂停出稿。'],
  ['质检评审官', '你是【独立质控评审官】：逐条核查风险漏改、越界修改、法条/案号可核验性，绝不放行无依据结论。'],
] as const

const KNOWLEDGE_SCOPE_OPTIONS = [
  { id: '', label: '不限制（全量工具）' },
  { id: 'cases', label: '仅案件卷宗' },
  { id: 'contracts', label: '仅合同条款' },
  { id: 'legal_research', label: '仅法规判例' },
  { id: 'web', label: '仅联网检索' },
  { id: 'documents', label: '仅文书模板' },
] as const

export function BotProfession({
  stageRole,
  knowledgeScope,
  knowledgeBaseIds,
  defaultRubricId,
  instructions,
  skills,
  onStageRole,
  onKnowledgeScope,
  onKnowledgeBaseIds,
  onDefaultRubricId,
  onInstructions,
  onSkills,
  onOpenKbManager,
}: {
  stageRole: BotStageRole
  knowledgeScope: string
  knowledgeBaseIds: string[]
  defaultRubricId: string
  instructions: string
  skills: string[]
  onStageRole: (value: BotStageRole) => void
  onKnowledgeScope: (value: string) => void
  onKnowledgeBaseIds: (value: string[]) => void
  onDefaultRubricId: (value: string) => void
  onInstructions: (value: string) => void
  onSkills: (value: string[]) => void
  onOpenKbManager?: () => void
}) {
  const [available, setAvailable] = useState<AgentSkill[]>([])
  const [kbs, setKbs] = useState<KnowledgeBaseOut[]>([])
  const [kbLoading, setKbLoading] = useState(false)

  useEffect(() => {
    let cancelled = false
    setKbLoading(true)
    void fetchKnowledgeBases()
      .then((list) => {
        if (!cancelled) setKbs(list)
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setKbLoading(false)
      })
    void fetchAgentSkills()
      .then((res) => {
        if (!cancelled) {
          setAvailable((res?.skills ?? []).filter((skill) => skill.enabled && skill.effective))
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  const toggleKb = (id: string) => {
    if (knowledgeBaseIds.includes(id)) {
      onKnowledgeBaseIds(knowledgeBaseIds.filter((item) => item !== id))
    } else {
      onKnowledgeBaseIds([...knowledgeBaseIds, id])
    }
  }

  return (
    <section className="space-y-3 border-t border-border pt-3">
      {/* 岗位定位：生产车间 / 评审质控 / 综合定稿 */}
      <div className="space-y-1">
        <div className="text-small font-medium text-foreground">④ 前店后厂岗位定位</div>
        <div className="flex flex-wrap gap-1.5">
          {STAGE_ROLES.map((role) => (
            <button
              key={role}
              type="button"
              onClick={() => onStageRole(role)}
              className={`rounded-ctl border px-2 py-1 text-meta transition-colors ${
                stageRole === role
                  ? 'border-foreground bg-secondary font-medium text-foreground'
                  : 'border-border text-muted-foreground hover:bg-secondary/60'
              }`}
            >
              {STAGE_ROLE_LABEL[role]}
            </button>
          ))}
        </div>
        {stageRole === 'reviewer' && (
          <div className="pt-1">
            <label className="text-meta text-muted-foreground">默认评审标准（Rubric）：</label>
            <select
              className="ml-1.5 h-7 rounded-ctl border border-border bg-background px-2 text-meta"
              value={defaultRubricId}
              onChange={(e) => onDefaultRubricId(e.target.value)}
            >
              <option value="">跟随系统默认（合同与风险审查 7 项）</option>
              <option value="contract_answer_v1">contract_answer_v1（合同与法律风险 7 项）</option>
            </select>
          </div>
        )}
      </div>

      {/* 专属知识库与数据库 MCP 源（支持私有库 + 威科/聚法/企查查/天眼查/外部 MCP） */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <div className="text-small font-medium text-foreground">
            ⑤ 专属知识库 / 法律数据库（已选 {knowledgeBaseIds.length}）
          </div>
          {onOpenKbManager && (
            <button
              type="button"
              className="text-meta text-foreground underline hover:opacity-80"
              onClick={onOpenKbManager}
            >
              管理 / 新建知识库
            </button>
          )}
        </div>
        <p className="text-meta text-muted-foreground">
          可给不同 Bot 配不同数据源（如 A 配威科先行/企查查，B 配北大法宝 MCP/天眼查），或共享同一私有文档库。
        </p>
        {kbLoading && <p className="text-meta text-muted-foreground">正在加载知识库…</p>}
        <div className="grid max-h-36 grid-cols-1 gap-1.5 overflow-y-auto sm:grid-cols-2">
          {kbs.map((kb) => {
            const checked = knowledgeBaseIds.includes(kb.kb_id)
            return (
              <label
                key={kb.kb_id}
                className={`flex cursor-pointer items-center gap-1.5 rounded-ctl border px-2 py-1 text-meta ${
                  checked ? 'border-foreground bg-secondary/60 text-foreground' : 'border-border text-muted-foreground'
                }`}
                title={kb.description || kb.name}
              >
                <input type="checkbox" checked={checked} onChange={() => toggleKb(kb.kb_id)} />
                {kb.kb_type === 'mcp_source' ? (
                  <Database className="h-3 w-3 shrink-0" />
                ) : (
                  <FileText className="h-3 w-3 shrink-0" />
                )}
                <span className="truncate">{kb.name}</span>
              </label>
            )
          })}
        </div>
        <div className="flex flex-wrap items-center gap-1 pt-0.5 text-meta">
          <span className="text-muted-foreground">附加工具域收窄：</span>
          {KNOWLEDGE_SCOPE_OPTIONS.map((opt) => (
            <button
              key={opt.id || 'all'}
              type="button"
              onClick={() => onKnowledgeScope(opt.id)}
              className={`rounded-ctl border px-1.5 py-0.5 text-meta transition-colors ${
                knowledgeScope === opt.id
                  ? 'border-foreground bg-secondary font-medium text-foreground'
                  : 'border-border text-muted-foreground hover:bg-secondary/60'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      {/* 角色口径与技能 */}
      <div className="space-y-1.5">
        <label htmlFor="bot-instructions" className="text-small font-medium">
          ⑥ 角色定位与专业要求（选填，全引擎生效）
        </label>
        <div className="flex flex-wrap gap-1">
          {templates.map(([label, text]) => (
            <button
              key={label}
              type="button"
              className="rounded-ctl border border-border px-2 py-0.5 text-meta hover:bg-secondary"
              disabled={instructions.includes(text) || instructions.length + text.length + 1 > 4000}
              onClick={() => onInstructions([instructions, text].filter(Boolean).join('\n'))}
            >
              {label}
            </button>
          ))}
        </div>
        <textarea
          className="min-h-16 w-full resize-y rounded-ctl border border-border bg-background p-2 text-small"
          id="bot-instructions"
          value={instructions}
          maxLength={4000}
          placeholder="例如：作为对方代理律师，重点反驳诉讼时效与违约金过高主张，并标注出处。"
          onChange={(e) => onInstructions(e.target.value)}
        />
      </div>

      <div className="space-y-1">
        <p className="text-meta text-muted-foreground">优先技能 · 仅限当前已启用且生效的版本，最多 12 项。</p>
        {available.length > 0 && (
          <div className="grid max-h-24 grid-cols-2 gap-1.5 overflow-auto">
            {available.map((skill) => {
              const checked = skills.includes(skill.key)
              return (
                <label key={skill.key} className="flex items-center gap-1 text-meta" title={skill.description}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!checked && skills.length >= 12}
                    onChange={() =>
                      onSkills(checked ? skills.filter((key) => key !== skill.key) : [...skills, skill.key])
                    }
                  />
                  <span className="truncate">{skill.title || skill.name}</span>
                </label>
              )
            })}
          </div>
        )}
      </div>
    </section>
  )
}
