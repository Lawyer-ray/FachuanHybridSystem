import { useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { ArrowUpRight, Check, ChevronDown, Loader2, Plus, X } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { projectEdit } from '@/app/paths'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { PartyLink } from '@/features/party'
import { errMessage } from '@/lib/errors'

import { createCaseParty, deleteCaseParty, updateCaseParty } from '../../api'
import type { CaseListItem, ContractListItem } from '../../types'
import { PartyPicker } from '../party-picker/PartyPicker'
import { SectionCard } from './SectionCard'

/* ───────────────────────── 诉讼地位字典 ───────────────────────── */

const LEGAL_STATUS_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'plaintiff', label: '原告' },
  { value: 'defendant', label: '被告' },
  { value: 'third', label: '第三人' },
  { value: 'applicant', label: '申请人' },
  { value: 'respondent', label: '被申请人' },
  { value: 'appellant', label: '上诉人' },
  { value: 'appellee', label: '被上诉人' },
  { value: 'orig_plaintiff', label: '原审原告' },
  { value: 'orig_defendant', label: '原审被告' },
  { value: 'orig_third', label: '原审第三人' },
  { value: 'criminal_defendant', label: '被告人' },
  { value: 'victim', label: '被害人' },
]

function legalStatusCode(label: string | null | undefined): string {
  const s = (label ?? '').trim()
  if (!s) return ''
  const hit = LEGAL_STATUS_OPTIONS.find((o) => o.value === s || o.label === s)
  return hit?.value ?? s
}

function legalStatusLabel(raw: string | null | undefined): string {
  const code = legalStatusCode(raw)
  if (!code) return '未设定'
  return LEGAL_STATUS_OPTIONS.find((o) => o.value === code)?.label ?? raw?.trim() ?? '未设定'
}

/** 按当前案件阶段/案型返回最常用的 2–3 个一键诉讼地位（其余收进「更多 ▾」菜单） */
function quickStatusCodes(raw: CaseListItem): ReadonlyArray<string> {
  const stage = (raw.current_stage || '').trim()
  const caseType = (raw.case_type || '').toLowerCase()
  if (caseType.includes('criminal') || caseType.includes('刑事')) {
    return ['criminal_defendant', 'victim']
  }
  if (['second_trial', 'retrial_second', 'rehearing_second', '二审', '重审二审', '再审二审'].includes(stage)) {
    return ['appellant', 'appellee', 'orig_third']
  }
  if (['enforcement', 'arbitration', '执行', '仲裁'].includes(stage)) {
    return ['applicant', 'respondent', 'third']
  }
  return ['plaintiff', 'defendant', 'third']
}

/* ───────────────────────── 合同当事人池 ───────────────────────── */

interface ContractPartyCandidate {
  clientId: number
  name: string
  roleLabel: string
  ours: boolean
}

