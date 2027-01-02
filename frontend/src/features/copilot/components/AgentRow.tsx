/**
 * 多选菜单里的一行：`[☑/☐] 名字（默认徽标） | [模型 ▾]`。
 *
 * ## 不再显示每家的一句介绍（2026-11-27）
 *
 * 这里原本在名字下面拉一行产品说明（`AgentBackendOption.description`）。八个后端
 * 叠在一张菜单里，那一行把行高翻倍、把菜单撑成一屏装不下的灰块，而且八句里有
 * 六句对做选择没有帮助。现在只留名字 + 徽标，说明改到行的 `title` 里（悬停可看）。
 *
 * **例外：不可用的行仍然显示 `reason`**——那不是介绍，是「为什么点不动」，
 * 藏起来只会让人以为功能坏了。
 *
 * 从 AnswerAgentMenu 拆出——行里同时有两件事（勾选、模型），加上不可用/满额两种
 * 置灰原因和默认徽标，塞回菜单外壳会把那个文件推过 350 行软红线，而它自己只剩
 * 触发器摘要与上限这些外壳职责。
 *
 * ## 「默认」徽标怎么说清是哪一家
 *
 * 右上会话级后端名改成标题后缀后，「本会话默认是谁」只剩这里能看出来。徽标取
 * 「名字 + `默认` chip」而不取「`默认 · 名字`」：名字就在左边一厘米处，再抄一遍
 * 会把行挤破（288px 的菜单还要塞无审批徽标与模型下拉）。
 *
 * 但这一行勾选区的 `aria-label` 会覆盖子元素名，屏幕上看得见的「默认」对屏幕阅读器
 * 是隐形的——所以默认那一行的无障碍名里直接带上「会话默认」，徽标再挂 `title`
 * 供悬停确认。（同一覆盖也让「无审批」徽标读不到，那是既有问题，不在本次收敛范围内。）
 *
 * ## 模型下拉与勾选框是**并列**的两个可点区域
 *
 * 按钮里套按钮是非法 HTML（浏览器会把内层甩出外层，点击行为随之错乱），所以行是
 * `div[role=option]`，里面两个真按钮：左侧勾选区（`aria-checked`）与右侧模型
 * 下拉。两个 area 的禁用理由不同（行不可用 / 没勾就不必选模型），所以各自算了
 * 再传下去。
 */

import { useState } from 'react'
import { Check } from 'lucide-react'

import { MAX_ANSWERS } from '../domain'
import type { KnowledgeBaseOut } from '../kb-types'
import type { AgentBackendOption } from '../types'
import { noApprovalWarn } from '../store/backends'
import { AgentModelPicker } from './AgentModelPicker'
import { NoApprovalBadge } from './NoApprovalBadge'

/** 左侧勾选区（视觉上 12px 见方，与 AnswerAgentMenu 的行口径一致：只画对勾不画方框） */
const CHECK_CLASS = 'mt-0.5 flex h-3 w-3 flex-none items-center justify-center'

/** 4 个内置角色预设：文案即注入系统提示的人设说明（空串 = 不发送 role 字段） */
const ANSWER_ROLE_PRESETS = [
  {
    id: 'our-lawyer',
    label: '我方律师',
    text: '你是**我方代理律师**：以维护我方当事人利益为出发点，重点找有利证据与抗辩理由，同时如实标出风险。',
  },
  {
    id: 'opposing-lawyer',
    label: '对方律师',
    text: '你是**对方代理律师**：站在对方立场反驳我方主张、挑我方证据与法律适用的漏洞，尽量找出最有力的反击点。',
  },
  {
    id: 'judge',
    label: '法官视角',
    text: '你是**审理本案的法官**：中立审慎，按证据与法律要件逐项分析，指出双方主张哪一方更可能被采纳及理由。',
  },
  {
    id: 'compliance',
    label: '法务合规',
    text: '你是**企业法务/合规顾问**：关注合规风险、交易安全、履约可行性与最坏情形，给出可落地的修改建议。',
  },
] as const

const CUSTOM_ROLE = '__custom__'

/** 5 个知识域（空串 = 不限制，不发送 knowledge_scope 字段） */
const ANSWER_SCOPE_PRESETS = [
  { id: 'cases', label: '案件卷宗' },
  { id: 'contracts', label: '合同' },
  { id: 'legal_research', label: '法规判例' },
  { id: 'web', label: '联网' },
  { id: 'documents', label: '文书模板' },
] as const

const SCOPE_TRIGGER_CLASS =
  'flex h-6 max-w-[96px] flex-none items-center gap-0.5 rounded-ctl border border-border bg-transparent px-1 text-meta text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground'

const ROLE_TRIGGER_CLASS =
  'flex h-6 max-w-[84px] flex-none items-center gap-0.5 rounded-ctl border border-border bg-transparent px-1 text-meta text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground'

