/**
 * 新建 Bot 向导：一屏滚动配置「引擎与模型 / 适用范围 / 审批档位 / 岗位与知识库 / 角色口径」。
 */

import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { createBot } from '../bot-api'
import { fetchScopeOptions } from '../kb-api'
import {
  APPROVAL_TIERS,
  APPROVAL_TIER_LABEL,
  SCOPE_ORIGIN_LABEL,
  SCOPE_ORIGINS,
  type ApprovalTier,
  type BotOut,
  type BotScopeOrigin,
  type BotStageRole,
  type ScopeOptionOut,
} from '../types'
import { useCopilot } from '../store'
import { noApprovalWarn } from '../store/backends'
import { BotProfession } from './BotProfession'
import { KnowledgeBaseDialog } from './kb/KnowledgeBaseDialog'

const NAME_MAX_CHARS = 60

const SCOPE_CHOICE_LABEL: Record<BotScopeOrigin, string> = {
  global: '全部',
  contract: '单个项目',
  case: '单个案件',
}

function parseScopeRefId(text: string): number | null {
  const raw = text.trim()
  if (!raw) return null
  const value = Number(raw)
  return Number.isInteger(value) && value > 0 ? value : null
}

export interface BotWizardDialogProps {
  open: boolean
  onClose: () => void
  onCreated: (bot: BotOut) => void
  defaultScopeOrigin?: 'global' | 'contract' | 'case'
  defaultScopeRefId?: number | null
}

