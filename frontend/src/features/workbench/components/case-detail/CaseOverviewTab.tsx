import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'

import { caseDetail } from '@/app/paths'

import { listCasesByContract } from '../../api'
import { fmtCNDate, fmtMoney } from '../../domain'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { CaseListItem } from '../../types'
import { MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'
import { LedgerTable, type LedgerColumnSpec, type LedgerSort } from './LedgerTable'
import {
  LEDGER_COLUMN_SPECS,
  loadColumnState,
  saveColumnState,
  type LedgerColumnId,
  type LedgerColumnState,
} from './ledger-columns'
import { caseLawyers } from './domain'
import { SectionCard } from './SectionCard'

const EMPTY_CELL = '—'

/** 法律期限：取本案日志提醒里未过期的最近一条；全过期则取最后一条；无则空串 */
function nextDeadlineOf(row: CaseListItem, today: string): string {
  const dues = (row.logs ?? [])
    .flatMap((l) => l.reminders ?? [])
    .map((r) => r.due_at)
    .filter((d): d is string => Boolean(d))
    .sort()
  return dues.find((d) => d.slice(0, 10) >= today) ?? dues[dues.length - 1] ?? ''
}

/** 同项目案件台账的单元格渲染：字段全部来自 `CaseListItem`，空值统一 `—` */
const LEDGER_RENDERERS: Record<LedgerColumnId, (row: CaseListItem) => ReactNode> = {
  name: (row) => (
    <a
      href={caseDetail(row.id, row.contract_id)}
      className="block truncate font-[600] text-secondary-foreground underline-offset-2 hover:text-foreground hover:underline"
    >
      {row.name}
    </a>
  ),
  numbers: (row) => (row.case_numbers ?? []).map((n) => n.number).filter(Boolean).join('、') || EMPTY_CELL,
  proc: (row) => row.current_stage || EMPTY_CELL,
  parties: (row) =>
    (row.parties ?? [])
      .map((p) => `${p.legal_status || '当事人'}：${p.client_detail?.name || ''}`)
      .filter((s) => s.trim().length > 0)
      .join('、') || EMPTY_CELL,
  lawyers: (row) => caseLawyers(row).map((l) => l.name).join('、') || EMPTY_CELL,
  filed: (row) => fmtCNDate(row.start_date) || EMPTY_CELL,
  amount: (row) => fmtMoney(row.target_amount) ?? EMPTY_CELL,
  status: (row) => row.status || EMPTY_CELL,
  cause: (row) => row.cause_of_action || EMPTY_CELL,
  deadline: (row) => {
    const next = nextDeadlineOf(row, new Date().toISOString().slice(0, 10))
    return next ? fmtCNDate(next) : EMPTY_CELL
  },
}

const CASE_LEDGER_COLUMNS: LedgerColumnSpec<CaseListItem>[] = LEDGER_COLUMN_SPECS.map((meta) => ({
  ...meta,
  render: LEDGER_RENDERERS[meta.id],
}))

/** 按列头排序：只对 spec 里标了 sortable 的列生效，返回新数组 */
function sortCases(rows: CaseListItem[], sort: LedgerSort | null): CaseListItem[] {
  if (!sort) return rows
  const dir = sort.dir === 'asc' ? 1 : -1
  const today = new Date().toISOString().slice(0, 10)
  const text = (row: CaseListItem): string => {
    switch (sort.id) {
      case 'name':
        return row.name || ''
      case 'proc':
        return row.current_stage || ''
      case 'filed':
        return row.start_date || ''
      case 'cause':
        return row.cause_of_action || ''
      case 'deadline':
        return nextDeadlineOf(row, today)
      case 'amount':
        return String(Number(row.target_amount ?? 0))
      default:
        return ''
    }
  }
  return [...rows].sort((a, b) => {
    if (sort.id === 'amount') {
      return (Number(a.target_amount ?? 0) - Number(b.target_amount ?? 0)) * dir
    }
    return text(a).localeCompare(text(b), 'zh-CN') * dir
  })
}

/**
 * 案件独立页「概览」左主列：放需要宽空间的办理诊断与宽表——
 * 案件就绪度 · 材料齐备度 · 同项目案件清单。
 *
 * 结构化档案卡（期限 / 基本信息 / 案号 / 当事人 / 办案律师）归位到右栏
 * `CaseOverviewRail`，让中屏与宽屏下左右两列高度均衡、零重复。
 */
export function CaseOverviewTab({
  raw,
  caseId,
}: {
  raw: CaseListItem
  caseId: number
}) {
  const [ledgerState, setLedgerState] = useState<LedgerColumnState>(() => loadColumnState())
  const [ledgerSort, setLedgerSort] = useState<LedgerSort | null>(null)

  useEffect(() => {
    saveColumnState(ledgerState)
  }, [ledgerState])

  const contractId = raw.contract_id ?? null
  const casesQ = useQuery({
    queryKey: workbenchKeys.contractCases(contractId ?? 0),
    queryFn: () => listCasesByContract(contractId as number),
    enabled: contractId != null,
    staleTime: 60_000,
  })
  const ledgerRows = useMemo(() => {
    const list = casesQ.data && casesQ.data.length > 0 ? casesQ.data : [raw]
    return sortCases(list, ledgerSort)
  }, [casesQ.data, raw, ledgerSort])

  return (
    <div className="@container space-y-[18px]">
      <div className="grid gap-[18px] @min-[760px]:grid-cols-2">
        <ReadinessCard caseId={caseId} />
        <MaterialStatusCard caseId={caseId} caseName={raw.name} />
      </div>
      <SectionCard title={`案件清单 · ${ledgerRows.length}`}>
        <LedgerTable
          rows={ledgerRows}
          columns={CASE_LEDGER_COLUMNS}
          columnState={ledgerState}
          onColumnStateChange={setLedgerState}
          rowKey={(row) => row.id}
          sort={ledgerSort}
          onSort={setLedgerSort}
          caption="同项目案件清单"
          empty={<p className="py-6 text-center text-small text-muted-foreground">同项目下还没有其他案件。</p>}
        />
      </SectionCard>
    </div>
  )
}