/** 紧凑角色下拉 + 自定义输入（挂在已勾选行内，与模型下拉并列） */
function AgentRolePicker({
  label,
  value,
  disabled,
  disabledHint,
  onChange,
}: {
  label: string
  value: string
  disabled: boolean
  disabledHint: string
  onChange: (role: string) => void
}) {
  const preset = ANSWER_ROLE_PRESETS.find((p) => p.text === value)
  const [customMode, setCustomMode] = useState(false)
  const isCustom = customMode || (!!value && !preset)
  const [draft, setDraft] = useState(isCustom ? value : '')

  return (
    <div className="flex flex-none flex-col items-end gap-1">
      <div className="flex items-center gap-1">
        <select
          aria-label={`${label} 的角色`}
          className={`${ROLE_TRIGGER_CLASS} ${disabled ? 'cursor-not-allowed opacity-55' : ''}`}
          disabled={disabled}
          title={disabled ? disabledHint : `指定 ${label} 本轮的思考角色（注入系统提示）`}
          data-testid={`agent-role-${label}`}
          value={isCustom ? CUSTOM_ROLE : (preset?.id ?? '')}
          onChange={(e) => {
            const next = e.target.value
            if (next === CUSTOM_ROLE) {
              setCustomMode(true)
              setDraft(preset ? '' : value)
              if (preset) onChange('')
              return
            }
            setCustomMode(false)
            const chosen = ANSWER_ROLE_PRESETS.find((p) => p.id === next)
            onChange(chosen?.text ?? '')
          }}
        >
          <option value="">角色</option>
          {ANSWER_ROLE_PRESETS.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
          <option value={CUSTOM_ROLE}>自定义…</option>
        </select>
      </div>
      {isCustom && (
        <input
          type="text"
          aria-label={`${label} 的自定义角色`}
          className="h-6 w-28 rounded-ctl border border-border bg-transparent px-1 text-meta text-foreground"
          disabled={disabled}
          placeholder="输入角色说明…"
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value)
            onChange(e.target.value)
          }}
        />
      )}
    </div>
  )
}

