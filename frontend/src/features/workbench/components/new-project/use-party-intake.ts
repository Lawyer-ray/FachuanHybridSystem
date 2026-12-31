import { useCallback, useRef, useState } from 'react'

import type { EnrichPartiesResult, EnrichPartyInput, EnrichPartyItem } from '@/lib/enterprise-lookup'

import type { IntakePartyAnalyzeResult, IntakePartyKind } from '../../api/intake'
import type { PartyRole } from './PartyChips'

/**
 * 多当事人文书（判决书图片 / 扫描 PDF / 合同）识别后的「可编辑多方预览」状态机。
 *
 * 与合同回填（`useContractIntake` 的 name/fee/date）分开：这份结果**不直接写表单**，
 * 先转成可编辑行（纳入勾选 / 我方对方手选 / 企业信息补全），律师确认后才整批进名册。
 * 后端只解析不落库，也不决定我方/对方——选择权在律师。
 */

export type PartyEntityType = 'natural' | 'legal' | 'non_legal_org'
export type PartyIntakeSide = 'PRINCIPAL' | 'OPPOSING'
export type PartyIntakeArchiveKind = 'existing' | 'enriched' | 'not_found' | 'natural'

export interface PartyIntakeAgent {
  name: string
  role: string
  firm: string
  isLawyer: boolean
}

export interface PartyIntakeRow {
  /** 行内稳定 key（批内去重后的下标） */
  id: string
  name: string
  rawStatus: string
  legalStatus: string
  agents: PartyIntakeAgent[]
  side: PartyIntakeSide
  /** true = 律师手动改过身份（界面上标「手选」） */
  sideManual: boolean
  included: boolean
  entityType: PartyEntityType
  idNumber: string
  address: string
  legalRepresentative: string
  archiveKind: PartyIntakeArchiveKind
  provider: string
  clientId: number | null
  clientLabel: string
}

export interface PartyIntakeMeta {
  filename: string
  model: string
  warnings: string[]
  hint: string
}

export interface PartyIntakeSelection {
  name: string
  role: PartyRole
  clientId: number | null
  entityType: PartyEntityType
  idNumber: string
  address: string
  legalRepresentative: string
}

export type PartyIntakeFieldPatch = Partial<
  Pick<PartyIntakeRow, 'entityType' | 'idNumber' | 'address' | 'legalRepresentative'>
>

/** 批内同名（trim + 去空白后相同）只保留首行 */
export function partyNameKey(name: string): string {
  return name.replace(/\s+/g, '').trim()
}

const ORG_MARKERS = ['公司', '集团', '企业', '合伙', '事务所', '研究院', '银行', '医院', '厂', '店', '中心', '局', '院', '社', '会', '学校']

function entityTypeOf(kind: IntakePartyKind, name: string): PartyEntityType {
  if (kind === 'natural' || kind === 'legal' || kind === 'non_legal_org') return kind
  return ORG_MARKERS.some((m) => name.includes(m)) ? 'legal' : 'natural'
}

export function sideOf(suggested: string): PartyIntakeSide {
  if (suggested === 'opposing') return 'OPPOSING'
  if (suggested === 'principal') return 'PRINCIPAL'
  // API 没有给出身份时保留可编辑的我方占位；调用方会把它标成「手选」提醒律师确认
  return 'PRINCIPAL'
}

/** 后端识别结果 → 可编辑预览行（去重、默认身份、库内已有档案标记）。 */
export function buildPartyIntakeRows(result: IntakePartyAnalyzeResult): PartyIntakeRow[] {
  const seen = new Set<string>()
  const rows: PartyIntakeRow[] = []
  const parties = result.verdict?.parties ?? []
  for (const party of parties) {
    const name = String(party.name ?? '').trim()
    const key = partyNameKey(name)
    if (!key || seen.has(key)) continue
    seen.add(key)
    const kind = party.kind ?? 'unknown'
    const entityType = entityTypeOf(kind, name)
    const matched = party.match_kind !== 'none' && party.client_id != null
    const isNatural = kind === 'natural' || entityType === 'natural'
    const suggestedSide = party.suggested_side ?? 'unknown'
    rows.push({
      id: `row-${rows.length}`,
      name,
      rawStatus: party.raw_status ?? '',
      legalStatus: party.legal_status ?? '',
      agents: (party.agents ?? []).map((a) => ({
        name: a.name ?? '',
        role: a.role ?? '',
        firm: a.firm ?? '',
        isLawyer: a.is_lawyer === true,
      })),
      side: sideOf(suggestedSide),
      sideManual: suggestedSide !== 'principal' && suggestedSide !== 'opposing',
      included: true,
      entityType,
      idNumber: party.credit_code ?? '',
      address: party.address ?? '',
      legalRepresentative: party.legal_representative ?? '',
      archiveKind: matched ? 'existing' : isNatural ? 'natural' : 'not_found',
      provider: '',
      clientId: matched ? (party.client_id ?? null) : null,
      clientLabel: matched ? (party.client_label ?? '') : '',
    })
  }
  return rows
}

/** 需要查企业信息的行：未命中库内档案、且不是自然人；单次最多前 10 项 */
export function enrichTargetsOf(rows: readonly PartyIntakeRow[]): PartyIntakeRow[] {
  return rows
    .filter((r) => r.archiveKind !== 'existing' && r.archiveKind !== 'natural' && r.entityType !== 'natural')
    .slice(0, 10)
}

export function toEnrichPayload(targets: readonly PartyIntakeRow[]): EnrichPartyInput[] {
  return targets.map((r) => ({
    name: r.name,
    entity_type: r.entityType,
    credit_code: r.idNumber,
  }))
}

