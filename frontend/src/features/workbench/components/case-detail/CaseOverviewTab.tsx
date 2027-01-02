import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, ArrowUpDown, RotateCcw } from 'lucide-react'

import { caseDetail } from '@/app/paths'

import { listCasesByContract } from '../../api'
import { fmtCNDate, fmtMoney } from '../../domain'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { CaseListItem, ContractListItem } from '../../types'
import { BasicInfoCard } from './CaseBasicInfoCard'
import { LawyersCard } from './CaseLawyersCard'
import { CaseNumbersCard } from './CaseNumbersCard'
import { PartiesCard } from './CasePartiesCard'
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
import {
  PINNED_FIRST,
  defaultOrder,
  loadOrder,
  moveBlock,
  saveOrder,
  type OverviewBlockId,
} from './overview-block-order'

const BLOCK_LABELS: Record<OverviewBlockId, string> = {
  'readiness-material': '就绪与材料',
  basic: '基本信息',
  numbers: '案号',
  parties: '当事人',
  lawyers: '办案律师',
  ledger: '案件清单',
}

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
 * 案件独立页「概览」页签：就绪度（起诉/答辩条件）· 材料齐备度 ·
 * 基本信息（可编辑）· 案号 · 当事人 · 办案律师 · 案件清单（同项目案件宽表）。
 *
 * 说明：
 * - 利益冲突审查属于项目（合同）层面，已归位到项目立项/编辑/项目详情页，不再混入案件页。
 * - 根容器自带 `@container`：首块两栏（`@min-[680px]:grid-cols-2`）按概览列自身净宽判断，
 *   不再误用 `<main>` 宽度导致窄列下把就绪度与材料卡挤成细条。
 * - 块顺序支持显式进入「调整顺序」模式编辑（不常驻悬浮 `↑ ↓` 胶囊遮挡卡片顶边），
 *   默认状态下顶部与右栏 `CaseDetailRail` 齐平。
 */
export function CaseOverviewTab({
  raw,
  contract,
  caseId,
  onChanged,
}: {
  raw: CaseListItem
  contract: ContractListItem | null
  caseId: number
  /** 任何写操作后刷新案件本体 / 合同 / 同项目案件 */
  onChanged: () => void
}) {
  const [order, setOrder] = useState<OverviewBlockId[]>(() => loadOrder())
  const [sorting, setSorting] = useState(false)
  const [ledgerState, setLedgerState] = useState<LedgerColumnState>(() => loadColumnState())
  const [ledgerSort, setLedgerSort] = useState<LedgerSort | null>(null)

  useEffect(() => {
    saveOrder(order)
  }, [order])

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

  const isCustomOrder = useMemo(() => {
    const def = defaultOrder()
    return order.length !== def.length || order.some((id, i) => id !== def[i])
  }, [order])

  function renderBlock(id: OverviewBlockId) {
    switch (id) {
      case 'readiness-material':
        return (
          <div className="grid gap-[18px] @min-[680px]:grid-cols-2">
            <ReadinessCard caseId={caseId} />
            <MaterialStatusCard caseId={caseId} caseName={raw.name} />
          </div>
        )
      case 'basic':
        return <BasicInfoCard raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      case 'numbers':
        return <CaseNumbersCard raw={raw} caseId={caseId} onChanged={onChanged} />
      case 'parties':
        return <PartiesCard raw={raw} caseId={caseId} onChanged={onChanged} />
      case 'lawyers':
        return <LawyersCard raw={raw} onChanged={onChanged} />
      case 'ledger':
        return (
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
        )
    }
  }

  function canMove(id: OverviewBlockId, delta: -1 | 1): boolean {
    if (id === PINNED_FIRST) return false
    const idx = order.indexOf(id)
    if (idx < 0) return false
    const target = idx + delta
    return target >= 1 && target < order.length
  }

  return (
    <div className="@container space-y-[18px]">
      {order.map((id) => {
        const label = BLOCK_LABELS[id]
        const movable = id !== PINNED_FIRST
        const upDisabled = !canMove(id, -1)
        const downDisabled = !canMove(id, 1)
        return (
          <div key={id} className="space-y-1.5" data-overview-block={id}>
            {sorting && movable && (
              <div className="flex items-center justify-between rounded-ctl border border-border-light bg-secondary px-3 py-1 text-meta text-muted-foreground">
                <span>{label}</span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    aria-label={`上移 ${label}`}
                    title={`上移 ${label}`}
                    disabled={upDisabled}
                    onClick={() => setOrder((prev) => moveBlock(prev, id, -1))}
                    className="grid size-6 cursor-pointer place-items-center rounded-tag text-muted-foreground outline-none transition-colors hover:bg-card hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-30 pointer-coarse:size-11"
                  >
                    <ArrowUp className="size-3" aria-hidden />
                  </button>
                  <button
                    type="button"
                    aria-label={`下移 ${label}`}
                    title={`下移 ${label}`}
                    disabled={downDisabled}
                    onClick={() => setOrder((prev) => moveBlock(prev, id, 1))}
                    className="grid size-6 cursor-pointer place-items-center rounded-tag text-muted-foreground outline-none transition-colors hover:bg-card hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-30 pointer-coarse:size-11"
                  >
                    <ArrowDown className="size-3" aria-hidden />
                  </button>
                </div>
              </div>
            )}
            {renderBlock(id)}
          </div>
        )
      })}

      <div className="flex items-center justify-end gap-3 pt-1">
        {(sorting || isCustomOrder) && (
          <button
            type="button"
            onClick={() => setOrder(defaultOrder())}
            className="inline-flex cursor-pointer items-center gap-1 rounded-tag px-1.5 py-0.5 text-meta text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
          >
            <RotateCcw className="size-3" aria-hidden />
            恢复默认顺序
          </button>
        )}
        <button
          type="button"
          onClick={() => setSorting((v) => !v)}
          className="inline-flex cursor-pointer items-center gap-1 rounded-tag px-1.5 py-0.5 text-meta text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          <ArrowUpDown className="size-3" aria-hidden />
          {sorting ? '完成排序' : '调整顺序'}
        </button>
      </div>
    </div>
  )
}