export function AgentRow({
  option,
  picked,
  isDefault,
  blockedByLimit,
  model,
  role = '',
  scope = '',
  kbIds = [],
  knowledgeBases = [],
  onToggle,
  onSelectModel,
  onSelectRole,
  onSelectScope,
  onSelectKbIds,
  onLogin,
  onRegisterPlatform,
}: {
  option: AgentBackendOption
  /** 这一行是否已勾选 */
  picked: boolean
  /** 是否是会话默认后端（名字后面挂「默认」徽标） */
  isDefault: boolean
  /** 已选满且这一行没被选中：点不动 */
  blockedByLimit: boolean
  /** 这一行已指定的模型（空串 = 未指定，用 `option.default_model` 预填） */
  model: string
  /** 这一行已指定的角色注入文本（空串 = 未指定） */
  role?: string
  /** 这一行已指定的知识域（空串 = 不限制） */
  scope?: string
  /** 这一行已绑定的知识库 UUID 列表 */
  kbIds?: string[]
  /** 可选知识库清单（私有文档库 + 外部数据库 MCP 源） */
  knowledgeBases?: KnowledgeBaseOut[]
  onToggle: (kind: string) => void
  onSelectModel: (kind: string, model: string) => void
  /** 给这一栏指定角色（空串 = 取消指定）；缺省不渲染角色选择（兼容只读/旧调用方） */
  onSelectRole?: (kind: string, role: string) => void
  /** 给这一栏指定知识域（空串 = 不限制）；缺省不渲染知识域选择 */
  onSelectScope?: (kind: string, scope: string) => void
  /** 给这一栏设置知识库列表 */
  onSelectKbIds?: (kind: string, kbIds: string[]) => void
  /** 这一行需要登录时（`option.action === 'login'`）点「登录」的回调 */
  onLogin?: (kind: string) => void
  /** 模型列表底部的「接入我的模型」（目前只有 qoder 用得到） */
  onRegisterPlatform?: () => void
}) {
  const blocked = !option.available || blockedByLimit
  // 徽标会被这个 aria-label 盖掉，所以「默认」必须并进无障碍名，不能只靠视力
  const checkboxName = isDefault ? `${option.label}，会话默认` : option.label
  const title = !option.available
    ? option.reason
    : blockedByLimit
      ? `最多同时问 ${MAX_ANSWERS} 个 AI`
      : option.description

  return (
    <div
      role="option"
      aria-selected={picked}
      aria-disabled={blocked}
      data-testid={`agent-row-${option.kind}`}
      className={`flex w-full items-center gap-1.5 rounded-ctl px-2 py-1 transition-colors ${
        blocked ? 'opacity-55' : 'hover:bg-secondary'
      } ${picked ? 'bg-secondary/60' : ''}`}
    >
      <button
        type="button"
        className={`flex min-w-0 flex-1 items-start gap-1.5 text-left ${blocked ? 'cursor-not-allowed' : ''}`}
        disabled={blocked}
        aria-label={checkboxName}
        aria-checked={picked}
        role="checkbox"
        // 勾选只改这一行的状态，不收起菜单：勾完往往还要在同一行选模型
        onClick={() => onToggle(option.kind)}
        title={title}
      >
        <span className={CHECK_CLASS}>{picked && <Check className="h-3 w-3 text-foreground" aria-hidden />}</span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-small font-medium text-foreground">
            {option.label}
            {isDefault && (
              <span
                className="ml-1 rounded-tag border border-border px-1 text-micro font-normal text-muted-foreground"
                title={`会话默认 AI：${option.label}（本轮不选任何 AI 时由它单独作答）`}
              >
                默认
              </span>
            )}
            {/* 没有审批闸门必须在**勾选之前**就看到：勾上它等于放弃高危工具的人工确认 */}
            {noApprovalWarn(option) && <NoApprovalBadge className="ml-1" />}
          </span>
          {/* 只有「点不动」时才占第二行：介绍文案已取消（见文件头），原因必须留着 */}
          {!option.available && option.reason && (
            <span className="block truncate text-meta leading-snug text-muted-foreground" title={title}>
              {option.reason}
            </span>
          )}
        </span>
      </button>
      {/* 需要登录的行给一个**真按得动**的入口：只置灰不给动作，用户唯一的结论是
          「这个功能坏了」。按钮文案说清登的是哪一家（`action_label` 由后端给）。 */}
      {option.action === 'login' && onLogin && (
        <button
          type="button"
          onClick={() => onLogin(option.kind)}
          data-testid={`agent-login-${option.kind}`}
          className="flex-none rounded-ctl border border-border px-1.5 py-0.5 text-meta text-foreground hover:bg-secondary"
          title={option.action_label || `登录 ${option.label}`}
        >
          {option.action_label || `登录 ${option.label}`}
        </button>
      )}
      {/* 模型下拉只在**勾上之后**出现：未勾的行它只是一个「置灰的按钮」，却把每行
          挤掉约 140px 宽与一行高度——8 个后端时整张菜单就是密密麻麻的灰块。
          勾选是「这一轮要问它」，模型是「它用哪个」，顺序本来就该是先勾后配。 */}
      {picked && (
        <AgentModelPicker
          models={option.models ?? []}
          // 「清单过期 / 多旧」全部由后端给（TTL 真相在 qoder_models.py），这一层只透传
          modelsStale={option.models_stale}
          modelsAgeSeconds={option.models_age_seconds}
          value={model}
          defaultModel={option.default_model ?? ''}
          label={option.label}
          disabled={!option.available}
          disabledHint={option.reason || '该后端当前不可用'}
          onChange={(next) => onSelectModel(option.kind, next)}
          onRegisterPlatform={onRegisterPlatform}
        />
      )}
      {picked && onSelectRole && (
        <AgentRolePicker
          label={option.label}
          value={role}
          disabled={!option.available}
          disabledHint={option.reason || '该后端当前不可用'}
          onChange={(next) => onSelectRole(option.kind, next)}
        />
      )}
      {picked && onSelectScope && (
        <select
          aria-label={`${option.label} 的知识域`}
          className={`${SCOPE_TRIGGER_CLASS} ${!option.available ? 'cursor-not-allowed opacity-55' : ''}`}
          disabled={!option.available}
          title={!option.available ? option.reason || '该后端当前不可用' : `指定 ${option.label} 本轮的知识域`}
          data-testid={`agent-scope-${option.kind}`}
          value={scope}
          onChange={(e) => onSelectScope(option.kind, e.target.value)}
        >
          <option value="">不限制</option>
          {ANSWER_SCOPE_PRESETS.map((preset) => (
            <option key={preset.id} value={preset.id}>
              {preset.label}
            </option>
          ))}
        </select>
      )}
      {picked && onSelectKbIds && knowledgeBases.length > 0 && (
        <select
          aria-label={`${option.label} 的知识库`}
          className={`${SCOPE_TRIGGER_CLASS} ${!option.available ? 'cursor-not-allowed opacity-55' : ''}`}
          disabled={!option.available}
          title="为本栏指定专属知识库或法律数据库（如威科/聚法/企查查/天眼查/私有库）"
          data-testid={`agent-kb-${option.kind}`}
          value={kbIds[0] ?? ''}
          onChange={(e) => onSelectKbIds(option.kind, e.target.value ? [e.target.value] : [])}
        >
          <option value="">知识库</option>
          {knowledgeBases.map((kb) => (
            <option key={kb.kb_id} value={kb.kb_id}>
              {kb.name}
            </option>
          ))}
        </select>
      )}
    </div>
  )
}
