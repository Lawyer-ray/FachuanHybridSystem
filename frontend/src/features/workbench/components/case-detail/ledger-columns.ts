/**
 * 案卷台账宽表的纯列模型：列元数据 + 列状态（宽度/可见性/行密度）归一化与持久化。
 *
 * 只做纯数据，不碰 React：渲染组件 `LedgerTable` 与案件概览的「案件清单」都以此为准。
 * 归一化对任何脏值都返回合法状态：未知列丢弃、缺失按 spec 补默认、列宽 clamp 到
 * [minWidth, maxWidth]、visible 非布尔回落 defaultVisible、全隐藏时保底第一列可见、
 * density 非法回落 comfortable；旧版 v1（`widths` + `hidden` 或裸 id 数组）迁移到 v2；
 * 列数 >64 或序列化超过 4KB 一律回落默认状态。localStorage 读写全部 try/catch。
 */

export type LedgerDensity = 'comfortable' | 'compact'
export type LedgerAlign = 'left' | 'right'

export interface LedgerColumnMeta<Id extends string = string> {
  id: Id
  label: string
  defaultWidth: number
  minWidth: number
  /** 列宽上限；缺失时用 `LEDGER_MAX_COLUMN_WIDTH` */
  maxWidth?: number
  align?: LedgerAlign
  defaultVisible: boolean
  sortable?: boolean
}

export type LedgerColumnId =
  | 'name'
  | 'numbers'
  | 'proc'
  | 'parties'
  | 'lawyers'
  | 'filed'
  | 'amount'
  | 'status'
  | 'cause'
  | 'deadline'

/** 案件台账的 10 列元数据（字段全部来自 `CaseListItem`，不造后端没有的列） */
export const LEDGER_COLUMN_SPECS: readonly LedgerColumnMeta<LedgerColumnId>[] = [
  { id: 'name', label: '案件名称', defaultWidth: 220, minWidth: 120, defaultVisible: true, sortable: true },
  { id: 'numbers', label: '案号', defaultWidth: 190, minWidth: 110, defaultVisible: true },
  { id: 'proc', label: '程序', defaultWidth: 96, minWidth: 68, defaultVisible: true, sortable: true },
  { id: 'parties', label: '当事人', defaultWidth: 220, minWidth: 120, defaultVisible: true },
  { id: 'lawyers', label: '承办律师', defaultWidth: 130, minWidth: 84, defaultVisible: true },
  { id: 'filed', label: '收案日', defaultWidth: 112, minWidth: 92, defaultVisible: true, sortable: true },
  { id: 'amount', label: '标的额', defaultWidth: 120, minWidth: 88, align: 'right', defaultVisible: true, sortable: true },
  { id: 'status', label: '状态', defaultWidth: 92, minWidth: 68, defaultVisible: true },
  { id: 'cause', label: '案由', defaultWidth: 168, minWidth: 96, defaultVisible: false, sortable: true },
  { id: 'deadline', label: '最近期限', defaultWidth: 128, minWidth: 96, defaultVisible: false, sortable: true },
]

export const LEDGER_COLUMN_STORAGE_KEY = 'fc.caseLedger.columns.v2'
export const LEDGER_COLUMN_LEGACY_STORAGE_KEY = 'fc.caseLedger.columns.v1'
export const LEDGER_MAX_COLUMNS = 64
export const LEDGER_MAX_STATE_BYTES = 4096
export const LEDGER_MAX_COLUMN_WIDTH = 480

export interface LedgerColumnEntry {
  id: string
  width: number
  visible: boolean
}

export interface LedgerColumnState {
  schemaVersion: 2
  columns: LedgerColumnEntry[]
  density: LedgerDensity
}

function clampWidth(meta: LedgerColumnMeta, width: unknown): number {
  const max = Math.max(meta.minWidth, meta.maxWidth ?? LEDGER_MAX_COLUMN_WIDTH)
  const min = Math.max(1, meta.minWidth)
  if (typeof width !== 'number' || !Number.isFinite(width)) {
    return Math.min(max, Math.max(min, meta.defaultWidth))
  }
  return Math.min(max, Math.max(min, Math.round(width)))
}

function asDensity(v: unknown): LedgerDensity {
  return v === 'compact' ? 'compact' : 'comfortable'
}

/** 旧版 v1 → v2：`{ widths?, hidden?, density? }` 或裸可见列 id 数组 */
function migrateV1(raw: unknown, spec: readonly LedgerColumnMeta[]): LedgerColumnState | null {
  if (Array.isArray(raw)) {
    if (!raw.every((x) => typeof x === 'string')) return null
    const visibleIds = new Set(raw)
    return {
      schemaVersion: 2,
      columns: spec.map((m) => ({
        id: m.id,
        width: clampWidth(m, m.defaultWidth),
        visible: visibleIds.has(m.id),
      })),
      density: 'comfortable',
    }
  }
  if (!raw || typeof raw !== 'object') return null
  const obj = raw as Record<string, unknown>
  const widths = obj.widths
  if (!widths || typeof widths !== 'object' || Array.isArray(widths)) return null
  const widthMap = widths as Record<string, unknown>
  const hidden = new Set(Array.isArray(obj.hidden) ? obj.hidden.filter((x): x is string => typeof x === 'string') : [])
  return {
    schemaVersion: 2,
    columns: spec.map((m) => ({
      id: m.id,
      width: clampWidth(m, widthMap[m.id]),
      visible: hidden.has(m.id) ? false : m.defaultVisible,
    })),
    density: asDensity(obj.density),
  }
}

