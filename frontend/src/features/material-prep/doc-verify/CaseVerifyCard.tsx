/**
 * 案件详情页里的「回传件核对」历史卡：这案核过几次、每次结论是什么、结论怎么变的。
 *
 * 与材料准备页的 `PendingRuns` 分工：那边答「现在还有几件等着我裁决」，这里答
 * 「过去核过什么」——**必须含已裁决的**，否则律师看不到某件结论是怎么被翻过来的
 * （后端 `/runs` 就是为此把已裁决件一起返回的，见 `services/verify/query.py`）。
 *
 * ## 数据只有一个来源
 *
 * 全卡只读 `listCaseRuns`（`GET /doc-verify/runs`，按案件分页 + 可带 state）。
 * 不为了「这条裁没裁过」去拼 `/unverified` 或 `/runs/{id}`：两个接口各有一种
 * 口径，拼出来的列表在两次请求之间新增一条核对就会自相矛盾。
 *
 * ## 为什么这里不做上传 / 发起核对
 *
 * `runFromMaterial` 要先选收件箱里的某个附件（message_id + part_index），那套选择
 * 界面还没定；在案件详情页里放半套入口，律师点下去只会得到一个「选不了附件」的
 * 空表单。所以卡片底部只写一句指向材料准备页的提示，发起入口仍留在那边。
 */
import { useMemo, useState, type ReactNode } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { Link } from 'react-router'

import { materialPrep } from '@/app/paths'
import { errMessage } from '@/lib/errors'

import { listCaseRuns, type VerifyRunOut } from './api'
import { CaseRunRow } from './CaseRunRow'
import { dedupeRuns, newestFirst } from './run-list'

/** 每页条数：20 条够看清「核过几次」，再多首屏就该滚了。 */
const PAGE_SIZE = 20

/**
 * 需律师裁决的两个状态（与后端 `domain/states.py` 的 `BLOCKING_STATES` 逐字对应）。
 * 只用来数「本页还有几条要处理」，不拿来判某一行**是否已处置**——见下方
 * `pendingShown` 的注释。
 */
const BLOCKING_STATES: readonly string[] = ['changed', 'unverifiable']

/**
 * 状态筛选档。`states` 里放的是后端 `state` 参数的**原值**，空数组 = 不带 state（全部）。
 *
 * ## 为什么「待裁决 / 已通过」各发两条请求，而不是让后端一把筛完
 *
 * 后端 `state` 参数只收**一个**值（`services/verify/query.py::list_case_runs` 按单值
 * filter，非法值直接 422），而这两档各对应两个后端状态（`BLOCKING_STATES` /
 * `PASS_STATES`）。可选的两种做法：
 *
 * - 拉全量再在前端按 state 切片：那样「筛选」是假的——首页只拿到 20 条时切片结果
 *   与真实分布无关，`total` 也变成未过滤的总数；
 * - 每个状态各发一条请求，按后端筛完的结果合并（本实现）。
 *
 * 选后者：筛选与分页都由后端出数，`hasMore` 也按各状态自己的 `total` 判。
 * 代价是这两档每次翻页发两条请求；历史卡的量级（几十条）下，这比前端切片可信。
 */
interface RunFilter {
  key: 'all' | 'pending' | 'passed'
  label: string
  states: readonly string[]
  /** 悬浮说明：口径看不出字面含义的档位要说清楚，否则律师不知道一条记录「去哪了」 */
  hint: string
}

const RUN_FILTERS: Record<RunFilter['key'], RunFilter> = {
  all: { key: 'all', label: '全部', states: [], hint: '本案的全部核对记录（含已裁决的）' },
  pending: {
    key: 'pending',
    label: '待裁决',
    states: BLOCKING_STATES,
    hint: '检出问题（changed）与无法核对（unverifiable）',
  },
  passed: {
    key: 'passed',
    label: '已通过',
    states: ['identical', 'verified_clean'],
    hint: '字节相同，或正文逐页比过且无差异；「未发现差异」是没比正文，不算通过',
  },
}

/** 筛选档的固定顺序（「全部」永远在最左，律师的心智顺序） */
const FILTER_KEYS: readonly RunFilter['key'][] = ['all', 'pending', 'passed']

/** 该案某档记录的 query key：换案件、换档位各自一份缓存，不互相污染。 */
function caseRunsKey(caseId: number, filterKey: RunFilter['key']) {
  return ['doc-verify-case-runs', caseId, filterKey] as const
}

