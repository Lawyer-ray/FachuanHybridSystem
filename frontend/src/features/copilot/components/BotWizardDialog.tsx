/**
 * 新建 Bot 向导：一屏滚动的三步——谁干活 / 它管哪儿 / 什么时候问你。
 *
 * ## 为什么是一屏滚动而不是三步分页
 *
 * Bot 填的是四件事（后端 + 模型、范围、审批档位、名字），一屏就能看完。分页会把
 * 「我已经填过什么」藏起来：律师在第三步想回头改模型，得先点两次「上一步」，
 * 再点两次「下一步」，中途还可能把已填的名字弄丢。一屏滚动没有这个状态机。
 *
 * ## 步骤 2 为什么只有三档（没有「全部项目」）
 *
 * 范围的真相在后端 `AgentBot.ScopeOrigin`：只有 `global` / `contract` / `case`
 * 三个值，且 `services/bot_service._validated_scope` 明确要求 `contract` / `case`
 * 必须带 id、`global` 不许带 id。所以「跨全部项目的 Bot」在库里**无法表达**——
 * 界面上留一个选了必然 400 的选项，等于让律师反复点一个坏掉的东西。
 *
 * ## 项目 / 案件怎么选
 *
 * TODO：接项目/案件选择器。仓库里没有「列出我的项目/案件」的接口（`agent/*` 之外
 * 也没有现成的清单查询），所以这里只收 id 输入框；有接口后把 `scopeRefText`
 * 那一块换成下拉，`parseScopeRefId` 与提交逻辑不用动。
 *
 * ## 模型为什么可以「不指定」
 *
 * `BotIn.model` 省略 = 该后端的默认模型（服务端解析，前端不猜模型名），所以
 * 下拉首项是「默认模型」= 空值，这时**不发** `model` 字段——不补空串、不补 null
 * 去冒充「未设置」（见 `bot-types.ts` 的 `BotIn` 注释）。
 */

import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { createBot } from '../bot-api'
import {
  APPROVAL_TIERS,
  APPROVAL_TIER_LABEL,
  SCOPE_ORIGIN_LABEL,
  SCOPE_ORIGINS,
  type ApprovalTier,
  type BotOut,
  type BotScopeOrigin,
} from '../types'
import { useCopilot } from '../store'
import { noApprovalWarn } from '../store/backends'
import { BotProfession } from './BotProfession'

/** 名字上限：后端 `AgentBot.name` 的 `max_length=60` */
const NAME_MAX_CHARS = 60

/**
 * 步骤 2 的选项文案。
 *
 * 不复用 `SCOPE_ORIGIN_LABEL`（全局 / 项目 / 案件）：那是清单徽标里的**名词**，
 * 而单选题要回答的是「管到哪儿」，三个选项必须读出「全部 vs 某一个」的对比。
 * 取值顺序仍用 `SCOPE_ORIGINS`——枚举只写一份。
 */
const SCOPE_CHOICE_LABEL: Record<BotScopeOrigin, string> = {
  global: '全部',
  contract: '单个项目',
  case: '单个案件',
}

/**
 * 范围 id 输入框 → `scope_ref_id`。
 *
 * 后端 `_validated_scope` 只收正整数（`ref_id <= 0` 与非法类型都拒绝），所以这里
 * 先按同一口径归一：空 / 非整数 / 非正数一律 `null`，交给「创建」按钮去禁用。
 */
function parseScopeRefId(text: string): number | null {
  const raw = text.trim()
  if (!raw) return null
  const value = Number(raw)
  return Number.isInteger(value) && value > 0 ? value : null
}

export interface BotWizardDialogProps {
  open: boolean
  onClose: () => void
  /** 创建成功：把新 bot 交给调用方（通常等于选中它） */
  onCreated: (bot: BotOut) => void
  /** 预填范围（从当前业务上下文来：case → 'case'，contract → 'contract'，否则 'global'） */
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
  // 后端清单沿用宿主预加载的 GET /agent/backends。
  const backends = useCopilot((s) => s.backends)

