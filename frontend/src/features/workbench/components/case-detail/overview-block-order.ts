/**
 * 案件独立页「概览」块顺序：纯函数 + localStorage 持久化。
 *
 * `ledger` 是末尾追加的「案件清单」块（7 块）；旧存储只有 6 块时 `normalizeOrder`
 * 会按 `OVERVIEW_BLOCK_IDS` 顺序自动补尾，不用升 schema 版本。
 *
 * 约束：
 * - 首块钉死为 `PINNED_FIRST`（就绪与材料）：正常/脏数据都强制回首位，且不可上移。
 * - `normalizeOrder` 对任意脏值都返回合法序列（未知 id 丢弃、重复去重、缺块按默认序补尾、
 *   超长截断），保证渲染端永远不会因坏数据缺块或崩掉。
 * - localStorage 读写全部 try/catch 兜底：隐私模式 / 配额 / SSR（无 window）均回落默认序。
 */
export const OVERVIEW_BLOCK_IDS = ["readiness-material", "conflict", "basic", "numbers", "parties", "lawyers", "ledger"] as const
export type OverviewBlockId = (typeof OVERVIEW_BLOCK_IDS)[number]
export const PINNED_FIRST: OverviewBlockId = "readiness-material"
export const MAX_OVERVIEW_BLOCKS = 64
export const OVERVIEW_ORDER_STORAGE_KEY = "fc.caseOverview.blockOrder.v1"

export function defaultOrder(): OverviewBlockId[] {
  return [...OVERVIEW_BLOCK_IDS]
}

/** 只保留 knownIds 里的字符串；去重、未知丢弃、缺失按 known 顺序补尾、超长截断。 */
function sanitizeIds(rawList: unknown, knownIds: readonly string[]): string[] {
  const known = new Set(knownIds)
  const seen = new Set<string>()
  const out: string[] = []
  if (Array.isArray(rawList)) {
    for (const item of rawList) {
      if (typeof item !== "string") continue
      if (!known.has(item)) continue
      if (seen.has(item)) continue
      seen.add(item)
      out.push(item)
      if (out.length >= MAX_OVERVIEW_BLOCKS) break
    }
  }
  for (const id of knownIds) {
    if (out.length >= MAX_OVERVIEW_BLOCKS) break
    if (seen.has(id)) continue
    seen.add(id)
    out.push(id)
  }
  return out
}

export function normalizeOrder(
  raw: unknown,
  knownIds: readonly string[] = OVERVIEW_BLOCK_IDS,
): OverviewBlockId[] {
  const known = knownIds
  let rawList: unknown = raw
  if (
    raw &&
    typeof raw === "object" &&
    !Array.isArray(raw) &&
    Array.isArray((raw as { order?: unknown }).order)
  ) {
    rawList = (raw as { order: unknown[] }).order
  }
  const clean = sanitizeIds(rawList, known)
  // 钉首块：若 PINNED_FIRST 在已知集合里，就强制放最前
  if (known.includes(PINNED_FIRST)) {
    const rest = clean.filter((id) => id !== PINNED_FIRST)
    return [PINNED_FIRST, ...rest] as OverviewBlockId[]
  }
  return clean as OverviewBlockId[]
}

export function moveBlock(
  order: OverviewBlockId[],
  id: OverviewBlockId,
  delta: -1 | 1,
): OverviewBlockId[] {
  if (id === PINNED_FIRST) return order
  const idx = order.indexOf(id)
  if (idx < 0) return order
  const target = idx + delta
  if (target < 0 || target >= order.length) return order
  // 不允许把块挪到钉住的首块之前
  if (target === 0 && order[0] === PINNED_FIRST) return order
  const next = [...order]
  next.splice(idx, 1)
  // 直接用入参 id（与 order[idx] 同一值），避免 noUncheckedIndexedAccess 下的 undefined
  next.splice(target, 0, id)
  return next
}

export function serializeOrder(order: OverviewBlockId[]): { schemaVersion: 1; order: OverviewBlockId[] } {
  return { schemaVersion: 1, order: [...order] }
}

export function loadOrder(): OverviewBlockId[] {
  if (typeof window === "undefined") return defaultOrder()
  try {
    const raw = window.localStorage.getItem(OVERVIEW_ORDER_STORAGE_KEY)
    if (!raw) return defaultOrder()
    return normalizeOrder(JSON.parse(raw))
  } catch {
    return defaultOrder()
  }
}

export function saveOrder(order: OverviewBlockId[]): void {
  if (typeof window === "undefined") return
  try {
    window.localStorage.setItem(OVERVIEW_ORDER_STORAGE_KEY, JSON.stringify(serializeOrder(order)))
  } catch {
    // 隐私模式 / 配额超限：忽略，顺序只在本次会话生效
  }
}
