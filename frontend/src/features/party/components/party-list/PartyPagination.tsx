/**
 * 当事人库分页器：每页条数 + 首页/上一页 + 页码组 + 下一页/末页 + 总数。
 *
 * 从 `PartyListPage` 抽出来的理由只有一条：页面已经压到 450 行硬红线边上，而这块
 * 是**纯展示 + 两个回调**，与筛选/表格/抽屉没有任何共享状态。抽出来之后页面只剩编排。
 *
 * 页码组规则：总页数 ≤ 7 直接全列；再多就当前页前后各 2 页、首页与末页常驻，
 * 断开处折成 `…`——折 … 是为了「既不把 40 页铺满一行，也永远能一键跳到两头」。
 */

import { PAGE_SIZE_OPTIONS } from './party-list-rules'

const GHOST_SM_BTN =
  'rounded-[9px] px-2.5 py-1 transition-colors hover:text-foreground disabled:pointer-events-none disabled:opacity-35'

const PAGE_NUM_BTN =
  'min-w-[26px] rounded-[9px] px-2 py-1 tabular-nums transition-colors hover:bg-secondary hover:text-foreground disabled:pointer-events-none disabled:opacity-35'
const PAGE_NUM_ACTIVE = 'min-w-[26px] cursor-pointer rounded-[9px] bg-foreground px-2 py-1 font-[550] text-background tabular-nums'

function pageSlots(page: number, totalPages: number): Array<number | 'gap'> {
  if (totalPages <= 7) return Array.from({ length: totalPages }, (_, i) => i + 1)
  const wanted = new Set<number>([1, totalPages])
  for (let p = page - 2; p <= page + 2; p += 1) {
    if (p >= 1 && p <= totalPages) wanted.add(p)
  }
  const slots: Array<number | 'gap'> = []
  let prev = 0
  for (const p of [...wanted].sort((a, b) => a - b)) {
    if (prev > 0 && p - prev > 1) slots.push('gap')
    slots.push(p)
    prev = p
  }
  return slots
}

export function PartyPagination({
  page,
  totalPages,
  total,
  pageSize,
  isFetching,
  onPage,
  onPageSize,
}: {
  page: number
  totalPages: number
  total: number
  pageSize: number
  /** 翻页请求在途：禁用页码，避免连点把请求叠起来 */
  isFetching: boolean
  onPage: (page: number) => void
  onPageSize: (size: number) => void
}) {
  return (
    <div className="mt-7 flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-xs text-muted-foreground">
      <label className="flex items-center gap-1.5">
        每页
        <select
          aria-label="每页条数"
          value={pageSize}
          onChange={(e) => onPageSize(Number(e.target.value))}
          className="h-7 rounded-[7px] border border-border-light bg-transparent px-1.5 tabular-nums outline-none hover:border-border focus-visible:border-ring"
        >
          {PAGE_SIZE_OPTIONS.map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
        条
      </label>

      {totalPages > 1 ? (
        <nav aria-label="分页" className="flex flex-wrap items-center gap-1">
          <button type="button" disabled={page <= 1 || isFetching} className={GHOST_SM_BTN} onClick={() => onPage(1)}>
            首页
          </button>
          <button
            type="button"
            disabled={page <= 1 || isFetching}
            className={GHOST_SM_BTN}
            onClick={() => onPage(page - 1)}
          >
            上一页
          </button>
          {pageSlots(page, totalPages).map((slot, index) =>
            slot === 'gap' ? (
              // key 用位置：一屏里可能同时出现两段 …，页码本身反而唯一不了
              <span key={`gap-${index}`} aria-hidden className="px-0.5">
                …
              </span>
            ) : (
              <button
                key={slot}
                type="button"
                aria-current={slot === page ? 'page' : undefined}
                disabled={isFetching}
                onClick={() => onPage(slot)}
                className={slot === page ? PAGE_NUM_ACTIVE : PAGE_NUM_BTN}
              >
                {slot}
              </button>
            ),
          )}
          <button
            type="button"
            disabled={page >= totalPages || isFetching}
            className={GHOST_SM_BTN}
            onClick={() => onPage(page + 1)}
          >
            下一页
          </button>
          <button
            type="button"
            disabled={page >= totalPages || isFetching}
            className={GHOST_SM_BTN}
            onClick={() => onPage(totalPages)}
          >
            末页
          </button>
        </nav>
      ) : null}

      <span className="tabular-nums">共 {total} 人</span>
    </div>
  )
}