/**
 * 与 Django Admin `CasePartyInline.formfield_for_foreignkey` 及后端
 * `CasePartyMutationService.validate_party_in_contract_scope` 严格同口径：
 * 案件层只能从「所属合同 + 补充协议」已登记的当事人中挑选并指定本案诉讼地位；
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
    const roleText = (cp.role_label || cp.role || '').trim()
    const ours =
      Boolean(cp.client_detail?.is_our_client) ||
      role === 'PRINCIPAL' ||
      role === 'BENEFICIARY' ||
      roleText === '委托人' ||
      roleText === '受益人'
    push({
      clientId,
      name: cp.client_detail?.name || `客户 #${clientId}`,
      roleLabel: roleText || (ours ? '委托人' : '对方'),
      ours,
    })
  }

  for (const sa of contract.supplementary_agreements ?? []) {
    for (const sp of sa.parties ?? []) {
      const rawSp = sp as typeof sp & { client_id?: number }
      const clientId = rawSp.client_id ?? sp.client ?? sp.client_detail?.id
      if (typeof clientId !== 'number') continue
      const role = (sp.role || '').toUpperCase()
      const roleText = (sp.role_label || sp.role || '').trim()
      const ours =
        Boolean(sp.is_our_client) ||
        Boolean(sp.client_detail?.is_our_client) ||
        role === 'PRINCIPAL' ||
        role === 'BENEFICIARY' ||
        roleText === '委托人' ||
        roleText === '受益人'
      push({
        clientId,
        name: sp.client_name || sp.client_detail?.name || `客户 #${clientId}`,
        roleLabel: roleText || (ours ? '委托人' : '对方'),
        ours,
      })
    }
  }

  // 我方在前、对方在后，与项目页右栏当事人顺序同源
  return out.sort((a, b) => Number(b.ours) - Number(a.ours))
}

/* ───────────────────────── 组件 ───────────────────────── */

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
    () =>
      new Set(
        parties
          .map((p) => p.client_detail?.id ?? p.client)
          .filter((id): id is number => typeof id === 'number'),
      ),
    [parties],
  )
  const allContractCandidates = useMemo(() => contractPartyCandidates(contract), [contract])
  const availableCandidates = useMemo(
    () => allContractCandidates.filter((c) => !existingIds.has(c.clientId)),
    [allContractCandidates, existingIds],
  )

  const quickCodes = useMemo(() => quickStatusCodes(raw), [raw])
  const quickOptions = useMemo(
    () => LEGAL_STATUS_OPTIONS.filter((o) => quickCodes.includes(o.value)),
    [quickCodes],
  )
  const moreOptions = useMemo(
    () => LEGAL_STATUS_OPTIONS.filter((o) => !quickCodes.includes(o.value)),
    [quickCodes],
  )

  const [pendingClientId, setPendingClientId] = useState<number | null>(null)
  const [filter, setFilter] = useState('')

  const visibleCandidates = useMemo(() => {
    const q = filter.trim().toLowerCase()
    if (!q) return availableCandidates
    return availableCandidates.filter((c) => c.name.toLowerCase().includes(q))
  }, [availableCandidates, filter])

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
    setPendingClientId(clientId)
    try {
      await createCaseParty(caseId, clientId, legalStatus)
      toast.success('已添加到本案')
      onChanged()
    } catch (e) {
      toast.error(errMessage(e, '添加当事人失败'))
    } finally {
      setPendingClientId(null)
    }
  }

  return (
    <SectionCard
      title={`当事人 · ${parties.length}`}
      action={
        contract ? (
          <Link
            to={projectEdit(contract.id)}
            title="在项目（合同）层面增删当事人并做利冲预检"
            className="inline-flex items-center gap-0.5 text-meta text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
          >
            项目当事人
            <ArrowUpRight className="size-3" aria-hidden />
          </Link>
        ) : undefined
      }
    >
      {parties.length > 0 && (
        <ul className="divide-y divide-border-light">
          {parties.map((p) => {
            const code = legalStatusCode(p.legal_status)
            const statusText = legalStatusLabel(p.legal_status)
            const name = p.client_detail?.name || `客户 #${p.client}`
            const ours = Boolean(p.client_detail?.is_our_client)
            return (
              <li
                key={p.id ?? `${p.client}-${p.legal_status}`}
                className="flex items-center gap-2 py-2 first:pt-0 last:pb-0 text-small"
              >
                <span
                  aria-hidden
                  className={
                    'size-[7px] flex-none ' +
                    (ours ? 'rounded-full bg-foreground' : 'rounded-tag border border-muted-foreground/55')
                  }
                />
                <span className="min-w-0 flex-1">
                  <PartyLink
                    id={p.client_detail?.id ?? p.client}
                    name={name}
                    className="break-words text-small font-[550]"
                  />
                  <span className={'ml-1.5 text-micro ' + (ours ? 'text-foreground' : 'text-muted-foreground')}>
                    {ours ? '我方' : '对方'}
                  </span>
                </span>

                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button
                      type="button"
                      aria-label={`${name} 的诉讼地位`}
                      disabled={changeStatus.isPending || p.id == null}
                      className="inline-flex h-6 flex-none cursor-pointer items-center gap-1 rounded-ctl border border-border bg-secondary px-2 text-meta font-[550] text-secondary-foreground transition-colors outline-none hover:border-foreground/30 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 pointer-coarse:h-11 pointer-coarse:px-3"
                    >
                      {statusText}
                      <ChevronDown className="size-3 text-muted-foreground" aria-hidden />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="min-w-[132px]">
                    {LEGAL_STATUS_OPTIONS.map((o) => (
                      <DropdownMenuItem
                        key={o.value}
                        onSelect={() => {
                          if (p.id == null || o.value === code) return
                          changeStatus.mutate({ partyId: p.id, status: o.value })
                        }}
                      >
                        <span className="flex-1">{o.label}</span>
                        {o.value === code && <Check className="size-3.5 text-foreground" aria-hidden />}
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>

                {p.id != null && (
                  <button
                    type="button"
                    aria-label={`移除 ${name}`}
                    title="从本案移除"
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(p.id as number)}
                    className="grid size-6 flex-none cursor-pointer place-items-center rounded-tag text-muted-foreground transition-colors outline-none hover:bg-secondary hover:text-status-red-fg focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 pointer-coarse:size-11"
                  >
                    <X className="size-3.5" aria-hidden />
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {contract ? (
        <div className={parties.length > 0 ? 'mt-3 border-t border-border-light pt-3' : ''}>
          {availableCandidates.length > 0 ? (
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2 text-micro text-muted-foreground">
                <span>从合同快速指定本案地位</span>
                {availableCandidates.length > 6 && (
                  <input
                    type="search"
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                    placeholder="筛选…"
                    aria-label="筛选合同当事人"
                    className="h-6 w-28 rounded-ctl border border-border bg-card px-2 text-meta text-foreground outline-none focus-visible:border-ring"
                  />
                )}
              </div>
              <ul className="space-y-2">
                {visibleCandidates.map((c) => {
                  const isBusy = pendingClientId === c.clientId
                  const anyBusy = pendingClientId !== null
                  return (
                    <li
                      key={c.clientId}
                      className="rounded-card border border-border-light bg-secondary/40 px-2.5 py-2"
                    >
                      <div className="flex items-center gap-1.5">
                        <span
                          aria-hidden
                          className={
                            'size-[6px] flex-none ' +
                            (c.ours
                              ? 'rounded-full bg-foreground'
                              : 'rounded-tag border border-muted-foreground/55')
                          }
                        />
                        <span className="min-w-0 flex-1 truncate text-small font-[550] text-foreground" title={c.name}>
                          {c.name}
                        </span>
                        <span className="flex-none rounded-tag bg-card px-1.5 py-px text-micro text-muted-foreground">
                          {c.roleLabel}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-1.5">
                        {isBusy ? (
                          <span className="inline-flex items-center gap-1 text-meta text-muted-foreground">
                            <Loader2 className="size-3 animate-spin" aria-hidden /> 正在添加…
                          </span>
                        ) : (
                          <>
                            {quickOptions.map((o) => (
                              <button
                                key={o.value}
                                type="button"
                                disabled={anyBusy}
                                aria-label={`将 ${c.name} 设为${o.label}`}
                                onClick={() => void addParty(c.clientId, o.value)}
                                className="inline-flex h-6 cursor-pointer items-center gap-0.5 rounded-ctl border border-border bg-card px-2 text-meta font-[550] text-secondary-foreground transition-colors outline-none hover:border-foreground/40 hover:bg-background hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 pointer-coarse:h-11 pointer-coarse:px-3"
                              >
                                <Plus className="size-2.5 text-muted-foreground" aria-hidden />
                                {o.label}
                              </button>
                            ))}
                            <DropdownMenu>
                              <DropdownMenuTrigger asChild>
                                <button
                                  type="button"
                                  disabled={anyBusy}
                                  aria-label={`为 ${c.name} 选择其他诉讼地位`}
                                  className="inline-flex h-6 cursor-pointer items-center gap-0.5 rounded-ctl px-1.5 text-meta text-muted-foreground transition-colors outline-none hover:bg-card hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 pointer-coarse:h-11 pointer-coarse:px-2.5"
                                >
                                  更多
                                  <ChevronDown className="size-3" aria-hidden />
                                </button>
                              </DropdownMenuTrigger>
                              <DropdownMenuContent align="start" className="min-w-[128px]">
                                {moreOptions.map((o) => (
                                  <DropdownMenuItem
                                    key={o.value}
                                    onSelect={() => void addParty(c.clientId, o.value)}
                                  >
                                    设为{o.label}
                                  </DropdownMenuItem>
                                ))}
                              </DropdownMenuContent>
                            </DropdownMenu>
                          </>
                        )}
                      </div>
                    </li>
                  )
                })}
              </ul>
            </div>
          ) : (
            <p className="text-meta text-muted-foreground">
              {allContractCandidates.length > 0 ? (
                '项目内当事人已全部加入本案。'
              ) : (
                <>
                  项目尚未登记当事人，
                  <Link to={projectEdit(contract.id)} className="underline underline-offset-2 hover:text-foreground">
                    去项目添加
                  </Link>
                  。
                </>
              )}
            </p>
          )}
        </div>
      ) : (
        <div className={parties.length > 0 ? 'mt-2' : ''}>
          {parties.length === 0 && <p className="mb-2 text-small text-muted-foreground">还没有在本案中指定当事人。</p>}
          <PartyPicker
            excludeIds={existingIds}
            disabled={pendingClientId !== null}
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
