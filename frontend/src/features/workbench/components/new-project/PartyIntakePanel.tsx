import { Check, Loader2 } from 'lucide-react'

import { Button } from '@/components/ui/button'

import type { PartyEntityType, PartyIntakeRow, PartyIntakeSide } from './use-party-intake'

/**
 * 多当事人文书识别后的可编辑多方预览面板。
 *
 * 只做展示 + 收集律师决定：每行是否纳入、我方/对方（手选）、可编辑主体信息；
 * 企业信息补全结果只给出建议值（可改），已有档案灰显只读（提交时带 clientId 复用，
 * 不重复新建）。确认后由上层把选中行整批写入当事人名册。
 */

const ENTITY_LABELS: Readonly<Record<PartyEntityType, string>> = {
  natural: '自然人',
  legal: '法人',
  non_legal_org: '非法人组织',
}

const ARCHIVE_BADGE: Readonly<Record<PartyIntakeRow['archiveKind'], string>> = {
  existing: '已有档案 · 直接复用（不重复新建）',
  enriched: '已自动补全',
  not_found: '未查到企业信息，可手动填写',
  natural: '自然人',
}

const INPUT =
  'w-full rounded-tag border border-border-light bg-background px-1.5 py-1 text-meta text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-primary disabled:bg-secondary disabled:text-muted-foreground'

function SideToggle({
  row,
  onSide,
}: {
  row: PartyIntakeRow
  onSide: (id: string, side: PartyIntakeSide) => void
}) {
  const option = (side: PartyIntakeSide, label: string) => {
    const active = row.side === side
    return (
      <button
        key={side}
        type="button"
        aria-pressed={active}
        aria-label={`${row.name} 选${label}`}
        className={`rounded-tag px-2 py-0.5 text-meta ${
          active ? 'bg-primary text-primary-foreground' : 'bg-secondary text-muted-foreground hover:text-foreground'
        }`}
        onClick={() => onSide(row.id, side)}
      >
        {label}
      </button>
    )
  }
  return (
    <div className="flex flex-none items-center gap-0.5">
      {option('PRINCIPAL', '我方')}
      {option('OPPOSING', '对方')}
    </div>
  )
}

