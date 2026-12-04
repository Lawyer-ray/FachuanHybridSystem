/**
 * 当事人 360 左栏档案卡：读态展示 + 就地改档。
 *
 * `editing` 由父级持有（页头「编辑」与卡内「取消」改的是同一个开关），卡里不再
 * 自持一份，避免「页头已退出编辑、卡里还在编辑」的双态。编辑态用
 * `PartyFormFields`（建档 / 改档 / 业务页弹窗共用那一份），保存只提交与初值不同的
 * 字段——后端 `exclude_unset`：不传=不动，传 null=真清空。
 */

import { useState, type ReactNode } from 'react'
import { AlertTriangle, Loader2 } from 'lucide-react'

import { StatusBadge, type Tone } from '@/components/shared/StatusBadge'

import { CLIENT_TYPE_LABEL, DOC_STATUS, SIDE_LABEL } from '../domain'
import type { PartyDetail, PartyWriteInput } from '../types'
import { PartyFormFields } from './PartyFormFields'

const DOC_TONE: Record<'ok' | 'warn' | 'mute', Tone> = {
  ok: 'green',
  warn: 'yellow',
  mute: 'neutral',
}

export function PartyArchiveCard({
  party,
  editing,
  saving,
  onEditingChange,
  onSave,
}: {
  party: PartyDetail
  editing: boolean
  saving: boolean
  onEditingChange: (editing: boolean) => void
  onSave: (patch: Partial<PartyWriteInput>) => Promise<unknown>
}) {
  return (
    <section className="overflow-hidden rounded-[12px] border border-border bg-card shadow-sm">
      <header className="flex items-center gap-2 border-b border-border px-4 pt-[15px] pb-2.5">
        <b className="text-[13.5px] font-semibold">当事人档案</b>
        {party.archived_at ? <StatusBadge tone="neutral">已归档</StatusBadge> : null}
      </header>

      {editing ? (
        // key 用 updated_at 收口初值：保存成功后父级会把新详情写回缓存，表单重挂
        // 一次才不会带着上一轮的本地 draft（仓库惯例，见 ProjectEditForm）
        <EditBody
          key={`${party.id}-${party.updated_at}`}
          party={party}
          saving={saving}
          onCancel={() => onEditingChange(false)}
          onSave={onSave}
        />
      ) : (
        <ReadBody party={party} />
      )}
    </section>
  )
}

function ReadBody({ party }: { party: PartyDetail }) {
  const doc = DOC_STATUS[party.identity_doc_status]

  return (
    <dl className="flex flex-col px-4 py-3.5">
      <Row label="主体类型" value={party.client_type_label || CLIENT_TYPE_LABEL[party.client_type]} />
      <Row label="电话" value={party.phone || '—'} />
      <Row label="证件号" value={party.id_number || '—'} />
      <Row label="住址" value={party.address || '—'} />
      {party.client_type !== 'natural' && (
        <>
          <Row label="法定代表人" value={party.legal_representative || '—'} />
          <Row
            label="法定代表人证件号"
            value={party.legal_representative_id_number || '—'}
          />
        </>
      )}
      <Row
        label="阵营"
        value={
          <StatusBadge tone="neutral">
            {SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}
          </StatusBadge>
        }
      />
      <Row
        label="证件状态"
        value={<StatusBadge tone={DOC_TONE[doc.tone]}>{doc.label}</StatusBadge>}
      />
    </dl>
  )
}

function EditBody({
  party,
  saving,
  onCancel,
  onSave,
}: {
  party: PartyDetail
  saving: boolean
  onCancel: () => void
  onSave: (patch: Partial<PartyWriteInput>) => Promise<unknown>
}) {
  const [form, setForm] = useState<PartyWriteInput>(() => toWriteInput(party))
  const patch = changedFields(toWriteInput(party), form)
  const dirty = Object.keys(patch).length > 0

  const submit = async () => {
    if (!dirty || saving || !form.name.trim()) return
    try {
      await onSave(patch)
    } catch {
      // 错误提示由页面的 mutation 统一发；这里只负责别把编辑态关掉
    }
  }

  return (
    <div className="flex flex-col gap-3 px-4 py-4">
      {/* 常驻警告：阵营是「改一个字、后端连带改合同角色」的字段，不能只在点开阵营时提示 */}
      <div className="flex items-start gap-2 rounded-[8px] border border-status-yellow/40 bg-status-yellow-bg px-2.5 py-2 text-[11.5px] leading-relaxed text-secondary-foreground">
        <AlertTriangle className="mt-0.5 size-3.5 flex-none text-status-yellow" aria-hidden />
        <span>改阵营会连带把已挂合同里的「委托人」角色降级为「对方当事人」，保存前请确认。</span>
      </div>

      <PartyFormFields
        value={form}
        onChange={(next) => setForm((prev) => ({ ...prev, ...next }))}
        disabled={saving}
        showSide
      />

      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        <button
          type="button"
          onClick={() => void submit()}
          disabled={!dirty || saving || !form.name.trim()}
          className="inline-flex h-[31px] items-center gap-1.5 rounded-[8px] border border-foreground bg-foreground px-[13px] text-[12.5px] font-semibold text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45"
        >
          {saving ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : null}
          {saving ? '保存中…' : '保存'}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={saving}
          className="inline-flex h-[31px] flex-none items-center rounded-[8px] border border-border bg-card px-[13px] text-[12.5px] font-[550] text-secondary-foreground transition-colors hover:border-input hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-45"
        >
          取消
        </button>
        {dirty ? null : <span className="text-[11px] text-muted-foreground">没有改动</span>}
      </div>
    </div>
  )
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-start gap-3 border-b border-border-light py-[7px] last:border-0">
      <dt className="w-[92px] flex-none text-[12.5px] leading-[1.7] text-muted-foreground">
        {label}
      </dt>
      <dd className="min-w-0 flex-1 break-words text-[13px] leading-[1.7] text-foreground">
        {value}
      </dd>
    </div>
  )
}

/** 详情 → 表单初值：只取可写字段，归档/时间戳这些不参与 edit */
function toWriteInput(party: PartyDetail): PartyWriteInput {
  return {
    name: party.name,
    client_type: party.client_type,
    is_our_client: party.is_our_client,
    phone: party.phone,
    address: party.address,
    id_number: party.id_number,
    legal_representative: party.legal_representative,
    legal_representative_id_number: party.legal_representative_id_number,
  }
}

/** 只留改过的键：后端 exclude_unset，传全量会把「没动」写成「显式清空」 */
function changedFields(
  before: PartyWriteInput,
  after: PartyWriteInput,
): Partial<PartyWriteInput> {
  const patch: Partial<PartyWriteInput> = {}
  if (before.name !== after.name) patch.name = after.name
  if (before.client_type !== after.client_type) patch.client_type = after.client_type
  if (before.is_our_client !== after.is_our_client) patch.is_our_client = after.is_our_client
  if (before.phone !== after.phone) patch.phone = after.phone
  if (before.address !== after.address) patch.address = after.address
  if (before.id_number !== after.id_number) patch.id_number = after.id_number
  if (before.legal_representative !== after.legal_representative) {
    patch.legal_representative = after.legal_representative
  }
  if (before.legal_representative_id_number !== after.legal_representative_id_number) {
    patch.legal_representative_id_number = after.legal_representative_id_number
  }
  return patch
}
