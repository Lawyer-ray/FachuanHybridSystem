import { useCallback, useMemo } from 'react'

import { ErrorBlock } from '@/components/shared/AsyncState'
import { SkeletonStatus } from '@/components/shared/Skeleton'
import { errMessage } from '@/lib/errors'
import { INBOX_EMPTY_GUIDE, TIME_GROUP_LABEL, emptyHint } from '../constants'
import { groupByTime } from '../domain'
import type { DeskViewMode } from '../../components/desk-toolbar-types'
import { useAttachmentPreview } from '../hooks/use-attachment-preview'
import { useReturnedFilings } from '../hooks/use-inbox'
import { useInboxViewport } from '../hooks/use-inbox-viewport'
import { INBOX_CARD_GRID_CLASS } from '../view-fit'
import { AttachmentPreview } from './AttachmentPreview'
import { InboxCardItem } from './InboxCardItem'
import { InboxCardSkeleton } from './InboxCardSkeleton'
import { InboxRowItem } from './InboxRowItem'
import { InboxRowSkeleton } from './InboxRowSkeleton'
import type { InboxRow, InboxSourceFilter, ReturnedFiling } from '../types'

/**
 * 收件箱列表主体：按时间分组的行。
 *
 * 筛选控件（来源档位 / 未读 / 搜索 / 同步）**不在这里**：它们已上提到
 * DeskPage 的统一工具栏（见 material-prep/components/desk-toolbar-types.ts），
 * 四个阶段共用同一条工具栏，收件箱不再自造一条二级筛选条。
 * 本组件只接收受控的筛选值（用于分组、空态判定与重试展示），不持有状态。
 *
 * 分组用「今天/昨天/本周/更早」而非直接平铺：法院送达的紧迫性是按天衰减的，
 * 律师打开收件箱第一眼要确认的是「今天有没有新的」，分组把这个判断
 * 变成零成本（不用逐行读时间戳）。
 *
 * ## 两种形态（`viewMode`）
 *
 * · **列表**：一行一条，横向三栏（`InboxRowItem`）。
 * · **卡片**：一条一张卡，宽屏按容器净宽自动分 2–5 列（`InboxCardItem` +
 *   `view-fit.ts` 的断点表）。窄容器会退化成单列，不会横向溢出。
 *
 * 两种形态**共用同一批数据与同一个时间分组**（卡片墙也能看「今天/昨天」），
 * 也共用同一个空态与错误态；形态只决定中段怎么排。因此滚动容器、错误重试、
 * 加载骨架、空态判定都留在本层，只有「分组里的东西」按形态分流。
 *
 * ## 为什么滚动容器加 `@container`
 *
 * 列数必须按**内容区自己的净宽**算，不能按视口：Bot 并排面板与分屏窗口会把
 * 这里压窄而视口依旧很宽（`features/home/calendar-density.ts` 与
 * `reader/use-reader-screen.ts` 都记过同一个坑）。`@container` 隐含
 * `contain: layout style inline-size`，会让本元素成为 `position: fixed` 后代的
 * 包含块——本层内没有 fixed 后代（附件预览走 Radix portal 到 body，消息抽屉是
 * 本层的**兄弟**节点），所以安全。
 */
