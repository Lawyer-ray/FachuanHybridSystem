/**
 * 当事人库列表页（路由 `/clients`）。
 *
 * 页面职责只有编排：筛选栏（受控）+ 服务端分页表格 + 三态 + 多选浮条。
 * 数据与 URL 的往复在 `usePartyList`，勾选在 `usePartySelection`，
 * 行与筛选栏各自成件——本文件不写取数、不写它是怎么勾的。
 *
 * 入口不是导航栏（当事人库不是律师每天先看的东西）：⌘K 检索、业务页里的
 * `PartyLink`、以及直接贴 URL 才是它的三个入口。
 *
 * **本页没有「新建当事人」按钮**：建档入口已统一到顶部「＋ 新建」菜单
 * （`components/shared/navbar-new-menu.tsx`）。同一件事在页头和导航栏各有一颗按钮，
 * 迟早会长成两种能力（2026-12 就是这样：页头那颗少了证件识别与查企业）。
 *
 * ## 为什么首屏上的是 LoadingBlock 而不是骨架屏
 *
 * 骨架的唯一价值是「数据到位时视口不跳」，前提是骨架行与真行同源同高。
 * 本页的真实行高取决于手机号/证件徽章的换行与否、以及 20 行到底占多少屏，
 * 而这些要连后端量（工作台那边就是量完 p50/p95 才敢只在高延迟时露骨架）。
 * 没量过就画骨架，等于用一个猜出来的高度换一次更明显的跳动。行结构类已抽成
 * `PARTY_ROW_SHELL`，量完直接照着它写 `PartyRowSkeleton` 即可，不必再动这里。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Users } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router'
import { toast } from 'sonner'

import { clientDetail, ROUTES } from '@/app/paths'
import { useUiPageState, useUiPendingAction } from '@/features/copilot/ui-tools/contract'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { useMediaQuery } from '@/hooks/use-media'

import { EMPTY_FILTER } from '../domain'
import { usePartyList } from '../hooks/use-party-list'
import { usePartySelection } from '../hooks/use-party-selection'
import type { PartyListSort } from '../types'
import { PARTY_UI_ACTION_EVENT, partyActionFromRequest, type PartyUiActionDetail } from '../ui-actions'
import { PartyCard } from './PartyCard'
import { PartyCreateDialog } from './PartyCreateDialog'
import { PartyFilterBar } from './PartyFilterBar'
import { PartyPagination } from './party-list/PartyPagination'
import { SORT_OPTIONS } from './party-list/party-list-rules'
import { SortableTh } from './party-list/SortableTh'
import { PartyPreviewSheet } from './PartyPreviewSheet'
import { PartyRow } from './PartyRow'

export function PartyListPage() {
  const { filter, setFilter, setPage, clearFilters, items, total, totalPages, facets, isLoading, isFetching, error, refetch } =
    usePartyList()
  const selection = usePartySelection()
  // 手机（<680px）：8 列横滚表格只能看到姓名+阵营 → 卡片行；桌面仍表格。
  // 用 useMediaQuery 而不是 CSS 显隐：两套 DOM 并存会让同名链接出现两份（读屏重复、
  // getByRole 撞车）；jsdom 无 matchMedia → 默认 false → 表格路径（既有单测不受影响）。
  const isNarrow = useMediaQuery('(max-width: 679.98px)')
  const navigate = useNavigate()
  const location = useLocation()
  /** BOT 动作「打开新建当事人」用：本页刻意没有常驻按钮，弹窗只由顶部菜单或 BOT 打开 */
  const [createOpen, setCreateOpen] = useState(false)
  /**
   * 速览抽屉：`open` 与 `partyId` 分开存（关闭时保留最后一份 id），Radix 才能把滑出
   * 动画播完再卸载——与项目列表的 `DealSheet` 同一个开关模型。
   */
  const [previewId, setPreviewId] = useState<number | null>(null)
  const [previewOpen, setPreviewOpen] = useState(false)
  /** 打开抽屉前的焦点元素：关闭后还给它（模态唯一的键盘「回去」路径） */
  const previewReturnFocus = useRef<HTMLElement | null>(null)
  const openPreview = useCallback((id: number) => {
    previewReturnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setPreviewId(id)
    setPreviewOpen(true)
  }, [])
  const closePreview = useCallback((next: boolean) => {
    setPreviewOpen(next)
    if (next) return
    // Radix 在真实浏览器里一般会自己还焦点，但 jsdom 与「换一个模态实现」都不保证；
    // 兜这一下，键盘用户关掉抽屉后不会掉到 <body>
    const target = previewReturnFocus.current
    previewReturnFocus.current = null
    if (target) window.setTimeout(() => target.focus?.(), 0)
  }, [])

  /**
   * BOT 页面动作（`features/party/ui-actions.ts` → 这里）。
   *
   * 三条动作共用 `/clients` 前缀，所以 `/clients/:id` 也会收到；本页只认自己那两条，
   * 分享链接是 360 的事。`openPreview` 顺手记了返回焦点，别绕过它直接改 state。
   */
  const handlePartyAction = useCallback(
    (detail: PartyUiActionDetail | undefined) => {
      if (!detail) return
      if (detail.action === 'open-create') setCreateOpen(true)
      else if (detail.action === 'open-preview' && typeof detail.id === 'number') openPreview(detail.id)
    },
    [openPreview],
  )

  useEffect(() => {
    const onEvent = (e: Event) =>
      handlePartyAction((e as CustomEvent<PartyUiActionDetail | undefined>).detail)
    window.addEventListener(PARTY_UI_ACTION_EVENT, onEvent)
    return () => window.removeEventListener(PARTY_UI_ACTION_EVENT, onEvent)
  }, [handlePartyAction])

  // 动作从别的页面发起时先跳过来、再由本页接着做（队列键必须与 manifest.route 同一前缀）
  useUiPendingAction(ROUTES.clients, (request) => {
    const detail = partyActionFromRequest(request)
    if (detail) handlePartyAction(detail)
  })

  // 让 copilot 读到「这一屏是什么」：只放判断下一步要用的字段，整表不进上下文
  useUiPageState('party-list', {
    page: 'party-list',
    route: location.pathname + location.search,
    filter,
    total,
    totalPages,
    facets,
    selectedCount: selection.count,
    previewId,
    previewOpen,
  })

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
    !filter.onlyDuplicates
  const emptyIsNoData = (facets?.total ?? 0) === 0 || (noFiltersActive && total === 0)

  const gotoPage = (page: number) => {
    setPage(page)
    window.scrollTo({ top: 0 })
  }
  /** 排序与每页条数都走 setFilter：`usePartyList` 会顺手把页码带回第 1 页 */
  const changeSort = (sort: PartyListSort) => setFilter({ ...filter, sort })

  return (
    <>
      <main className="app-page-enter mx-auto max-w-[1460px] px-7 pt-[30px] pb-[110px] max-[680px]:px-3 max-[680px]:pt-4 max-[680px]:pb-16">
        <div className="mb-3.5 flex flex-wrap items-center gap-4 max-[680px]:gap-x-2 max-[680px]:gap-y-1">
          <h1 className="text-display font-[750] tracking-[-0.02em] max-[680px]:text-title">当事人</h1>
          {facets ? (
            <span className="text-small text-muted-foreground tabular-nums max-[680px]:text-meta max-[680px]:whitespace-normal">
              共 <b className="font-semibold text-secondary-foreground">{facets.total}</b> 人 · 我方{' '}
              <b className="font-semibold text-secondary-foreground">{facets.ours}</b> · 对方{' '}
              <b className="font-semibold text-secondary-foreground">{facets.theirs}</b> · 有子项目{' '}
              <b className="font-semibold text-secondary-foreground">{facets.with_cases}</b>
            </span>
          ) : null}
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
            className="mx-auto mt-10 max-w-lg px-5 py-4 text-body"
          />
        ) : items.length === 0 ? (
          emptyIsNoData ? (
            <EmptyBlock icon={<Users className="size-6" aria-hidden />}>
              当事人库里还没有人。用顶部菜单里的「新建当事人」建档即可。
            </EmptyBlock>
          ) : (
            <EmptyBlock
              action={
                <button
                  type="button"
                  className="cursor-pointer text-small underline underline-offset-3 hover:text-foreground"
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
          // sticky 表头：滚动容器必须是页面本身，所以外壳用 overflow-clip 而不是
          // overflow-hidden——后者会让 section 变成 sticky 的包含块，表头一滚就被吃掉。
          // top 让开导航栏高度：贴 top-0 会被 z-50 的导航栏盖住，等于没 sticky。
          //
          // 窄屏（<680px）：8 列固定宽表格（合计 592px）在 320px 手机上会被 overflow-clip
          // 直接裁掉「案件 / 证件 / 更新」三列；改为横向可滚动容器（min-w 保留表格宽度），
          // 外框把圆角裁切与滚动分开：section 不再 overflow-clip，否则滚动条和末列都被裁掉。
          <section className="overflow-hidden rounded-panel border border-border bg-card shadow-sm">
            {/* 手机（<680px）：8 列横滚表格只能看到姓名+阵营，改卡片行（PartyCard）一次给全信息；
                桌面仍是原表格（表头 / 排序 / sticky 不变）。两者共用同一批回调与语义。 */}
            {isNarrow ? (
            <div className="flex flex-col">
              {/* 卡片没有表头可点：排序用下拉表达同一份白名单（?sort= 与桌面同源，
                  链接互开一致）。一行「排序 [最近更新 ▾]」放在卡片上方，不另占卡片行高。 */}
              <div className="flex items-center gap-2 border-b border-border-light px-3 py-2 text-meta text-muted-foreground">
                <label className="flex items-center gap-1.5">
                  排序
                  <select
                    aria-label="排序方式"
                    value={filter.sort}
                    onChange={(e) => changeSort(e.target.value as PartyListSort)}
                    className="h-8 rounded-ctl border border-border-light bg-transparent px-2 text-small text-foreground tabular-nums outline-none hover:border-border focus-visible:border-ring"
                  >
                    {SORT_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="ml-auto tabular-nums">{total} 人</span>
              </div>
              <ul className="flex flex-col" aria-label="当事人列表">
                {items.map((party) => (
                  <PartyCard
                    key={party.id}
                    party={party}
                    selected={selection.isSelected(party.id)}
                    onToggle={selection.toggle}
                    onPreview={openPreview}
                  />
                ))}
              </ul>
            </div>
            ) : (
            <div
              className="overflow-x-auto overscroll-x-contain"
              tabIndex={0}
              role="region"
              aria-label="当事人列表"
            >
            <table className="w-full table-fixed border-collapse">
              <thead className="sticky top-(--app-navbar-h) z-10 bg-card">
                <tr className="border-b border-border bg-secondary/30 text-meta text-muted-foreground">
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
                  <SortableTh column="name" label="姓名" sort={filter.sort} onSort={changeSort} className="py-2 pr-3 text-left font-[550]" />
                  <th className="w-[72px] px-2 py-2 text-left font-[550]">阵营</th>
                  <th className="w-[92px] px-2 py-2 text-left font-[550]">类型</th>
                  <th className="w-[124px] px-2 py-2 text-left font-[550]">电话</th>
                  <SortableTh column="cases" label="案件" sort={filter.sort} onSort={changeSort} className="w-[64px] px-2 py-2 text-left font-[550]" />
                  <th className="w-[76px] px-2 py-2 text-left font-[550]">证件</th>
                  <SortableTh column="updated" label="更新" sort={filter.sort} onSort={changeSort} className="w-[124px] py-2 pr-4 pl-2 text-right font-[550]" />
                </tr>
              </thead>
              <tbody>
                {items.map((party) => (
                  <PartyRow
                    key={party.id}
                    party={party}
                    selected={selection.isSelected(party.id)}
                    onToggle={selection.toggle}
                    onPreview={openPreview}
                  />
                ))}
              </tbody>
            </table>
            </div>
            )}
          </section>
        )}

        {!isLoading && !error && items.length > 0 ? (
          <div className="mt-7 flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-small text-muted-foreground">
            <PartyPagination
              page={filter.page}
              totalPages={totalPages}
              total={total}
              pageSize={filter.pageSize}
              isFetching={isFetching}
              onPage={gotoPage}
              onPageSize={(size) => setFilter({ ...filter, pageSize: size, page: 1 })}
            />
          </div>
        ) : null}
      </main>

      {/* 多选浮条：只在真有勾选时出现，不占常驻纵向空间 */}
      {selection.count > 0 ? (
        <div className="fixed bottom-4 left-1/2 z-[60] flex max-w-[calc(100vw-1rem)] -translate-x-1/2 flex-wrap items-center justify-center gap-2 rounded-panel border border-border bg-card px-3 py-2 shadow-md max-[760px]:gap-x-2 max-[760px]:gap-y-1">
          <span className="text-body font-medium tabular-nums">已选 {selection.count} 人</span>
          {/* 合并要选主档 + 改写全部关联（案件/合同/补充协议/企查/线索），后端交互留到 P2 */}
          <button
            type="button"
            disabled
            title="P2 上线"
            className="cursor-not-allowed rounded-card border border-border px-3 py-1.5 text-small text-muted-foreground opacity-50"
          >
            合并
          </button>
          <button
            type="button"
            onClick={() => {
              toast('导出功能未实现')
            }}
            className="rounded-card border border-border px-3 py-1.5 text-small font-medium text-secondary-foreground transition-colors hover:bg-secondary"
          >
            导出
          </button>
          <button
            type="button"
            onClick={selection.clear}
            className="text-small text-muted-foreground hover:underline"
          >
            取消选择
          </button>
        </div>
      ) : null}

      {/* BOT 动作打开的那张建档弹窗（与顶部「＋ 新建」同一个组件） */}
      <PartyCreateDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreated={(created) => {
          setCreateOpen(false)
          toast.success(`已建档：${created.name}`)
          refetch()
        }}
      />

      {/* 行速览：左键行 / 右键行 / 👁 / Enter 都开这一个抽屉；「打开 360 →」同窗跳转 */}
      <PartyPreviewSheet
        partyId={previewId}
        open={previewOpen}
        onOpenChange={closePreview}
        onOpenDetail={(id) => {
          setPreviewOpen(false)
          void navigate(clientDetail(id))
        }}
      />
    </>
  )
}
