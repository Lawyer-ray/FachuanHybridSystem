import { ChevronRight, Users } from 'lucide-react'

import { clientList, projectDetail, ROUTES } from '@/app/paths'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'

import { Button } from '@/components/ui/button'
import { ErrorBlock } from '@/components/shared/AsyncState'
import { SkeletonStatus } from '@/components/shared/Skeleton'
import { isLitigationType } from '@/lib/case-type'
import { DEFAULT_FILTER, type ProjectGroup } from '../constants'
import { useWorkbenchData } from '../hooks/use-workbench-data'
import type { ContractFacetItem, WorkbenchDeal, WorkbenchFilter } from '../types'
import { DealRow } from './DealRow'
import { DealRowSkeleton } from './DealRowSkeleton'
import { DealSheet } from './DealSheet'
import { FilterBar } from './FilterBar'
import { OaBackfillBotPanel } from './OaBackfillBotPanel'

/**
 * 项目主页（路由 /projects，合同+案件融合）：合同全宽大行流 + 右侧详情抽屉。
 * 列表按后端合同接口的单一顺序（id 倒序、最新建的在前）平铺，不再按争议解决/非诉分区。
 * 交互语义（38 号原型终态 + 详情页落地）：左键行 / → = 详情页（统一 /projects/:id，
 * 诉讼/非诉由详情页按 lit 选左栏）；右键行 / 👁 = 抽屉预览。
 */

/** 非诉组固定类目：顺序与非诉项目页筛选面板展示一致 */
const NON_LIT_CATEGORIES: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'advisor', label: '常法顾问' },
  { value: 'special', label: '专项服务' },
]

/** 当前路径属于哪个一级入口；/projects 兼容页返回 null（全部项目） */
function groupOfPath(pathname: string): ProjectGroup | null {
  if (pathname === ROUTES.litigationProjects || pathname.startsWith(`${ROUTES.litigationProjects}/`)) {
    return 'litigation'
  }
  if (
    pathname === ROUTES.nonLitigationProjects ||
    pathname.startsWith(`${ROUTES.nonLitigationProjects}/`)
  ) {
    return 'nonlitigation'
  }
  return null
}

const PAGE_COPY: Record<ProjectGroup | 'all', { title: string; unit: string; emptyData: string; emptyFiltered: string }> = {
  all: { title: '项目', unit: '个项目', emptyData: '还没有项目数据', emptyFiltered: '没有匹配的项目' },
  litigation: {
    title: '诉讼案件',
    unit: '个诉讼案件',
    emptyData: '还没有诉讼案件',
    emptyFiltered: '没有匹配的诉讼案件',
  },
  nonlitigation: {
    title: '非诉项目',
    unit: '个非诉项目',
    emptyData: '还没有非诉项目',
    emptyFiltered: '没有匹配的非诉项目',
  },
}