export function InboxList({
  rows,
  isLoading,
  error,
  onRetry,
  source,
  search,
  unreadOnly,
  activeId,
  onSelect,
  viewMode,
  hasMore = false,
  isLoadingMore = false,
  loadMoreError = null,
  onLoadMore,
}: {
  rows: InboxRow[]
  isLoading: boolean
  error: unknown
  onRetry: () => void
  /** 当前档位：只用于空态选哪条通路说明，筛选动作由工具栏承担 */
  source: InboxSourceFilter
  search: string
  unreadOnly: boolean
  activeId: number | null
  onSelect: (row: InboxRow) => void
  /** 列表形态 / 卡片形态（由工具栏的切换器控制，DeskPage 透传） */
  viewMode: DeskViewMode
  /** 还有下一页（游标分页）——未传或 false 时不给「加载更多」 */
  hasMore?: boolean
  /** 下一页请求在途 */
  isLoadingMore?: boolean
  /** 非空 = 上一次「加载更多」失败（首屏失败仍走整块 error） */
  loadMoreError?: unknown
  /** 触发下一页；不传则整块分页脚不渲染（列表单测直接渲列表时不用提供） */
  onLoadMore?: () => void
}) {
  const groups = groupByTime(rows)
  const isCardWall = viewMode === 'grid'
  const { rootRef, forRow } = useInboxViewport(rows, isCardWall)

  // 归位台账**一次按当前页取全**，不在行/卡里各自请求：一屏几十条就会是几十条并发。
  // ids 用 rows 记忆化：rows 本身已由 InboxView 的 useMemo 稳定，换页/换搜索才变 key。
  const messageIds = useMemo(() => rows.map((row) => row.id), [rows])
  const filings = useReturnedFilings(messageIds)
  // 消息 id → 台账。同一条消息可能有多条台账（失败重试 / 待归位后再归位），
  // 已归位优先于其余状态；接口按 created_at 倒序，同状态取先到的那条（最新的）。
  const filingByMessageId = useMemo(() => {
    const byMessage: Record<number, ReturnedFiling | undefined> = {}
    for (const filing of filings.data ?? []) {
      const kept = byMessage[filing.inbox_message_id]
      if (kept == null || (kept.status !== 'filed' && filing.status === 'filed')) {
        byMessage[filing.inbox_message_id] = filing
      }
    }
    return byMessage
  }, [filings.data])

  // 附件预览弹窗由**列表层**持有一份，而不是每张卡各持一份。
  //
  // 行版（InboxRowItem）历史上是每行一个 hook + 一个 Dialog；卡片墙一屏几十张，
  // 那样就是几十份 state、几十个 portal 挂点，而且卡片因分组重排被卸载时
  // 预览会突然消失。这里集中一份，卡只负责报「哪条的第几份」。
  // （行版暂不动：它自带的那份行为已被 4 条 dom 用例锁住，改它属于另一个改动。）
  const preview = useAttachmentPreview()
  const openAttachmentPreview = preview.open
  // 必须记忆化：`InboxCardItem` 是 memo 组件，回调每次新建会让整墙卡片
  // （一屏 20 张）在搜索每敲一个字符时全部重渲。`preview.open` 自己已经是
  // `useCallback([])`（见 use-attachment-preview.ts），所以这条 cb 也稳定。
  const openPreview = useCallback(
    (row: InboxRow, index: number) => {
      openAttachmentPreview({
        messageId: row.id,
        subject: row.subject || '(无主题)',
        attachments: row.attachments ?? [],
        index,
      })
    },
    [openAttachmentPreview],
  )
  // 空态指引关心的是「用户是否在主动缩小结果」（搜索 / 只看未读），
  // 而不是「选了某个档位」——档位就是用户在选通路本身。
  // 用「档位也算筛选」会把「刚切到法院短信档」误判成「筛选后为空」，
  // 从而把通路说明降级成通用的「暂无消息」。
  const narrowed = Boolean(search.trim()) || unreadOnly

  return (
    <div ref={rootRef} className="@container min-h-0 flex-1 overflow-y-auto">
      {error != null && (
        <div className="p-4">
          <ErrorBlock error={error} fallback={errMessage(error, '收件箱加载失败')} />
          <button
            type="button"
            onClick={onRetry}
            className="mx-auto mt-2 block text-small underline underline-offset-3"
          >
            重试
          </button>
        </div>
      )}
      {/* 骨架与真行同源（InboxRowSkeleton 照 InboxRowItem 的盒子画）：
          转圈只占一块、真列表是几十行，切换那一下列表高度会猛跳 */}
      {error == null && isLoading && (
        <SkeletonStatus text="加载收件箱…">
          {/* 骨架必须与终态同形：卡片墙加载完若是另一种盒子，数据到位那一下整墙会跳 */}
          {isCardWall ? (
            <div className={`${INBOX_CARD_GRID_CLASS} p-4`}>
              <InboxCardSkeleton count={10} />
            </div>
          ) : (
            <InboxRowSkeleton count={8} />
          )}
        </SkeletonStatus>
      )}
      {error == null && !isLoading && rows.length === 0 && (
        <InboxEmpty source={source} narrowed={narrowed} unreadOnly={unreadOnly} search={search} />
      )}
      {error == null &&
        groups.map((group) => (
          <section key={group.key}>
            {/* 分组头两种形态共用：卡片墙同样要能一眼看出「今天有没有新的」。
                sticky 在网格里也成立（它是 section 的直接子节点，横向占满）。 */}
            <h3 className="sticky top-0 z-[3] bg-card/95 px-4 py-1.5 text-meta font-semibold text-muted-foreground backdrop-blur-[2px]">
              {TIME_GROUP_LABEL[group.key]}
              <span className="ml-1.5 font-normal">({group.rows.length})</span>
            </h3>
            {isCardWall ? (
              <div className={`${INBOX_CARD_GRID_CLASS} px-4 pb-4`}>
                {group.rows.map((row) => (
                  <InboxCardItem
                    key={row.id}
                    viewport={preview.target?.messageId === row.id ? undefined : forRow(row.id)}
                    row={row}
                    active={activeId === row.id}
                    onSelect={onSelect}
                    onPreview={openPreview}
                    returnedFiling={filingByMessageId[row.id]}
                  />
                ))}
              </div>
            ) : (
              /* 行本体是 <li>（行内有真按钮，不能再包一层 <button>，见 InboxRowItem 的说明） */
              <ul className="divide-y divide-border/70">
                {group.rows.map((row) => (
                  <InboxRowItem
                    key={row.id}
                    viewport={forRow(row.id)}
                    row={row}
                    active={activeId === row.id}
                    onSelect={onSelect}
                    returnedFiling={filingByMessageId[row.id]}
                  />
                ))}
              </ul>
            )}
          </section>
        ))}

      {onLoadMore && error == null && rows.length > 0 && (
        <InboxPager
          loaded={rows.length}
          hasMore={hasMore}
          fetching={isLoadingMore}
          error={loadMoreError}
          onLoadMore={onLoadMore}
        />
      )}

      {/* 卡片墙的附件预览：全层只挂这一个（理由见上面 preview 的注释） */}
      {preview.target && (
        <AttachmentPreview target={preview.target} onClose={preview.close} onSwitch={preview.select} />
      )}
    </div>
  )
}

