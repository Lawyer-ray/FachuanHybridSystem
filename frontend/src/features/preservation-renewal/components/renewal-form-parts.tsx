import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

import { ASSET_TYPES, ASSET_TYPE_LABEL, TERM_MONTHS_BY_ASSET, resolveEndDate } from '../domain'
import type { Measure, PartyDiff, Person } from '../types'

/**
 * 预览弹窗里的表单零件。
 *
 * 单独一个文件不是为了"让弹窗文件短一点"：`recomputeMissing` 的 key 表与后端契约
 * 一一对应，它和 `Field` / `PersonFields` 是一组**同进同退**的东西（改一个 key 要同步改
 * 三处），和弹窗的编排逻辑混着放，改错时根本看不出来。
 */

/** 统一收窄输入框：默认 h-9 + 14px 在宽弹窗里显得空，h-8 + 13px 一屏能多放两行。 */
export const COMPACT_INPUT = 'h-8! text-[13px]'

export function Field({
  label,
  missing,
  children,
  className,
}: {
  label: string
  missing?: boolean
  children: React.ReactNode
  className?: string
}) {
  return (
    <label className={cn('flex min-w-0 flex-col gap-0.5', className)}>
      <span className={cn('truncate text-[11px]', missing ? 'text-destructive' : 'text-muted-foreground')}>
        {label}
        {missing ? '（缺）' : ''}
      </span>
      {children}
    </label>
  )
}

export function PersonFields({
  person,
  prefix,
  missing,
  onChange,
}: {
  person: Person
  prefix: string
  missing: Set<string>
  onChange: (person: Person) => void
}) {
  const isNatural = person.client_type === 'natural'
  return (
    // 6 列两行：短字段（电话、法代）各占 1 列，名字/证件/地址按内容宽度分列，
    // 一行能读完一个人，不必为每个字段单开一行
    <div className="grid grid-cols-1 gap-x-2 gap-y-1.5 sm:grid-cols-6">
      <Field label="名称 / 姓名" missing={missing.has(`${prefix}.name`)} className="sm:col-span-3">
        <Input className={COMPACT_INPUT} value={person.name} onChange={(e) => onChange({ ...person, name: e.target.value })} />
      </Field>
      <Field
        label={isNatural ? '身份证号码' : '统一社会信用代码'}
        missing={missing.has(`${prefix}.id_number`)}
        className="sm:col-span-3"
      >
        <Input
          className={COMPACT_INPUT}
          value={person.id_number}
          onChange={(e) => onChange({ ...person, id_number: e.target.value })}
        />
      </Field>
      {/* 法人多一个「法定代表人」：地址从 4 列缩到 3 列，把它塞进同一行，整块仍是两行 */}
      {/* 主体类型必须能改：识别层把它判错时（把自然人判成法人），文书抬头就会写成
          「统一社会信用代码」——律师得能一键纠回来 */}
      <Field label="主体类型" className="sm:col-span-1">
        <select
          className="h-8 rounded-[7px] border border-border bg-background px-1.5 text-[13px]"
          value={person.client_type}
          onChange={(e) => onChange({ ...person, client_type: e.target.value as Person['client_type'] })}
        >
          <option value="natural">自然人</option>
          <option value="legal">法人</option>
        </select>
      </Field>
      <Field label="地址" missing={missing.has(`${prefix}.address`)} className={isNatural ? 'sm:col-span-3' : 'sm:col-span-2'}>
        <Input className={COMPACT_INPUT} value={person.address} onChange={(e) => onChange({ ...person, address: e.target.value })} />
      </Field>
      <Field label="联系电话" missing={missing.has(`${prefix}.phone`)} className="sm:col-span-2">
        <Input className={COMPACT_INPUT} value={person.phone} onChange={(e) => onChange({ ...person, phone: e.target.value })} />
      </Field>
      {!isNatural && (
        <Field label="法定代表人" className="sm:col-span-2">
          <Input
            className={COMPACT_INPUT}
            value={person.legal_rep}
            onChange={(e) => onChange({ ...person, legal_rep: e.target.value })}
          />
        </Field>
      )}
    </div>
  )
}

