/**
 * 当事人档案字段组 —— **建档 / 改档 / 业务页弹窗共用一份**。
 *
 * 为什么必须共用：今天「新增当事人」有两套表单（`party-picker/NewPartyDialog.tsx`
 * 448 行、`new-project/NewClientPanel.tsx` 320 行），字段与校验各写一遍，
 * 法人必填法定代表人这条后端规则就对不齐。这里只做受控渲染 + 类型联动，
 * 提交与校验由调用方负责（纯表单，不发请求）。
 */

import { Input } from '@/components/ui/input'

import { CLIENT_TYPE_LABEL } from '../domain'
import type { PartyClientType, PartyWriteInput } from '../types'

const TYPES: PartyClientType[] = ['natural', 'legal', 'non_legal_org']

export function PartyFormFields({
  value,
  onChange,
  disabled,
  showSide,
}: {
  value: PartyWriteInput
  onChange: (patch: Partial<PartyWriteInput>) => void
  disabled?: boolean
  /** 改档时允许切阵营；建档时阵营由「身份」推出，不提供开关 */
  showSide?: boolean
}) {
  const isLegal = value.client_type === 'legal'
  const needsRep = value.client_type !== 'natural'

  return (
    <div className="flex flex-col gap-3">
      <div>
        <FieldLabel>主体类型</FieldLabel>
        <div className="inline-flex rounded-lg bg-secondary p-0.5">
          {TYPES.map((t) => (
            <button
              key={t}
              type="button"
              disabled={disabled}
              onClick={() => onChange({ client_type: t })}
              className={`rounded-md px-2.5 py-1 text-[12px] transition-colors ${
                value.client_type === t
                  ? 'bg-card font-semibold text-foreground shadow-[0_1px_2px_rgba(0,0,0,.06)]'
                  : 'text-muted-foreground'
              }`}
            >
              {CLIENT_TYPE_LABEL[t]}
            </button>
          ))}
        </div>
      </div>

      <Field label="名称" required>
        <Input
          value={value.name}
          disabled={disabled}
          placeholder="自然人就写姓名，法人写营业执照全称"
          onChange={(e) => onChange({ name: e.target.value })}
        />
      </Field>

      <Field label={isLegal ? '统一社会信用代码' : '身份证号'}>
        <Input
          value={value.id_number ?? ''}
          disabled={disabled}
          placeholder={isLegal ? '18 位统一社会信用代码' : '18 位身份证号'}
          onChange={(e) => onChange({ id_number: e.target.value || null })}
        />
      </Field>

      <Field label="联系电话">
        <Input
          value={value.phone ?? ''}
          disabled={disabled}
          onChange={(e) => onChange({ phone: e.target.value })}
        />
      </Field>

      <Field label={isLegal ? '住所地' : '住址'}>
        <Input
          value={value.address ?? ''}
          disabled={disabled}
          onChange={(e) => onChange({ address: e.target.value })}
        />
      </Field>

      {needsRep && (
        <>
          <Field label={isLegal ? '法定代表人' : '负责人'} required={isLegal}>
            <Input
              value={value.legal_representative ?? ''}
              disabled={disabled}
              placeholder={isLegal ? '后端强制必填' : '可留空'}
              onChange={(e) => onChange({ legal_representative: e.target.value })}
            />
          </Field>
          <Field label="法定代表人 / 负责人证件号">
            <Input
              value={value.legal_representative_id_number ?? ''}
              disabled={disabled}
              onChange={(e) => onChange({ legal_representative_id_number: e.target.value })}
            />
          </Field>
        </>
      )}

      {showSide && (
        <div>
          <FieldLabel>阵营</FieldLabel>
          <div className="inline-flex overflow-hidden rounded-lg border border-border">
            {[
              { v: true, label: '我方' },
              { v: false, label: '对方' },
            ].map((o) => (
              <button
                key={String(o.v)}
                type="button"
                disabled={disabled}
                onClick={() => onChange({ is_our_client: o.v })}
                className={`px-3 py-1 text-[12px] ${
                  (value.is_our_client ?? true) === o.v
                    ? 'bg-foreground text-background'
                    : 'bg-card text-muted-foreground'
                }`}
              >
                {o.label}
              </button>
            ))}
          </div>
          <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
            改为「对方」后，已挂在合同上的「委托人」角色会被后端自动降级为「对方当事人」。
          </p>
        </div>
      )}
    </div>
  )
}

function FieldLabel({ children }: { children: React.ReactNode }) {
  return <div className="mb-1.5 text-[11.5px] text-muted-foreground">{children}</div>
}

function Field({
  label,
  required,
  children,
}: {
  label: string
  required?: boolean
  children: React.ReactNode
}) {
  return (
    <div>
      <FieldLabel>
        {label}
        {required && <span className="ml-0.5 text-destructive">*</span>}
      </FieldLabel>
      {children}
    </div>
  )
}