/**
 * 列表底部的分页脚：加载更多 / 加载更多失败可重试 / 末页计数。
 *
 * 加载更多失败**不清空已加载内容**——重试入口原地替换按钮，律师不会因为最后一页
 * 超时就连带丢掉前面看过的几百条。与 `ProjectMemoryDrawer` 的 `ProjectNotesPager` 同构。
 */
function InboxPager({
  loaded,
  hasMore,
  fetching,
  error,
  onLoadMore,
}: {
  loaded: number
  hasMore: boolean
  fetching: boolean
  error: unknown
  onLoadMore: () => void
}) {
  if (error != null) {
    return (
      <div
        role="alert"
        className="mx-4 my-3 flex items-center justify-between gap-3 rounded-card bg-secondary px-2.5 py-2 text-small text-destructive"
      >
        <span>加载更多失败：{errMessage(error, '请稍后重试')}</span>
        <button type="button" className="flex-none underline underline-offset-2" onClick={onLoadMore}>
          重试
        </button>
      </div>
    )
  }
  if (hasMore) {
    return (
      <div className="px-4 py-3">
        <button
          type="button"
          disabled={fetching}
          onClick={onLoadMore}
          className="w-full rounded-card border border-border px-2.5 py-2 text-small text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-60"
        >
          {fetching ? '加载中…' : '加载更多'}
        </button>
      </div>
    )
  }
  return <p className="py-3 text-center text-meta text-muted-foreground">已全部加载 {loaded} 条</p>
}

/**
 * 空态。
 *
 * 两种情况必须分开表达：
 * - **通路未接入**（INBOX_EMPTY_GUIDE 有该档位的说明）：等多久都不会有数据，
 *   直接告诉用户去哪看，并给可点的入口。不写「暂无消息」——那会让人反复刷新。
 * - **筛选后为空**：搜索/未读把结果筛没了，只提示「换个条件」。
 *
 * 只在**未筛选**时才展示通路说明：用户正在搜索时给一大块说明会打断他。
 */
function InboxEmpty({
  source,
  narrowed,
  unreadOnly,
  search,
}: {
  source: InboxSourceFilter
  /** 搜索/未读把结果筛没了（不含「选了哪个档位」） */
  narrowed: boolean
  unreadOnly: boolean
  search: string
}) {
  const guide = narrowed ? undefined : INBOX_EMPTY_GUIDE[source]

  if (guide) {
    return (
      <div className="px-4 py-16 text-center">
        <p className="text-body font-medium text-foreground">{guide.title}</p>
        <p className="mx-auto mt-1.5 max-w-[320px] text-small leading-relaxed text-muted-foreground">
          {guide.description}
        </p>
        {guide.href && (
          <a
            href={guide.href}
            target="_blank"
            rel="noreferrer"
            className="mt-4 inline-block rounded-ctl border border-input bg-background px-3 py-1.5 text-small font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            {guide.linkText ?? '前往查看'} →
          </a>
        )}
      </div>
    )
  }

  return (
    <div className="px-4 py-16 text-center text-small text-muted-foreground">
      {/* allEmpty：只有「全部档位 + 没有任何筛选」才是真的收件箱全空；
          其余情况都只是「这一分类下」为空，文案要区分开 */}
      {emptyHint({ unreadOnly, search, allEmpty: !narrowed && source === 'all' })}
    </div>
  )
}
