/**
 * 当事人库列表页（路由 `/parties`）。
 *
 * 页面职责只有编排：筛选栏（受控）+ 服务端分页表格 + 三态 + 多选浮条。
 * 数据与 URL 的往复在 `usePartyList`，勾选在 `usePartySelection`，
 * 行与筛选栏各自成件——本文件不写取数、不写它是怎么勾的。
 *
 * 入口不是导航栏（当事人库不是律师每天先看的东西）：⌘K 检索、业务页里的
 * `PartyLink`、以及直接贴 URL 才是它的三个入口。
 *
 * ## 为什么首屏上的是 LoadingBlock 而不是骨架屏
 *
 * 骨架的唯一价值是「数据到位时视口不跳」，前提是骨架行与真行同源同高。
 * 本页的真实行高取决于手机号/证件徽章的换行与否、以及 20 行到底占多少屏，
 * 而这些要连后端量（工作台那边就是量完 p50/p95 才敢只在高延迟时露骨架）。
 * 没量过就画骨架，等于用一个猜出来的高度换一次更明显的跳动。行结构类已抽成
 * `PARTY_ROW_SHELL`，量完直接照着它写 `PartyRowSkeleton` 即可，不必再动这里。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { Plus, Users } from 'lucide-react'
import { toast } from 'sonner'

import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'

import { EMPTY_FILTER } from '../domain'
import { usePartyList } from '../hooks/use-party-list'
import { usePartySelection } from '../hooks/use-party-selection'
import { PartyCreateDialog } from './PartyCreateDialog'
import { PartyFilterBar } from './PartyFilterBar'
import { PartyRow } from './PartyRow'

const NEW_PARTY_BTN =
  'inline-flex h-[33px] flex-none items-center gap-1 rounded-[10px] bg-foreground px-3.5 text-xs font-[550] text-background transition-colors hover:bg-foreground/90'

const GHOST_SM_BTN =
  'rounded-[9px] px-2.5 py-1 transition-colors hover:text-foreground disabled:pointer-events-none disabled:opacity-35'

export function PartyListPage() {
  const { filter, setFilter, setPage, clearFilters, items, total, totalPages, facets, isLoading, isFetching, error, refetch } =
    usePartyList()
  const selection = usePartySelection()
  const [createOpen, setCreateOpen] = useState(false)

  const pageIds = useMemo(() => items.map((p) => p.id), [items])
  const allOnPageSelected = pageIds.length > 0 && pageIds.every((id) => selection.selected.has(id))

  // 表头勾选框的三态：一页里只勾了一部分时给 indeterminate（原生 checkbox 只有 DOM 属性能表达它）
  const headerBox = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (headerBox.current) {
      headerBox.current.indeterminate = selection.count > 0 && !allOnPageSelected
    }
  }, [selection.count, allOnPageSelected])

  // 空态分两种：库里本来就没人和「筛掉了」。判据用全库口径 facets.total，
  // 而不是当前命中的 total——否则默认视图零命中会被误报成「库里没人」。
  const noFiltersActive =
    !filter.keyword.trim() &&
    filter.side === EMPTY_FILTER.side &&
    filter.clientType === EMPTY_FILTER.clientType &&
    !filter.hasCases &&
    !filter.onlyDuplicates &&
    !filter.includeArchived
  const emptyIsNoData = (facets?.total ?? 0) === 0 || (noFiltersActive && total === 0)

  const gotoPage = (page: number) => {
    setPage(page)
    window.scrollTo({ top: 0 })
  }

  return (
    <>
      <main className="app-page-enter mx-auto max-w-[1460px] px-7 pt-[30px] pb-[110px]">
        <div className="mb-3.5 flex flex-wrap items-center gap-4">
          <h1 className="text-[21px] font-[750] tracking-[-0.02em]">当事人</h1>
          {facets ? (
            <span className="text-xs whitespace-nowrap text-muted-foreground tabular-nums">
              共 <b className="font-semibold text-secondary-foreground">{facets.total}</b> 人 · 我方{' '}
              <b className="font-semibold text-secondary-foreground">{facets.ours}</b> · 对方{' '}
              <b className="font-semibold text-secondary-foreground">{facets.theirs}</b> · 有子项目{' '}
              <b className="font-semibold text-secondary-foreground">{facets.with_cases}</b>
            </span>
          ) : null}
          <button type="button" className={'ml-auto ' + NEW_PARTY_BTN} onClick={() => setCreateOpen(true)}>
            <Plus className="size-3.5" aria-hidden />
            新建当事人
          </button>
        </div>

        <div className="mb-3">
          <PartyFilterBar filter={filter} facets={facets} onChange={setFilter} />
        </div>

        {isLoading ? (
          <LoadingBlock text="正在加载当事人库…" className="py-16" />
        ) : error ? (
          <ErrorBlock
            error={error}
            fallback={error}
            onRetry={refetch}
            retryText="重试"
            className="mx-auto mt-10 max-w-lg px-5 py-4 text-sm"
          />
        ) : items.length === 0 ? (
          emptyIsNoData ? (
            <EmptyBlock
              icon={<Users className="size-6" aria-hidden />}
              action={
                <button type="button" className={NEW_PARTY_BTN} onClick={() => setCreateOpen(true)}>
                  <Plus className="size-3.5" aria-hidden />
                  新建当事人
                </button>
              }
            >
              当事人库里还没有人
            </EmptyBlock>
          ) : (
            <EmptyBlock
              action={
                <button
                  type="button"
                  className="cursor-pointer text-[12px] underline underline-offset-3 hover:text-foreground"
                  onClick={clearFilters}
                >
                  清除筛选
                </button>
              }
            >
              没有匹配的当事人
            </EmptyBlock>
          )
        ) : (
          <section className="overflow-hidden rounded-[14px] border border-border bg-card shadow-sm">
            <table className="w-full table-fixed border-collapse">
              <thead>
                <tr className="border-b border-border bg-secondary/30 text-[11px] text-muted-foreground">
                  <th className="w-10 py-2 pr-1 pl-4 text-left font-normal">
                    <input
                      ref={headerBox}
                      type="checkbox"
                      checked={allOnPageSelected}
                      onChange={(e) => selection.toggleAll(pageIds, e.target.checked)}
                      aria-label="选择本页全部当事人"
                      className="h-3 w-3 cursor-pointer accent-foreground"
                    />
                  </th>
                  <th className="py-2 pr-3 text-left font-[550]">姓名</th>
                  <th className="w-[72px] px-2 py-2 text-left font-[550]">阵营</th>
                  <th className="w-[92px] px-2 py-2 text-left font-[550]">类型</th>
                  <th className="w-[124px] px-2 py-2 text-left font-[550]">电话</th>
                  <th className="w-[64px] px-2 py-2 text-left font-[550]">在办</th>
                  <th className="w-[76px] px-2 py-2 text-left font-[550]">证件</th>
                  <th className="w-[86px] py-2 pr-4 pl-2 text-right font-[550]">更新</th>
                </tr>
              </thead>
              <tbody>
                {items.map((party) => (
                  <PartyRow
                    key={party.id}
                    party={party}
                    selected={selection.isSelected(party.id)}
                    onToggle={selection.toggle}
                  />
                ))}
              </tbody>
            </table>
          </section>
        )}

        {!isLoading && !error && totalPages > 1 ? (
          <div className="mt-7 flex items-center justify-center gap-5 text-xs text-muted-foreground">
            <button
              type="button"
              disabled={filter.page <= 1 || isFetching}
              className={GHOST_SM_BTN}
              onClick={() => gotoPage(filter.page - 1)}
            >
              ‹ 上一页
            </button>
            <span className="tabular-nums">
              第 {filter.page} / {totalPages} 页 · 共 {total} 人
            </span>
            <button
              type="button"
              disabled={filter.page >= totalPages || isFetching}
              className={GHOST_SM_BTN}
              onClick={() => gotoPage(filter.page + 1)}
            >
              下一页 ›
            </button>
          </div>
        ) : null}
      </main>

      {/* 多选浮条：只在真有勾选时出现，不占常驻纵向空间 */}
      {selection.count > 0 ? (
        <div className="fixed bottom-4 left-1/2 z-[60] flex -translate-x-1/2 items-center gap-3 rounded-xl border border-border bg-card px-4 py-2 shadow-2xl">
          <span className="text-[13px] font-medium tabular-nums">已选 {selection.count} 人</span>
          {/* 合并要选主档 + 改写全部关联（案件/合同/补充协议/企查/线索），后端交互留到 P2 */}
          <button
            type="button"
            disabled
            title="P2 上线"
            className="cursor-not-allowed rounded-md border border-border px-3 py-1.5 text-[12.5px] text-muted-foreground opacity-50"
          >
            合并
          </button>
          <button
            type="button"
            onClick={() => {
              toast('导出功能未实现')
            }}
            className="rounded-md border border-border px-3 py-1.5 text-[12.5px] font-medium text-secondary-foreground transition-colors hover:bg-secondary"
          >
            导出
          </button>
          <button
            type="button"
            onClick={selection.clear}
            className="text-[12px] text-muted-foreground hover:underline"
          >
            取消选择
          </button>
        </div>
      ) : null}

      {/* 新建弹窗由并行的另一个 lane 提供（`{open, onOpenChange, onCreated?}`） */}
      <PartyCreateDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreated={() => {
          setCreateOpen(false)
          refetch()
        }}
      />
    </>
  )
}
