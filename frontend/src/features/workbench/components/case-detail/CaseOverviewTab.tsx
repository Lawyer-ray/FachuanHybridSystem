import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowUp } from 'lucide-react'

import { caseDetail } from '@/app/paths'

import { listCasesByContract } from '../../api'
import { fmtCNDate, fmtMoney } from '../../domain'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { CaseListItem, ContractListItem } from '../../types'
import { BasicInfoCard } from './CaseBasicInfoCard'
import { LawyersCard } from './CaseLawyersCard'
import { CaseNumbersCard } from './CaseNumbersCard'
import { PartiesCard } from './CasePartiesCard'
import { ConflictCard, MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'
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
  conflict: '利冲预检',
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
 * 案件独立页「概览」页签：就绪度（起诉/答辩条件）· 材料齐备度 · 利冲预检 ·
 * 基本信息（可编辑）· 案号 · 当事人 · 办案律师 · 案件清单（同项目案件宽表）。
 *
 * 这几块在项目页里没有位置（案件卡要在一屏里塞日志/文件夹/证据），但「这个案子现在
 * 能不能递、还缺什么、有没有冲突」是律师最先要看的答案——后端 `cases` 域早已提供
 * 三个只读判断端点，这里第一次把结论摆到律师面前。
 *
 * 块顺序可自定义（上移 / 下移，首块「就绪与材料」钉死不可移动），按律师习惯持久化到
 * localStorage；「恢复默认顺序」一键回到默认布局。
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
  const [ledgerState, setLedgerState] = useState<LedgerColumnState>(() => loadColumnState())
  const [ledgerSort, setLedgerSort] = useState<LedgerSort | null>(null)

  useEffect(() => {
    saveOrder(order)
  }, [order])

  useEffect(() => {
    saveColumnState(ledgerState)
  }, [ledgerState])

  // 同项目案件：与 `useCaseDetail.siblingsQ` 共用 cache key，不额外发请求；
  // 无项目（孤案）或请求失败/为空时回落成单条本案。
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

  function renderBlock(id: OverviewBlockId) {
    switch (id) {
      case 'readiness-material':
        return (
          <div className="grid gap-[18px] @min-[980px]:grid-cols-2">
            <ReadinessCard caseId={caseId} />
            <MaterialStatusCard caseId={caseId} />
          </div>
        )
      case 'conflict':
        return <ConflictCard caseId={caseId} />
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
    // 不低于 1：首格永远留给钉住的块
    return target >= 1 && target < order.length
  }

  return (
    <div className="space-y-[18px]">
      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => setOrder(defaultOrder())}
          className="cursor-pointer rounded-tag px-1 py-0.5 text-small text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          恢复默认顺序
        </button>
      </div>
      {order.map((id) => {
        const label = BLOCK_LABELS[id]
        const upDisabled = !canMove(id, -1)
        const downDisabled = !canMove(id, 1)
        return (
          <div key={id} className="relative" data-overview-block={id}>
            <div className="absolute -top-3 right-2 z-10 flex items-center gap-0.5 rounded-ctl border border-border bg-card px-0.5">
              <button
                type="button"
                aria-label={`上移 ${label}`}
                title={`上移 ${label}`}
                disabled={upDisabled}
                onClick={() => setOrder((prev) => moveBlock(prev, id, -1))}
                className="grid size-6 cursor-pointer place-items-center rounded-tag text-muted-foreground outline-none transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-muted-foreground pointer-coarse:size-11"
              >
                <ArrowUp className="size-3" aria-hidden />
              </button>
              <button
                type="button"
                aria-label={`下移 ${label}`}
                title={`下移 ${label}`}
                disabled={downDisabled}
                onClick={() => setOrder((prev) => moveBlock(prev, id, 1))}
                className="grid size-6 cursor-pointer place-items-center rounded-tag text-muted-foreground outline-none transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-muted-foreground pointer-coarse:size-11"
              >
                <ArrowDown className="size-3" aria-hidden />
              </button>
            </div>
            {renderBlock(id)}
          </div>
        )
      })}
    </div>
  )
}
