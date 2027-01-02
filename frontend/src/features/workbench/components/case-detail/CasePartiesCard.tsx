import { useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { projectEdit } from '@/app/paths'
import { Button } from '@/components/ui/button'
import { PartyLink } from '@/features/party'
import { errMessage } from '@/lib/errors'

import { createCaseParty, deleteCaseParty, updateCaseParty } from '../../api'
import type { CaseListItem, ContractListItem } from '../../types'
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

interface ContractPartyCandidate {
  clientId: number
  name: string
  roleLabel: string
  ours: boolean
}

/**
 * 与 Django Admin `CasePartyInline.formfield_for_foreignkey` 及后端
 * `CasePartyMutationService.validate_party_in_contract_scope` 严格同口径：
 * 案件层只能从「所属合同 + 其补充协议」已登记的当事人里挑选，并指定本案诉讼地位；
 * 新增全新当事人一律在项目（合同）层面完成（同时走 OA 利冲预检）。
 */
function contractPartyCandidates(contract: ContractListItem | null): ContractPartyCandidate[] {
  if (!contract) return []
  const seen = new Set<number>()
  const out: ContractPartyCandidate[] = []

  const push = (c: ContractPartyCandidate) => {
    if (!Number.isInteger(c.clientId) || c.clientId <= 0 || seen.has(c.clientId)) return
    seen.add(c.clientId)
    out.push(c)
  }

  for (const cp of contract.contract_parties ?? []) {
    const rawCp = cp as typeof cp & { client?: number }
    const clientId = cp.client_id ?? rawCp.client ?? cp.client_detail?.id
    if (typeof clientId !== 'number') continue
    const role = (cp.role || '').toUpperCase()
    const ours =
      Boolean(cp.client_detail?.is_our_client) || role === 'PRINCIPAL' || role === 'BENEFICIARY'
    push({
      clientId,
      name: cp.client_detail?.name || `客户 #${clientId}`,
      roleLabel: cp.role_label || (ours ? '我方' : '对方'),
      ours,
    })
  }

  for (const sa of contract.supplementary_agreements ?? []) {
    for (const sp of sa.parties ?? []) {
      const rawSp = sp as typeof sp & { client_id?: number }
      const clientId = rawSp.client_id ?? sp.client ?? sp.client_detail?.id
      if (typeof clientId !== 'number') continue
      const role = (sp.role || '').toUpperCase()
      const ours =
        Boolean(sp.is_our_client) ||
        Boolean(sp.client_detail?.is_our_client) ||
        role === 'PRINCIPAL' ||
        role === 'BENEFICIARY'
      push({
        clientId,
        name: sp.client_name || sp.client_detail?.name || `客户 #${clientId}`,
        roleLabel: sp.role_label || (ours ? '我方' : '对方'),
        ours,
      })
    }
  }

  return out
}

function defaultStatusFor(candidate: ContractPartyCandidate | undefined): string {
  if (!candidate) return 'defendant'
  return candidate.ours ? 'plaintiff' : 'defendant'
}

export function PartiesCard({
  raw,
  contract = null,
  caseId,
  onChanged,
}: {
  raw: CaseListItem
  /** 所属合同（有合同时只允许从合同及补充协议当事人里选；孤案为 null） */
  contract?: ContractListItem | null
  caseId: number
  onChanged: () => void
}) {
  const parties = useMemo(() => raw.parties ?? [], [raw.parties])
  const existingIds = useMemo(
    () => new Set(parties.map((p) => p.client_detail?.id ?? p.client).filter((id): id is number => typeof id === 'number')),
    [parties],
  )
  const allContractCandidates = useMemo(() => contractPartyCandidates(contract), [contract])
  const availableCandidates = useMemo(
    () => allContractCandidates.filter((c) => !existingIds.has(c.clientId)),
    [allContractCandidates, existingIds],
  )

  const [pickedClientId, setPickedClientId] = useState<string>('')
  const [pickedStatus, setPickedStatus] = useState<string>('')
  const [busy, setBusy] = useState(false)

  // 当前有效选中项：若已选客户已加入本案或未选，自动落到第一位可选合同当事人
  const effectiveCandidate =
    availableCandidates.find((c) => String(c.clientId) === pickedClientId) ?? availableCandidates[0]
  const effectiveClientId = effectiveCandidate ? String(effectiveCandidate.clientId) : ''
  const effectiveStatus = pickedStatus || defaultStatusFor(effectiveCandidate)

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
      setPickedClientId('')
      setPickedStatus('')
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
        <p className="text-small text-muted-foreground">还没有在本案中指定当事人。</p>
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
                    className="flex-none cursor-pointer text-meta text-muted-foreground transition-colors hover:text-status-red-fg disabled:opacity-50 pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:px-2"
                  >
                    移除
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {contract ? (
        <div className="mt-2.5 space-y-2 border-t border-border-light pt-2.5">
          {availableCandidates.length > 0 ? (
            <form
              className="space-y-2"
              onSubmit={(e) => {
                e.preventDefault()
                if (!effectiveCandidate || busy) return
                void addParty(effectiveCandidate.clientId, effectiveStatus)
              }}
            >
              <select
                aria-label="选择合同当事人"
                value={effectiveClientId}
                disabled={busy}
                onChange={(e) => {
                  const nextId = e.target.value
                  setPickedClientId(nextId)
                  const target = availableCandidates.find((c) => String(c.clientId) === nextId)
                  setPickedStatus(defaultStatusFor(target))
                }}
                className="h-8 w-full rounded-ctl border border-input bg-transparent px-2 text-small text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50 pointer-coarse:h-11"
              >
                {availableCandidates.map((c) => (
                  <option key={c.clientId} value={String(c.clientId)}>
                    {c.name}（{c.roleLabel}）
                  </option>
                ))}
              </select>
              <div className="flex items-center gap-2">
                <select
                  aria-label="选择诉讼地位"
                  value={effectiveStatus}
                  disabled={busy}
                  onChange={(e) => setPickedStatus(e.target.value)}
                  className="h-8 min-w-0 flex-1 rounded-ctl border border-input bg-transparent px-2 text-small text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50 pointer-coarse:h-11"
                >
                  {LEGAL_STATUS_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <Button type="submit" size="sm" variant="outline" className="flex-none" disabled={busy || !effectiveCandidate}>
                  {busy ? <Loader2 className="size-3.5 animate-spin" /> : '添加到本案'}
                </Button>
              </div>
            </form>
          ) : (
            <p className="text-meta text-muted-foreground">
              {allContractCandidates.length > 0
                ? '项目（合同）内当事人已全部加入本案。'
                : '当前项目尚未登记当事人，请先在项目层添加。'}
            </p>
          )}
          <p className="text-micro leading-[1.5] text-muted-foreground">
            本案只能从合同已登记当事人中选择；如需新增当事人，请前往{' '}
            <Link to={projectEdit(contract.id)} className="underline underline-offset-2 hover:text-foreground">
              编辑项目
            </Link>
            。
          </p>
        </div>
      ) : (
        <div className="mt-2">
          <PartyPicker
            excludeIds={existingIds}
            disabled={busy}
            placeholder="搜索已有客户添加到本案"
            onPick={(hit) => void addParty(hit.id, 'defendant')}
            onAddFromCompany={() => toast.info('请先在当事人库建档后再添加')}
            onCreateManual={() => toast.info('请先在当事人库建档后再添加')}
          />
        </div>
      )}
    </SectionCard>
  )
}