interface RunsPage {
  /** 本页记录（两状态档位时已按时间倒序合并） */
  items: VerifyRunOut[]
  /** 本页之后还有记录：任一状态在 `offset + PAGE_SIZE` 之后仍有行才算「还有」 */
  hasMore: boolean
  /** 当前筛选下的总条数（后端 `total` 是**过滤后**的总数，见 `RunPageOut`） */
  total: number
}

/**
 * 取一页。单状态档位（全部）是一条请求；两状态档位各发一条再合并——
 * 服务端各筛各的，`total` 相加即该档真实总数。
 */
async function fetchRunsPage(
  caseId: number,
  states: readonly string[],
  offset: number,
  signal: AbortSignal,
): Promise<RunsPage> {
  const pages = await Promise.all(
    (states.length > 0 ? states : [undefined]).map((state) =>
      listCaseRuns({ case_id: caseId, ...(state ? { state } : {}), limit: PAGE_SIZE, offset }, signal),
    ),
  )
  return {
    items: pages.flatMap((page) => page.items).sort(newestFirst),
    total: pages.reduce((sum, page) => sum + page.total, 0),
    hasMore: pages.some((page) => offset + page.items.length < page.total),
  }
}

/** 筛选小段按钮：与案件卡里「日志 / 文件夹 / 证据」的 tab 胶囊同一套尺寸与配色。 */
function FilterBtn({
  active,
  hint,
  onClick,
  children,
}: {
  active: boolean
  hint: string
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      title={hint}
      aria-pressed={active}
      onClick={onClick}
      className={
        'cursor-pointer rounded-card px-2.5 py-1 text-small leading-[1.5] whitespace-nowrap transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
        (active
          ? 'bg-secondary font-semibold text-foreground'
          : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground')
      }
    >
      {children}
    </button>
  )
}

/**
 * 某案件的核对历史卡（嵌在案件卡下方，不另起一张大标题卡片）。
 *
 * **一条记录都没有时整块不渲染**（2026-11-29 改）。
 * 原设计是留一张空卡写「本案还没有核对记录」，理由是「没核过也是结论」；实测在
 * 一个多案项目页上，这句话会在每个案件卡下面各画一张带边框的空盒子（5 案 = 5 张），
 * 看起来像占位符。真正需要「有没有核过」的场景是打开某个案件看历史——而那种时候
 * 只要真有记录，卡自然会出来。
 *
 * 筛选器之所以只在**已有记录**时出现：一条都没有时它没有可筛的东西；而一旦切到
 * 某一档（`filterKey !== 'all'`），即使该档为空也保持卡片可见——那时「这一档没有」
 * 才是有意义的答案。
 */
export function CaseVerifyCard({
  caseId,
  standalone = false,
}: {
  caseId: number
  /**
   * 独立页签渲染时传 true：此时本组件不在外层 `Card` 里，自己要有面板壳
   * （`rounded-panel border bg-card shadow-sm` + 四边内边距）。
   * 默认 false = 嵌在项目页案件卡里的**内嵌分区**：无圆角无描边无阴影，
   * 只留一条 `border-t border-border-light` 与上面的案件内容分开（此前与外层
   * Card 完全同壳 + 手工 `mr-5 mb-5` 补边，读起来是卡中卡）。
   */
  standalone?: boolean
}) {
  const [filterKey, setFilterKey] = useState<RunFilter['key']>('all')
  const filter = RUN_FILTERS[filterKey]

  const query = useInfiniteQuery({
    queryKey: caseRunsKey(caseId, filterKey),
    queryFn: ({ pageParam, signal }) => fetchRunsPage(caseId, filter.states, pageParam, signal),
    initialPageParam: 0,
    // 任一状态还有余量就允许再翻一页；两状态档位的 offset 同步后移，合并时再去重
    getNextPageParam: (lastPage, _pages, lastOffset) =>
      lastPage.hasMore ? lastOffset + PAGE_SIZE : undefined,
  })

  const runs = useMemo(
    () => dedupeRuns(query.data?.pages.flatMap((page) => page.items) ?? []).sort(newestFirst),
    [query.data],
  )
  const total = query.data?.pages[0]?.total ?? 0

  /**
   * 首屏还在拉、或「全部」档一条都没有 → 不占位（见文件头）。
   * 「这一档没有」不在此列：那时卡片必须留着，否则筛选一切换自己就消失了。
   */
  if (filterKey === 'all' && (query.isPending || (query.isSuccess && total === 0))) return null

  /**
   * 底部「有 N 条待裁决」只按**已加载的**记录数，且只作提示、不指向具体行。
   *
   * 为什么做不到「每一行判是否已处置」：后端 `VerifyRunOut` 目前没有裁决字段
   * （`services/verify/query.py::run_detail` 只回「这次核出了什么」），前端只靠
   * 逐行挂「去处理」曾会把已经采纳过的行也带上入口，点过去在材料准备页的待裁决清单里
   * 根本找不到它——那比没有入口更糟。现在后端给了 `last_decision_action`，
   * 行内直接标「已采纳 / 已退回」，底部计数只算**还没被 accept/reject** 的那些。
   * 不再需要在「去处理」入口上猜处置状态。
   *
   * `reissue` 不算处置完：它只是「要求重出」，客户会不会回传新版还不知道，这条仍在进行中。
   */
  const pendingShown = runs.filter(
    (run) =>
      BLOCKING_STATES.includes(run.state) &&
      run.last_decision_action !== 'accept' &&
      run.last_decision_action !== 'reject',
  ).length

  return (
    <section
      aria-label="回传件核对"
      /* 嵌在项目页案件卡里时是**内嵌分区**（不是第二张卡）：无圆角/描边/阴影，只用一条
         上发丝线与上面的案件内容分层。水平内边距与外层 `CaseSection` 的 `CASE_BODY_PAD`
         同口径（右 16、窄屏 12；左 0 齐内容列起点），不再用 `mr-5 mb-5` 手工补边。
         独立页签（`standalone`）才自带面板壳，因为那里没有外层 Card。 */
      className={
        standalone
          ? 'rounded-panel border border-border bg-card px-5 py-3 shadow-sm max-[680px]:px-3.5'
          : 'border-t border-border-light pt-3 pb-4 pr-4 max-[680px]:pr-3'
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        <b className="text-body font-[680]">回传件核对</b>
        {query.data && <span className="text-meta text-muted-foreground tabular-nums">共 {total} 条</span>}
        <span className="ml-auto flex rounded-ctl border border-border-light p-[2px]">
          {FILTER_KEYS.map((key) => (
            <FilterBtn
              key={key}
              active={key === filterKey}
              hint={RUN_FILTERS[key].hint}
              onClick={() => setFilterKey(key)}
            >
              {RUN_FILTERS[key].label}
            </FilterBtn>
          ))}
        </span>
      </div>

      {query.isPending && (
        <div className="mt-1.5 flex items-center gap-2 text-small text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none" aria-hidden /> 加载中…
        </div>
      )}
      {query.isError && (
        <div className="mt-1.5 text-small text-muted-foreground">
          核对记录加载失败：{errMessage(query.error, '未知错误')}
        </div>
      )}
      {query.data && runs.length === 0 && (
        <div className="mt-1.5 text-small text-muted-foreground">
          {/* 「这一档没有」不能说成「本案没有」：筛到待裁决时为空，不等于一次都没核过 */}
          {filterKey === 'all' ? '本案还没有核对记录' : '这一档没有核对记录'}
        </div>
      )}

      {runs.map((run) => (
        <CaseRunRow key={run.id} run={run} />
      ))}

      {query.data && (
        <div className="mt-2 flex items-center gap-2">
          {query.hasNextPage ? (
            <button
              type="button"
              disabled={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
              className="w-full rounded-card border border-border px-2.5 py-1.5 text-meta text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-60 pointer-coarse:min-h-11"
            >
              {query.isFetchingNextPage ? '加载中…' : '加载更多'}
            </button>
          ) : (
            total > 0 && <span className="text-meta text-muted-foreground">已全部加载</span>
          )}
        </div>
      )}

      <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border-light pt-2 text-meta text-muted-foreground">
        {pendingShown > 0 && (
          <Link
            to={materialPrep()}
            title="按已加载的记录统计；完整清单在材料准备页"
            className="cursor-pointer font-medium text-secondary-foreground underline decoration-border underline-offset-3 hover:decoration-foreground"
          >
            有 {pendingShown} 条待裁决 → 去材料准备页处理
          </Link>
        )}
        <span className="ml-auto">上传回传件、发起核对在材料准备页</span>
      </div>
    </section>
  )
}