export function WorkbenchPage() {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const group = groupOfPath(pathname)
  const copy = PAGE_COPY[group ?? 'all']
  // 首页「机器人汇报」→「处理」会带 `?oaBot=1` 过来，direct 打开机器人面板
  const [searchParams] = useSearchParams()
  const [filter, setFilter] = useState<WorkbenchFilter>(DEFAULT_FILTER)
  const [page, setPage] = useState(1)
  // 切换一级入口（诉讼/非诉/兼容页共用同一页面组件）时清掉上一组的筛选与页码，
  // 否则诉讼页选的 cat=civil 会被带到非诉页去交集出空列表。
  useEffect(() => {
    setFilter(DEFAULT_FILTER)
    setPage(1)
  }, [group])
  const { deals, total, totalPages, fetching, facets, totalContracts, activeCount, isLoading, error, refetch } =
    useWorkbenchData(filter, page, group)
  // 类目 chips 按组过滤：诉讼只留诉讼类（后端 cat_counts 已是本组口径）；
  // 非诉固定只展示 常法顾问 / 专项服务 并带各自计数。兼容页不传（显示全部）。
  const catOptions = useMemo<ContractFacetItem[] | undefined>(() => {
    if (!group) return undefined
    const counts = facets?.cat_counts ?? []
    if (group === 'litigation') return counts.filter((f) => isLitigationType(f.value))
    const byValue = new Map(counts.map((f) => [f.value, f]))
    return NON_LIT_CATEGORIES.map(({ value, label }) => byValue.get(value) ?? { value, label, n: 0 })
  }, [facets, group])
  // open 与 deal 分离：关闭时保留 deal 引用，抽屉才能播完滑出动画（DealSheet 由 Radix 卸载）
  const [sheet, setSheet] = useState<{ open: boolean; deal: WorkbenchDeal | null }>({ open: false, deal: null })

  // 空闲预载详情页 chunk：列表行左键是最常见的下一步，点过去不等待下载。
  // 但必须等本页数据先渲染完——固定 1.5s 定时器会在首屏还在等接口时就抢带宽，
  // 800KB 级的详情 chunk 与列表请求争同一条连接。改为「数据到位后再排期」。
  const dataReady = !isLoading && !error
  useEffect(() => {
    if (!dataReady) return
    const t = window.setTimeout(() => {
      void import('./deal-detail/DealDetailPage').catch(() => {})
    }, 800)
    return () => window.clearTimeout(t)
  }, [dataReady])

  /** 左键行 / → / 抽屉「详情 →」：统一进 `/projects/:id`，页内按 lit 分流左栏 */
  const openDetail = useCallback(
    (deal: WorkbenchDeal) => {
      void navigate(projectDetail(deal.id))
    },
    [navigate],
  )
  const openSheet = useCallback((deal: WorkbenchDeal) => setSheet({ open: true, deal }), [])
  /** 筛选变化回第一页 */
  const onFilterChange = useCallback((f: WorkbenchFilter) => {
    setFilter(f)
    setPage(1)
  }, [])

  const gotoPage = useCallback((p: number) => {
    setPage(p)
    window.scrollTo({ top: 0 })
  }, [])
  // 空态判定：total 是「当前筛选命中数」、totalContracts 是全库总数（facets）。
  // 全库一条都没有（含默认视图零命中）才是真·没有项目数据；其余空列表都是筛选导致，
  // 给「清除筛选」出口。此前内外两个条件同写 deals.length === 0，「清除筛选」永不可达。
  const noFiltersActive =
    !filter.q.trim() && !filter.cat && !filter.fee && filter.status === DEFAULT_FILTER.status
  const emptyIsNoData = totalContracts === 0 || (noFiltersActive && total === 0)

  return (
    <>
      {/* 导航栏由 AppShell 常驻；入场过渡挂在 main 上，换页重挂才播一次 */}
      <main className="app-page-enter mx-auto max-w-[1460px] px-7 pt-[30px] pb-[110px] max-[680px]:px-3 max-[680px]:pt-4 max-[680px]:pb-12">
        {/* 页头单行：标题 + 摘要 + 搜索/筛选/chips。
            窄屏（≤760px）分两行：首行「标题 + 摘要 + 右侧工具按钮」，次行 FilterBar 占满整行，
            避免固定 300px 搜索框把页头挤成错位的三行或撑出横向溢出。 */}
        <div className="mb-3.5 flex flex-wrap items-center gap-x-4 gap-y-2.5 max-[680px]:gap-x-2.5">
          <h1 className="text-display font-[750] tracking-[-0.02em] max-[680px]:text-title">{copy.title}</h1>
          {!isLoading && !error && facets && (
            <span className="text-small whitespace-nowrap text-muted-foreground tabular-nums">
              <b className="font-semibold text-secondary-foreground">{totalContracts}</b> {copy.unit} ·{' '}
              <b className="font-semibold text-secondary-foreground">{activeCount}</b> 在办
            </span>
          )}
          <FilterBar facets={facets} filter={filter} onChange={onFilterChange} catOptions={catOptions} />
          {/* OA 案号回填机器人 + 当事人库：页头工具入口组。
              手机窄屏通过 ml-auto 贴到标题首行右侧，FilterBar 用 order-last 落到次行整宽。 */}
          <div className="flex flex-none items-center gap-1 max-[760px]:ml-auto">
            <OaBackfillBotPanel defaultOpen={searchParams.get('oaBot') === '1'} />
            <Button asChild variant="ghost" size="sm" className="text-muted-foreground pointer-coarse:min-w-11">
              <Link to={clientList()}>
                <Users aria-hidden />
                <span className="hidden sm:inline">当事人库</span>
              </Link>
            </Button>
          </div>
        </div>

        {isLoading ? (
          /* 首屏用与真行同源的骨架（DealRowSkeleton）：接口 p50 410ms，转圈只占
             ~150px 而真列表 50 行 ~3300px，切成真列表那一下视口会猛跳。
             SkeletonStatus 默认延迟 300ms——更快的请求根本不该看见骨架。 */
          <SkeletonStatus text="正在加载项目数据…">
            <DealRowSkeleton count={8} />
          </SkeletonStatus>
        ) : error ? (
          /* hook 已把错误收成一句中文（errMessage），交给 ErrorBlock 时
             fallback 也传同一句：ErrorBlock 只对「有 message 的 Error」透出
             message，其他一律回 fallback。只换实现来源，文案必须原样 */
          <ErrorBlock
            error={error}
            fallback={error}
            onRetry={() => refetch()}
            retryText="重试"
            className="mx-auto mt-10 max-w-lg px-5 py-4 text-body"
          />
        ) : deals.length === 0 ? (
          emptyIsNoData ? (
            <div className="py-[90px] text-center text-body text-muted-foreground">{copy.emptyData}</div>
          ) : (
            <div className="py-[90px] text-center text-body text-muted-foreground">
              {copy.emptyFiltered}
              <button
                type="button"
                className="ml-1.5 cursor-pointer underline underline-offset-3"
                onClick={() => onFilterChange(DEFAULT_FILTER)}
              >
                清除筛选
              </button>
            </div>
          )
        ) : (
          <section className="mt-2.5">
            <div className="overflow-hidden rounded-panel border border-border bg-card shadow-sm">
              {deals.map((d) => (
                <DealRow key={d.id} deal={d} onOpenSheet={openSheet} onOpenDetail={openDetail} />
              ))}
            </div>
          </section>
        )}
        {!isLoading && !error && total > 0 && totalPages > 1 && (
          <div className="mt-7 flex flex-wrap items-center justify-center gap-5 text-small text-muted-foreground max-[680px]:mt-5 max-[680px]:gap-2 max-[680px]:text-meta">
            <button
              type="button"
              disabled={page <= 1 || fetching}
              className="whitespace-nowrap rounded-card px-2.5 py-1 transition-colors hover:text-foreground disabled:pointer-events-none disabled:opacity-35"
              onClick={() => gotoPage(page - 1)}
            >
              ‹ 上一页
            </button>
            <span className="whitespace-nowrap tabular-nums">
              第 {page} / {totalPages} 页 · 共 {total} 个
            </span>
            <button
              type="button"
              disabled={page >= totalPages || fetching}
              className="whitespace-nowrap rounded-card px-2.5 py-1 transition-colors hover:text-foreground disabled:pointer-events-none disabled:opacity-35"
              onClick={() => gotoPage(page + 1)}
            >
              下一页
              <ChevronRight className="ml-0.5 inline size-3" aria-hidden />
            </button>
          </div>
        )}
      </main>

      <DealSheet
        deal={sheet.deal}
        open={sheet.open}
        onOpenChange={(open) => !open && setSheet((s) => ({ ...s, open: false }))}
        onOpenDetail={openDetail}
      />
    </>
  )
}