export function defaultColumnState(
  spec: readonly LedgerColumnMeta[] = LEDGER_COLUMN_SPECS,
): LedgerColumnState {
  return {
    schemaVersion: 2,
    columns: spec.map((m) => ({
      id: m.id,
      width: clampWidth(m, m.defaultWidth),
      visible: m.defaultVisible,
    })),
    density: 'comfortable',
  }
}

export function normalizeColumnState(
  raw: unknown,
  spec: readonly LedgerColumnMeta[] = LEDGER_COLUMN_SPECS,
): LedgerColumnState {
  const fallback = () => defaultColumnState(spec)
  if (raw == null || typeof raw !== 'object') return fallback()
  try {
    if (JSON.stringify(raw).length > LEDGER_MAX_STATE_BYTES) return fallback()
  } catch {
    return fallback()
  }
  const obj = raw as Record<string, unknown>
  const hasColumns = Array.isArray(obj.columns)
  if (!hasColumns) {
    const migrated = migrateV1(raw, spec)
    return migrated ? enforceVisible(migrated, spec) : fallback()
  }
  const rawColumns = obj.columns as unknown[]
  if (rawColumns.length > LEDGER_MAX_COLUMNS) return fallback()

  // 先按原始列列表建索引；未知 id 不收，重复 id 只认第一条
  const byId = new Map<string, Record<string, unknown>>()
  for (const item of rawColumns) {
    if (!item || typeof item !== 'object') continue
    const entry = item as Record<string, unknown>
    if (typeof entry.id !== 'string') continue
    if (!byId.has(entry.id)) byId.set(entry.id, entry)
  }

  const state: LedgerColumnState = {
    schemaVersion: 2,
    columns: spec.map((m) => {
      const entry = byId.get(m.id)
      return {
        id: m.id,
        width: clampWidth(m, entry?.width),
        visible: typeof entry?.visible === 'boolean' ? entry.visible : m.defaultVisible,
      }
    }),
    density: asDensity(obj.density),
  }
  return enforceVisible(state, spec)
}

/** 至少保留 1 列可见：全被隐藏/全部 defaultVisible=false 时把第一列亮出来 */
function enforceVisible(state: LedgerColumnState, spec: readonly LedgerColumnMeta[]): LedgerColumnState {
  if (state.columns.length === 0) return state
  if (state.columns.some((c) => c.visible)) return state
  const first = spec[0]?.id ?? state.columns[0]?.id
  return {
    ...state,
    columns: state.columns.map((c) => (c.id === first ? { ...c, visible: true } : c)),
  }
}

export function setColumnWidth(
  state: LedgerColumnState,
  id: string,
  width: number,
  spec: readonly LedgerColumnMeta[] = LEDGER_COLUMN_SPECS,
): LedgerColumnState {
  const meta = spec.find((m) => m.id === id)
  if (!meta) return state
  const next = clampWidth(meta, width)
  let changed = false
  const columns = state.columns.map((c) => {
    if (c.id !== id) return c
    changed = c.width !== next
    return changed ? { ...c, width: next } : c
  })
  return changed ? { ...state, columns } : state
}

/** 切换列的可见性；关闭最后一列可见列时原样返回（保底 1 列） */
export function toggleColumn(state: LedgerColumnState, id: string): LedgerColumnState {
  const target = state.columns.find((c) => c.id === id)
  if (!target) return state
  if (target.visible && state.columns.filter((c) => c.visible).length <= 1) return state
  return {
    ...state,
    columns: state.columns.map((c) => (c.id === id ? { ...c, visible: !c.visible } : c)),
  }
}

export function setDensity(state: LedgerColumnState, density: LedgerDensity): LedgerColumnState {
  if (density !== 'compact' && density !== 'comfortable') return state
  if (state.density === density) return state
  return { ...state, density }
}

/** 按状态里的可见性过滤出实际要渲染的列及最终列宽（保持 spec 顺序） */
export function resolveVisibleColumns<T extends LedgerColumnMeta>(
  state: LedgerColumnState,
  columns: readonly T[],
): Array<{ column: T; width: number }> {
  const byId = new Map(state.columns.map((c) => [c.id, c]))
  const out: Array<{ column: T; width: number }> = []
  for (const column of columns) {
    const entry = byId.get(column.id)
    if (entry && !entry.visible) continue
    out.push({ column, width: entry ? clampWidth(column, entry.width) : clampWidth(column, column.defaultWidth) })
  }
  return out
}

export function loadColumnState(
  spec: readonly LedgerColumnMeta[] = LEDGER_COLUMN_SPECS,
): LedgerColumnState {
  if (typeof window === 'undefined') return defaultColumnState(spec)
  try {
    const raw = window.localStorage.getItem(LEDGER_COLUMN_STORAGE_KEY)
    if (raw) return normalizeColumnState(JSON.parse(raw), spec)
    const legacy = window.localStorage.getItem(LEDGER_COLUMN_LEGACY_STORAGE_KEY)
    if (legacy) return normalizeColumnState(JSON.parse(legacy), spec)
  } catch {
    // 隐私模式 / 坏 JSON / 配额：回落默认
  }
  return defaultColumnState(spec)
}

export function saveColumnState(state: LedgerColumnState): void {
  if (typeof window === 'undefined') return
  try {
    const text = JSON.stringify(state)
    if (text.length > LEDGER_MAX_STATE_BYTES) return
    window.localStorage.setItem(LEDGER_COLUMN_STORAGE_KEY, text)
  } catch {
    // 隐私模式 / 配额超限：忽略，列配置只在本次会话生效
  }
}