/** 与系统档案不一致时的一行红字 + 写回。只在真有差异时出现。 */
export function PartyDiffLine({
  diff,
  syncing,
  onWriteBack,
}: {
  diff: PartyDiff | null
  syncing: boolean
  onWriteBack: (diff: PartyDiff) => void
}) {
  if (!diff) return null
  return (
    <div className="mt-2 rounded-[6px] bg-destructive/5 px-2 py-1.5" data-testid="party-diff">
      {diff.fields.map((field) => (
        <p key={field.field} className="text-[11.5px] leading-5 text-destructive">
          与系统档案不一致 · {field.label}：系统为「{field.current || '空'}」
        </p>
      ))}
      <button
        type="button"
        disabled={syncing}
        className="mt-1 text-[11.5px] font-medium text-destructive underline underline-offset-2 disabled:opacity-50"
        onClick={() => onWriteBack(diff)}
      >
        按此处写回当事人档案
      </button>
    </div>
  )
}

export function MeasureRow({
  index,
  measure,
  missing,
  onChange,
  onRemove,
}: {
  index: number
  measure: Measure
  missing: Set<string>
  onChange: (measure: Measure) => void
  onRemove: () => void
}) {
  const prefix = `measures[${index}]`
  const isAccount = measure.asset_type === 'bank_deposit' || measure.asset_type === 'online_funds'

  /** 改资产类型/起始日都要重算到期日——律师改完不重算，纸上就会带着旧日期出门。 */
  const recompute = (next: Measure): Measure => {
    const end = resolveEndDate({ ...next, freeze_end: null })
    return { ...next, freeze_end: end, derivation: end ? 'computed' : 'manual' }
  }

  return (
    <div className="rounded-[8px] border border-border px-2.5 py-1.5">
      <div className="flex items-center justify-between">
        <span className="text-[11px] text-muted-foreground">措施 {index + 1}</span>
        <Button size="sm" variant="ghost" className="h-6 px-1.5 text-[11px]" onClick={onRemove}>
          删除
        </Button>
      </div>
      <div className="grid grid-cols-1 gap-x-2 gap-y-1.5 sm:grid-cols-6">
        <Field label="被执行人" missing={missing.has(`${prefix}.debtor`)} className="sm:col-span-2">
          <Input className={COMPACT_INPUT} value={measure.debtor} onChange={(e) => onChange({ ...measure, debtor: e.target.value })} />
        </Field>
        <Field label="财产类型">
          <select
            className="h-8 rounded-[7px] border border-border bg-background px-2 text-[13px]"
            value={measure.asset_type}
            onChange={(e) => {
              const asset_type = e.target.value as Measure['asset_type']
              onChange(recompute({ ...measure, asset_type, term_months: TERM_MONTHS_BY_ASSET[asset_type] }))
            }}
          >
            {ASSET_TYPES.map((type) => (
              <option key={type} value={type}>
                {ASSET_TYPE_LABEL[type]}
              </option>
            ))}
          </select>
        </Field>
        {isAccount ? (
          <>
            <Field label="开户行 / 支付机构" missing={missing.has(`${prefix}.institution`)} className="sm:col-span-1">
              <Input
                className={COMPACT_INPUT}
                value={measure.institution}
                onChange={(e) => onChange({ ...measure, institution: e.target.value })}
              />
            </Field>
            <Field label="账号尾号" missing={missing.has(`${prefix}.account_tail`)} className="sm:col-span-1">
              <Input
                className={COMPACT_INPUT}
                value={measure.account_tail}
                onChange={(e) => onChange({ ...measure, account_tail: e.target.value })}
              />
            </Field>
          </>
        ) : (
          <Field label="财产描述" className="sm:col-span-2">
            <Input
              className={COMPACT_INPUT}
              placeholder="如：位于XX区XX路XX号房产 / 持有的XX公司30%股权"
              value={measure.asset_detail}
              onChange={(e) => onChange({ ...measure, asset_detail: e.target.value })}
            />
          </Field>
        )}
        <Field label="到期日" missing={missing.has(`${prefix}.freeze_end`)} className="sm:col-span-1">
          <Input
            className={COMPACT_INPUT}
            type="date"
            value={measure.freeze_end ?? ''}
            onChange={(e) => onChange({ ...measure, freeze_end: e.target.value || null, derivation: 'manual' })}
          />
        </Field>
      </div>
    </div>
  )
}