  const [agentKind, setAgentKind] = useState('')
  const [model, setModel] = useState('')
  const [scopeOrigin, setScopeOrigin] = useState<BotScopeOrigin>(defaultScopeOrigin)
  const [scopeRefText, setScopeRefText] = useState(defaultScopeRefId == null ? '' : String(defaultScopeRefId))
  const [approvalTier, setApprovalTier] = useState<ApprovalTier>('ask_risky')
  const [name, setName] = useState('')
  const [instructions, setInstructions] = useState('')
  const [skills, setSkills] = useState<string[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  // 每次打开都按调用方给的业务上下文重来一遍：半截草稿留到下一次，就会出现
  // 「在 A 合同的页面建了一个挂着 B 合同 id 的 Bot」这种没人看得懂的错。
  useEffect(() => {
    if (!open) return
    setAgentKind('')
    setModel('')
    setScopeOrigin(defaultScopeOrigin)
    setScopeRefText(defaultScopeRefId == null ? '' : String(defaultScopeRefId))
    setApprovalTier('ask_risky')
    setName('')
    setInstructions('')
    setSkills([])
    setSubmitting(false)
    setError('')
  }, [open, defaultScopeOrigin, defaultScopeRefId])

  const selected = backends.find((option) => option.kind === agentKind)
  const refId = parseScopeRefId(scopeRefText)
  // `global` 不带 id，另两档必须带（与后端 `_validated_scope` 同一条规则）
  const needsRef = scopeOrigin !== 'global'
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
        agent_kind: agentKind,
        // 只有选过具体模型才发：省略 = 后端默认模型
        ...(model ? { model } : {}),
        scope_origin: scopeOrigin,
        ...(needsRef && refId !== null ? { scope_ref_id: refId } : {}),
        approval_tier: approvalTier,
        ...(agentKind === 'pydantic-ai' && instructions.trim() ? { instructions: instructions.trim() } : {}),
        ...(agentKind === 'pydantic-ai' && skills.length ? { skills } : {}),
      })
      onCreated(bot)
      onClose()
    } catch (e) {
      // 后端的 409 重名 / 400 范围不合法都带人话（`errMessage` 依次取 message / error / detail）
      setError(errMessage(e, '请稍后重试'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogContent className="max-h-[calc(var(--app-vh)*90)] overflow-y-auto sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>新建 Bot</DialogTitle>
          <DialogDescription>一套「谁干活 + 它管哪儿 + 什么时候问你」的存档，建好后可以随时改。</DialogDescription>
        </DialogHeader>

        <div className="max-h-[calc(var(--app-vh)*60)] space-y-4 overflow-y-auto pr-1">
          {/* ① 谁干活 */}
          <section aria-labelledby="bot-wizard-step-agent" className="space-y-1.5">
            <h3 id="bot-wizard-step-agent" className="text-small font-medium text-foreground">
              ① 谁干活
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
                          // 不可用的后端选了要等建完才发现跑不起来（`agent_kind` 建完不能换）
                          disabled={!option.available}
                          onChange={() => {
                            setAgentKind(option.kind)
                            // 各后端 `models` 不同：换后端后旧模型名留在另一个后端上是废值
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
                        {/* 模型清单为空 = 整枚下拉消失（后端没上线该字段 / 没配可选模型） */}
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
                      {/* 没有人工审批卡是合规信息：选它的那一刻就要说清，不能等出事再说 */}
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
            <div role="radiogroup" aria-labelledby="bot-wizard-step-scope" className="space-y-1">
              {SCOPE_ORIGINS.map((origin) => (
                <div key={origin} className="flex items-center gap-1.5">
                  <input
                    id={`bot-wizard-scope-${origin}`}
                    type="radio"
                    name="bot-wizard-scope"
                    value={origin}
                    checked={scopeOrigin === origin}
                    onChange={() => setScopeOrigin(origin)}
                    className="mt-0.5"
                  />
                  <label htmlFor={`bot-wizard-scope-${origin}`} className="text-small text-foreground">
                    {SCOPE_CHOICE_LABEL[origin]}
                  </label>
                </div>
              ))}
            </div>
            {needsRef && (
              <div className="space-y-1 pl-5">
                {/* TODO：接项目/案件选择器（仓库里还没有「列出我的项目/案件」的接口，先只收 id） */}
                <Input
                  aria-label={`${SCOPE_ORIGIN_LABEL[scopeOrigin]} id`}
                  value={scopeRefText}
                  onChange={(e) => setScopeRefText(e.target.value)}
                  inputMode="numeric"
                  placeholder={`${SCOPE_ORIGIN_LABEL[scopeOrigin]} id（数字）`}
                  className="h-7 w-40 text-small"
                />
                {missingRef && (
                  <p className="text-meta text-muted-foreground">请填写{SCOPE_ORIGIN_LABEL[scopeOrigin]} id</p>
                )}
              </div>
            )}
          </section>

          {/* ③ 什么时候问你 */}
          <section aria-labelledby="bot-wizard-step-approval" className="space-y-1.5">
            <h3 id="bot-wizard-step-approval" className="text-small font-medium text-foreground">
              ③ 什么时候问你
            </h3>
            <div role="radiogroup" aria-labelledby="bot-wizard-step-approval" className="space-y-1">
              {APPROVAL_TIERS.map((tier) => (
                <div key={tier} className="flex items-center gap-1.5">
                  <input
                    id={`bot-wizard-tier-${tier}`}
                    type="radio"
                    name="bot-wizard-tier"
                    value={tier}
                    checked={approvalTier === tier}
                    onChange={() => setApprovalTier(tier)}
                    className="mt-0.5"
                  />
                  <label htmlFor={`bot-wizard-tier-${tier}`} className="text-small text-foreground">
                    {APPROVAL_TIER_LABEL[tier]}
                  </label>
                </div>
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
                placeholder="例如：建设工程合同审查"
                className="h-8 text-body"
              />
            </div>
          </section>
          {agentKind === 'pydantic-ai' && (
            <BotProfession instructions={instructions} skills={skills} onInstructions={setInstructions} onSkills={setSkills} />
          )}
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
  )
}
