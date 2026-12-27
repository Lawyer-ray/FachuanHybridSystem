import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'

import { PartyLink } from '@/features/party'
import { errMessage } from '@/lib/errors'

import { createCaseParty, deleteCaseParty, updateCaseParty } from '../../api'
import type { CaseListItem } from '../../types'
import { PartyPicker } from '../party-picker/PartyPicker'
import { SectionCard } from './SectionCard'

/* ───────────────────────── 当事人 ───────────────────────── */

const LEGAL_STATUS_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'plaintiff', label: '原告' },
  { value: 'defendant', label: '被告' },
  { value: 'third', label: '第三人' },
  { value: 'applicant', label: '申请人' },
  { value: 'respondent', label: '被申请人' },
  { value: 'criminal_defendant', label: '被告人' },
  { value: 'victim', label: '被害人' },
  { value: 'appellant', label: '上诉人' },
  { value: 'appellee', label: '被上诉人' },
  { value: 'orig_plaintiff', label: '原审原告' },
  { value: 'orig_defendant', label: '原审被告' },
  { value: 'orig_third', label: '原审第三人' },
]

function legalStatusCode(label: string | null | undefined): string {
  const s = (label ?? '').trim()
  if (!s) return ''
  const hit = LEGAL_STATUS_OPTIONS.find((o) => o.value === s || o.label === s)
  return hit?.value ?? s
}

export function PartiesCard({ raw, caseId, onChanged }: { raw: CaseListItem; caseId: number; onChanged: () => void }) {
  const parties = raw.parties ?? []
  const [busy, setBusy] = useState(false)

  const changeStatus = useMutation({
    mutationFn: ({ partyId, status }: { partyId: number; status: string }) => updateCaseParty(partyId, status),
    onSuccess: () => {
      toast.success('已更新诉讼地位')
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '更新诉讼地位失败')),
  })
  const remove = useMutation({
    mutationFn: (partyId: number) => deleteCaseParty(partyId),
    onSuccess: () => {
      toast.success('已移除当事人')
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '移除当事人失败')),
  })

  const addParty = async (clientId: number, legalStatus: string) => {
    setBusy(true)
    try {
      await createCaseParty(caseId, clientId, legalStatus)
      toast.success('已添加当事人')
      onChanged()
    } catch (e) {
      toast.error(errMessage(e, '添加当事人失败'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <SectionCard title={`当事人 · ${parties.length}`}>
      {parties.length === 0 ? (
        <p className="text-small text-muted-foreground/70">还没有当事人。</p>
      ) : (
        <ul className="space-y-1.5">
          {parties.map((p) => {
            const code = legalStatusCode(p.legal_status)
            return (
              <li key={p.id ?? `${p.client}-${p.legal_status}`} className="flex flex-wrap items-center gap-2 text-small">
                <span
                  aria-hidden
                  className={
                    'size-[7px] flex-none ' +
                    (p.client_detail?.is_our_client
                      ? 'rounded-full bg-foreground'
                      : 'rounded-tag border border-muted-foreground/55')
                  }
                />
                <PartyLink
                  id={p.client_detail?.id ?? p.client}
                  name={p.client_detail?.name || `客户 #${p.client}`}
                  className="min-w-0 break-words text-small"
                />
                <span className={'flex-none text-micro ' + (p.client_detail?.is_our_client ? 'text-foreground' : 'text-muted-foreground')}>
                  {p.client_detail?.is_our_client ? '我方' : '对方'}
                </span>
                <select
                  aria-label={`${p.client_detail?.name || '当事人'} 的诉讼地位`}
                  className="ml-auto h-7 flex-none rounded-ctl border border-border-light bg-transparent px-1.5 text-meta outline-none pointer-coarse:h-11"
                  value={code}
                  disabled={changeStatus.isPending || p.id == null}
                  onChange={(e) => {
                    if (p.id == null) return
                    changeStatus.mutate({ partyId: p.id, status: e.target.value })
                  }}
                >
                  <option value="">未设定</option>
                  {LEGAL_STATUS_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                {p.id != null && (
                  <button
                    type="button"
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(p.id as number)}
                    className="flex-none text-meta text-muted-foreground/70 transition-colors hover:text-status-red-fg disabled:opacity-50 pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:px-2"
                  >
                    移除
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      )}
      <div className="mt-2">
        <PartyPicker
          excludeIds={new Set(parties.map((p) => p.client_detail?.id ?? p.client))}
          disabled={busy}
          placeholder="搜索已有客户添加到本案"
          onPick={(hit) => void addParty(hit.id, 'defendant')}
          onAddFromCompany={() => toast.info('请先在当事人库建档后再添加')}
          onCreateManual={() => toast.info('请先在当事人库建档后再添加')}
        />
      </div>
    </SectionCard>
  )
}