function PartyRow({
  row,
  onToggle,
  onSide,
  onChange,
}: {
  row: PartyIntakeRow
  onToggle: (id: string, included: boolean) => void
  onSide: (id: string, side: PartyIntakeSide) => void
  onChange: (id: string, patch: Partial<PartyIntakeRow>) => void
}) {
  const locked = row.archiveKind === 'existing'
  const natural = row.entityType === 'natural'
  const badge = ARCHIVE_BADGE[row.archiveKind]
  const badgeText = row.archiveKind === 'enriched' && row.provider ? `${badge} · 来源 ${row.provider}` : badge

  return (
    <div
      className={`flex flex-col gap-1.5 rounded-panel border border-border-light p-2 ${
        row.included ? '' : 'opacity-50'
      }`}
    >
      <div className="flex items-center gap-2">
        <label className="flex flex-none items-center gap-1 text-meta">
          <input
            type="checkbox"
            aria-label={`纳入 ${row.name}`}
            checked={row.included}
            onChange={(e) => onToggle(row.id, e.target.checked)}
          />
          纳入
        </label>
        <span className="min-w-0 flex-1 truncate text-small font-[600] text-secondary-foreground">{row.name}</span>
        <SideToggle row={row} onSide={onSide} />
        {row.sideManual && <span className="flex-none text-micro text-muted-foreground">手选</span>}
      </div>

      <div className="flex flex-wrap items-center gap-1.5 text-meta text-muted-foreground">
        <span
          className={`rounded-tag px-1.5 py-[1px] text-micro ${
            row.archiveKind === 'existing' || row.archiveKind === 'enriched'
              ? 'bg-status-green-bg text-status-green-fg'
              : 'bg-secondary'
          }`}
        >
          {badgeText}
        </span>
        {row.rawStatus && <span>原文地位：{row.rawStatus}</span>}
        {row.legalStatus && <span>· {row.legalStatus}</span>}
      </div>

      {row.agents.length > 0 && (
        <p className="text-meta text-muted-foreground">
          代理人：
          {row.agents
            .map((a) => `${a.name}${a.role ? `（${a.role}）` : ''}${a.firm ? ` ${a.firm}` : ''}`)
            .join('；')}
        </p>
      )}

      {row.included && (
        <div className="grid grid-cols-2 gap-1.5">
          <label className="flex flex-col gap-0.5 text-micro text-muted-foreground">
            主体类型
            <select
              aria-label={`${row.name} 主体类型`}
              className={INPUT}
              value={row.entityType}
              onChange={(e) => onChange(row.id, { entityType: e.target.value as PartyEntityType })}
            >
              {(Object.keys(ENTITY_LABELS) as PartyEntityType[]).map((value) => (
                <option key={value} value={value}>
                  {ENTITY_LABELS[value]}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-0.5 text-micro text-muted-foreground">
            {natural ? '证件号' : '证件号 / 统一社会信用代码'}
            <input
              aria-label={`${row.name} 证件号`}
              className={INPUT}
              value={row.idNumber}
              disabled={locked}
              onChange={(e) => onChange(row.id, { idNumber: e.target.value })}
            />
          </label>
          <label className="flex flex-col gap-0.5 text-micro text-muted-foreground">
            住所地
            <input
              aria-label={`${row.name} 住所地`}
              className={INPUT}
              value={row.address}
              disabled={locked}
              onChange={(e) => onChange(row.id, { address: e.target.value })}
            />
          </label>
          {!natural && (
            <label className="flex flex-col gap-0.5 text-micro text-muted-foreground">
              法定代表人
              <input
                aria-label={`${row.name} 法定代表人`}
                className={INPUT}
                value={row.legalRepresentative}
                disabled={locked}
                onChange={(e) => onChange(row.id, { legalRepresentative: e.target.value })}
              />
            </label>
          )}
        </div>
      )}
    </div>
  )
}

export function PartyIntakePanel({
  rows,
  meta,
  enriching,
  selectedCount,
  onToggle,
  onSide,
  onChange,
  onConfirm,
  onCancel,
}: {
  rows: PartyIntakeRow[]
  meta: { filename: string; model: string; warnings: string[]; hint: string } | null
  enriching: boolean
  selectedCount: number
  onToggle: (id: string, included: boolean) => void
  onSide: (id: string, side: PartyIntakeSide) => void
  onChange: (id: string, patch: Partial<PartyIntakeRow>) => void
  onConfirm: () => void
  onCancel: () => void
}) {
  if (rows.length === 0) {
    return (
      <div className="flex flex-col gap-1 rounded-panel border border-border-light p-2 text-meta text-muted-foreground">
        <span>未从这份文书里识别出当事人，可直接手填或换一份文件。</span>
        <div className="flex justify-end">
          <Button type="button" variant="ghost" size="sm" onClick={onCancel}>
            取消
          </Button>
        </div>
      </div>
    )
  }

  return (
    <section
      aria-label="识别到的当事人"
      className="flex flex-col gap-2 rounded-panel border border-border bg-secondary/40 p-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-1">
        <span className="text-small font-[600] text-secondary-foreground">
          识别到 {rows.length} 个当事人，由你确认是否加入及我方/对方
        </span>
        {enriching && (
          <span className="inline-flex items-center gap-1 text-meta text-muted-foreground">
            <Loader2 className="size-3 animate-spin" />
            正在查企业信息…
          </span>
        )}
      </div>

      {meta && (
        <p className="text-meta text-muted-foreground">
          已按 {meta.filename} 识别当事人{meta.model ? ` · ${meta.model}` : ''}
          {meta.hint ? `；${meta.hint}` : ''}
        </p>
      )}
      {meta?.warnings.map((warning, index) => (
        <p key={index} className="text-meta text-status-yellow-fg">
          {warning}
        </p>
      ))}

      {rows.map((row) => (
        <PartyRow key={row.id} row={row} onToggle={onToggle} onSide={onSide} onChange={onChange} />
      ))}

      <div className="flex items-center justify-end gap-1.5">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel}>
          取消
        </Button>
        <Button type="button" size="sm" disabled={selectedCount === 0} onClick={onConfirm}>
          <Check className="size-3.5" />
          确认加入当事人（{selectedCount}）
        </Button>
      </div>
    </section>
  )
}