function applyEnrichItem(row: PartyIntakeRow, item: EnrichPartyItem): void {
  if (item.outcome === 'matched_existing') {
    row.archiveKind = 'existing'
    row.clientId = item.client_id ?? null
    row.clientLabel = item.client_label || item.existing?.name || row.name
    const ex = item.existing
    if (ex) {
      if (!row.idNumber && ex.id_number) row.idNumber = ex.id_number
      if (!row.address && ex.address) row.address = ex.address
      if (!row.legalRepresentative && ex.legal_representative) row.legalRepresentative = ex.legal_representative
    }
    return
  }
  if (item.outcome === 'enriched') {
    row.archiveKind = 'enriched'
    row.provider = item.provider || ''
    const prefill = item.prefill
    row.idNumber = item.credit_code || prefill?.id_number || row.idNumber
    row.address = item.address || prefill?.address || row.address
    row.legalRepresentative = item.legal_representative || prefill?.legal_representative || row.legalRepresentative
    return
  }
  if (item.outcome === 'natural_skipped') {
    row.archiveKind = 'natural'
    return
  }
  row.archiveKind = 'not_found'
}

/**
 * 把 `enrich-parties` 的结果按 `source_indexes` 映射回行。
 * 后端请求内同名去重，`source_indexes` 是原始请求数组下标，对应 `targets`。
 */
export function mergeEnrichResult(
  rows: readonly PartyIntakeRow[],
  targets: readonly PartyIntakeRow[],
  res: EnrichPartiesResult,
): PartyIntakeRow[] {
  const next = rows.map((r) => ({ ...r, agents: r.agents.map((a) => ({ ...a })) }))
  const byId = new Map(next.map((r) => [r.id, r]))
  const done = new Set<string>()
  for (const item of res.items ?? []) {
    for (const idx of item.source_indexes ?? []) {
      const target = targets[idx]
      if (!target) continue
      const row = byId.get(target.id)
      if (!row) continue
      applyEnrichItem(row, item)
      done.add(row.id)
    }
  }
  for (const target of targets) {
    const row = byId.get(target.id)
    if (row && !done.has(row.id)) row.archiveKind = 'not_found'
  }
  return next
}

export function usePartyIntake({
  enrich,
  onConfirm,
}: {
  /** 批量查企业信息（只读）。不传 = 不补全，照常进预览 */
  enrich?: (parties: EnrichPartyInput[]) => Promise<EnrichPartiesResult>
  onConfirm?: (list: PartyIntakeSelection[]) => void
}) {
  /** null = 预览面板收起 */
  const [rows, setRows] = useState<PartyIntakeRow[] | null>(null)
  const [meta, setMeta] = useState<PartyIntakeMeta | null>(null)
  const [enriching, setEnriching] = useState(false)
  const generation = useRef(0)

  const start = useCallback(
    (result: IntakePartyAnalyzeResult, file: File, hint = '') => {
      const gen = ++generation.current
      const built = buildPartyIntakeRows(result)
      setRows(built)
      setMeta({
        filename: result.document?.filename || file.name,
        model: result.model ?? '',
        warnings: [...(result.warnings ?? []), ...(result.verdict?.warnings ?? [])],
        hint,
      })
      setEnriching(false)
      if (!enrich) return
      const targets = enrichTargetsOf(built)
      if (targets.length === 0) return
      setEnriching(true)
      void enrich(toEnrichPayload(targets))
        .then((res) => {
          if (generation.current !== gen) return
          setRows((prev) => (prev ? mergeEnrichResult(prev, targets, res) : prev))
        })
        .catch(() => {
          // 查企业失败不阻塞预览：行保持「未查到企业信息，可手动填写」，律师照常可以确认
        })
        .finally(() => {
          if (generation.current === gen) setEnriching(false)
        })
    },
    [enrich],
  )

  const cancel = useCallback(() => {
    generation.current += 1
    setRows(null)
    setMeta(null)
    setEnriching(false)
  }, [])

  const toggle = useCallback((id: string, included: boolean) => {
    setRows((prev) => (prev ? prev.map((r) => (r.id === id ? { ...r, included } : r)) : prev))
  }, [])

  const setSide = useCallback((id: string, side: PartyIntakeSide) => {
    setRows((prev) =>
      prev ? prev.map((r) => (r.id === id ? { ...r, side, sideManual: true } : r)) : prev,
    )
  }, [])

  const change = useCallback((id: string, patch: PartyIntakeFieldPatch) => {
    setRows((prev) => (prev ? prev.map((r) => (r.id === id ? { ...r, ...patch } : r)) : prev))
  }, [])

  const confirm = useCallback(() => {
    if (!rows) return
    const list: PartyIntakeSelection[] = rows
      .filter((r) => r.included)
      .map((r) => ({
        name: r.name,
        role: r.side,
        clientId: r.clientId,
        entityType: r.entityType,
        idNumber: r.idNumber.trim(),
        address: r.address.trim(),
        legalRepresentative: r.entityType === 'natural' ? '' : r.legalRepresentative.trim(),
      }))
    generation.current += 1
    setRows(null)
    setMeta(null)
    setEnriching(false)
    onConfirm?.(list)
  }, [onConfirm, rows])

  const selectedCount = rows?.filter((r) => r.included).length ?? 0

  return { rows, meta, enriching, selectedCount, start, cancel, toggle, setSide, change, confirm }
}

export type PartyIntakeController = ReturnType<typeof usePartyIntake>