export function BotWizardDialog({
  open,
  onClose,
  onCreated,
  defaultScopeOrigin = 'global',
  defaultScopeRefId = null,
}: BotWizardDialogProps) {
  const backends = useCopilot((s) => s.backends)

  const [agentKind, setAgentKind] = useState('')
  const [model, setModel] = useState('')
  const [scopeOrigin, setScopeOrigin] = useState<BotScopeOrigin>(defaultScopeOrigin)
  const [scopeRefText, setScopeRefText] = useState(defaultScopeRefId == null ? '' : String(defaultScopeRefId))
  const [approvalTier, setApprovalTier] = useState<ApprovalTier>('ask_risky')
  const [stageRole, setStageRole] = useState<BotStageRole>('producer')
  const [knowledgeScope, setKnowledgeScope] = useState('')
  const [knowledgeBaseIds, setKnowledgeBaseIds] = useState<string[]>([])
  const [defaultRubricId, setDefaultRubricId] = useState('')
  const [name, setName] = useState('')
  const [instructions, setInstructions] = useState('')
  const [skills, setSkills] = useState<string[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [kbManagerOpen, setKbManagerOpen] = useState(false)

  useEffect(() => {
    if (!open) return
    setAgentKind('')
    setModel('')
    setScopeOrigin(defaultScopeOrigin)
    setScopeRefText(defaultScopeRefId == null ? '' : String(defaultScopeRefId))
    setApprovalTier('ask_risky')
    setStageRole('producer')
    setKnowledgeScope('')
    setKnowledgeBaseIds([])
    setDefaultRubricId('')
    setName('')
    setInstructions('')
    setSkills([])
    setSubmitting(false)
    setError('')
  }, [open, defaultScopeOrigin, defaultScopeRefId])

  const needsRef = scopeOrigin !== 'global'
  const [scopeOptions, setScopeOptions] = useState<ScopeOptionOut[]>([])
  useEffect(() => {
    if (!open || scopeOrigin === 'global') {
      setScopeOptions([])
      return
    }
    let cancelled = false
    void fetchScopeOptions(scopeOrigin)
      .then((rows) => {
        if (!cancelled) setScopeOptions(rows ?? [])
      })
      .catch(() => {
        if (!cancelled) setScopeOptions([])
      })
    return () => {
      cancelled = true
    }
  }, [open, needsRef, scopeOrigin])

  const selected = backends.find((option) => option.kind === agentKind)
  const refId = parseScopeRefId(scopeRefText)
  const missingRef = needsRef && refId === null
  const trimmedName = name.trim()
  const canCreate = Boolean(trimmedName) && Boolean(selected) && !missingRef && !submitting

  const submit = async () => {
    if (!canCreate) return
    setSubmitting(true)
    setError('')
    try {
      const bot = await createBot({
        name: trimmedName,
        ...(stageRole !== 'producer' ? { stage_role: stageRole } : {}),
        agent_kind: agentKind,
        ...(model ? { model } : {}),
        scope_origin: scopeOrigin,
        ...(needsRef && refId !== null ? { scope_ref_id: refId } : {}),
        approval_tier: stageRole === 'reviewer' ? 'observe_only' : approvalTier,
        ...(knowledgeScope ? { knowledge_scope: knowledgeScope } : {}),
        ...(knowledgeBaseIds.length ? { knowledge_base_ids: knowledgeBaseIds } : {}),
        ...(defaultRubricId ? { default_rubric_id: defaultRubricId } : {}),
        ...(instructions.trim() ? { instructions: instructions.trim() } : {}),
        ...(skills.length ? { skills } : {}),
      })
      onCreated(bot)
      onClose()
    } catch (e) {
      setError(errMessage(e, '请稍后重试'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
        <DialogContent className="max-h-[calc(var(--app-vh)*90)] overflow-y-auto sm:max-w-[600px]">
          <DialogHeader>
            <DialogTitle>新建专业 Bot</DialogTitle>
            <DialogDescription>
              一套「引擎/模型 + 专属知识库 + 角色定位 + 审批档位」的数字律师档案，可单兵使用也可编入前店后厂协作组。
            </DialogDescription>
          </DialogHeader>

          <div className="max-h-[calc(var(--app-vh)*64)] space-y-4 overflow-y-auto pr-1">
            {/* ① 谁干活 */}
            <section aria-labelledby="bot-wizard-step-agent" className="space-y-1.5">
              <h3 id="bot-wizard-step-agent" className="text-small font-medium text-foreground">
                ① 谁干活（运行引擎与 LLM 模型）
              </h3>
              {backends.length === 0 ? (
                <p className="text-meta text-muted-foreground">正在获取后端清单；若未出现，请在 AI 菜单重试。</p>
              ) : (
                <div role="radiogroup" aria-labelledby="bot-wizard-step-agent" className="space-y-1">
                  {backends.map((option) => {
                    const picked = option.kind === agentKind
                    const models = option.models ?? []
                    return (
                      <div
                        key={option.kind}
                        data-testid={`bot-wizard-agent-${option.kind}`}
                        className={`rounded-ctl px-2 py-1 ${picked ? 'bg-secondary/60' : 'hover:bg-secondary'} ${
                          option.available ? '' : 'opacity-55'
                        }`}
                      >
                        <div className="flex items-center gap-1.5">
                          <input
                            id={`bot-wizard-agent-${option.kind}`}
                            type="radio"
                            name="bot-wizard-agent"
                            value={option.kind}
                            checked={picked}
                            disabled={!option.available}
                            onChange={() => {
                              setAgentKind(option.kind)
                              setModel('')
                            }}
                            className="mt-0.5"
                          />
                          <label
                            htmlFor={`bot-wizard-agent-${option.kind}`}
                            className="min-w-0 flex-1 truncate text-small font-medium text-foreground"
                          >
                            {option.label}
                          </label>
                          {picked && models.length > 0 && (
                            <select
                              aria-label={`${option.label} 使用的模型`}
                              value={model}
                              onChange={(e) => setModel(e.target.value)}
                              className="h-7 max-w-[180px] flex-none rounded-ctl border border-border bg-card px-1 text-meta"
                            >
                              <option value="">默认模型</option>
                              {models.map((m) => (
                                <option key={m} value={m}>
                                  {m}
                                </option>
                              ))}
                            </select>
                          )}
                        </div>
                        {!option.available && option.reason && (
                          <p className="truncate pl-5 text-meta text-muted-foreground" title={option.reason}>
                            {option.reason}
                          </p>
                        )}
                        {picked && noApprovalWarn(option) && (
                          <p className="pl-5 text-meta text-muted-foreground">
                            这个后端没有人工审批卡（高危调用仍由 MCP 闸门拦下）
                          </p>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </section>

            {/* ② 它管哪儿 */}
            <section aria-labelledby="bot-wizard-step-scope" className="space-y-1.5">
              <h3 id="bot-wizard-step-scope" className="text-small font-medium text-foreground">
                ② 它管哪儿
              </h3>
              <div role="radiogroup" aria-labelledby="bot-wizard-step-scope" className="flex flex-wrap gap-3">
                {SCOPE_ORIGINS.map((origin) => (
                  <label key={origin} className="flex items-center gap-1.5 text-small text-foreground">
                    <input
                      id={`bot-wizard-scope-${origin}`}
                      type="radio"
                      name="bot-wizard-scope"
                      value={origin}
                      checked={scopeOrigin === origin}
                      onChange={() => setScopeOrigin(origin)}
                    />
                    {SCOPE_CHOICE_LABEL[origin]}
                  </label>
                ))}
              </div>
              {needsRef && (
                <div className="flex flex-wrap items-center gap-2 pl-1">
                  {scopeOptions.length > 0 && (
                    <select
                      aria-label={`选择${SCOPE_ORIGIN_LABEL[scopeOrigin]}`}
                      className="h-7 min-w-[200px] flex-1 rounded-ctl border border-border bg-card px-2 text-small"
                      value={refId ? String(refId) : ''}
                      onChange={(e) => setScopeRefText(e.target.value)}
                    >
                      <option value="">从列表选择{SCOPE_ORIGIN_LABEL[scopeOrigin]}…</option>
                      {scopeOptions.map((opt) => (
                        <option key={opt.id} value={String(opt.id)}>
                          {opt.title}（#{opt.id}）
                        </option>
                      ))}
                    </select>
                  )}
                  <Input
                    aria-label={`${SCOPE_ORIGIN_LABEL[scopeOrigin]} id`}
                    value={scopeRefText}
                    onChange={(e) => setScopeRefText(e.target.value)}
                    inputMode="numeric"
                    placeholder={`${SCOPE_ORIGIN_LABEL[scopeOrigin]} id（数字）`}
                    className="h-7 w-36 text-small"
                  />
                  {missingRef && (
                    <p className="w-full text-meta text-muted-foreground">
                      请填写{SCOPE_ORIGIN_LABEL[scopeOrigin]} id
                    </p>
                  )}
                </div>
              )}
            </section>

            {/* ③ 什么时候问你 + 名字 */}
            <section aria-labelledby="bot-wizard-step-approval" className="space-y-1.5">
              <h3 id="bot-wizard-step-approval" className="text-small font-medium text-foreground">
                ③ 什么时候问你 & 命名
              </h3>
              <div role="radiogroup" aria-labelledby="bot-wizard-step-approval" className="flex flex-wrap gap-3">
                {APPROVAL_TIERS.map((tier) => (
                  <label key={tier} className="flex items-center gap-1.5 text-small text-foreground">
                    <input
                      id={`bot-wizard-tier-${tier}`}
                      type="radio"
                      name="bot-wizard-tier"
                      value={tier}
                      checked={(stageRole === 'reviewer' ? 'observe_only' : approvalTier) === tier}
                      disabled={stageRole === 'reviewer' && tier !== 'observe_only'}
                      onChange={() => setApprovalTier(tier)}
                    />
                    {APPROVAL_TIER_LABEL[tier]}
                  </label>
                ))}
              </div>
              <div className="space-y-1 pt-1">
                <label htmlFor="bot-wizard-name" className="block text-small text-foreground">
                  名字（必填，最多 {NAME_MAX_CHARS} 字）
                </label>
                <Input
                  id="bot-wizard-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={NAME_MAX_CHARS}
                  placeholder="例如：威科合同风控官 / 企查查尽调专家 / 质控评审官"
                  className="h-8 text-body"
                />
              </div>
            </section>

            <BotProfession
              stageRole={stageRole}
              knowledgeScope={knowledgeScope}
              knowledgeBaseIds={knowledgeBaseIds}
              defaultRubricId={defaultRubricId}
              instructions={instructions}
              skills={skills}
              onStageRole={(role) => {
                setStageRole(role)
                if (role === 'reviewer') setApprovalTier('observe_only')
              }}
              onKnowledgeScope={setKnowledgeScope}
              onKnowledgeBaseIds={setKnowledgeBaseIds}
              onDefaultRubricId={setDefaultRubricId}
              onInstructions={setInstructions}
              onSkills={setSkills}
              onOpenKbManager={() => setKbManagerOpen(true)}
            />
          </div>

          {error && (
            <p role="alert" className="text-meta text-destructive">
              创建失败：{error}
            </p>
          )}

          <DialogFooter>
            <Button variant="ghost" onClick={onClose} disabled={submitting}>
              取消
            </Button>
            <Button onClick={() => void submit()} disabled={!canCreate}>
              {submitting ? '创建中…' : '创建'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {kbManagerOpen && (
        <KnowledgeBaseDialog open={kbManagerOpen} onClose={() => setKbManagerOpen(false)} />
      )}
    </>
  )
}
