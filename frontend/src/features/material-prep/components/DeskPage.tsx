import { useCallback, useMemo, useRef } from 'react'
import { materialPrepDetail } from '@/app/paths'
import { useNavigate, useParams } from 'react-router'
import { useMaterialPacks, usePackCounts } from '../hooks/use-material-packs'
import { useMaterialPrepUiActions } from '../hooks/use-material-prep-ui-actions'
import { useReader } from '../store'
import { isPackStage, stageToQuery } from '../stages'
import { useDeskKeyboard } from '../hooks/use-desk-keyboard'
import { useDeskRing } from '../hooks/use-desk-ring'
import { useDeskRouteSync } from '../hooks/use-desk-route-sync'
import { DeskTabs } from './DeskTabs'
import { DeskToolbar } from './DeskToolbar'
import { PendingEntry } from '../doc-verify/PendingEntry'
import { DESK_SURFACE_CLASS, toolbarSlotsFor } from './desk-toolbar-types'
import { DeskDropLayer } from './DeskDropLayer'
import { Reader } from './reader/Reader'
import { ReaderLoading } from './reader/ReaderLoading'
import { useInboxCounts } from '../inbox/hooks/use-inbox'
import type { InboxMessage } from '../types'
import { useDeskFilters } from './use-desk-filters'
import { useDeskDialogs } from './use-desk-dialogs'
import { useDeskUpload } from './use-desk-upload'
import { useDeskJudge } from './use-desk-judge'
import { DeskMainArea } from './DeskMainArea'
import { DeskDialogHost } from './DeskDialogHost'
import "../material-prep.css"

/**
 * 预处理工作台（DeskPage）：整条漏斗的**唯一页面**。
 *
 * 一级阶段页签 `收件箱 → 待处理 → 已归案 → 不接归档` 就是流水线顺序，
 * 收件箱与材料包同页——它们是前后两段而非平级入口（见 stages.ts 的说明）。
 *
 * 本组件只做顶层编排：把四处状态簇的 hook 接到一起，决定工具栏槽位与主区域
 * 展示哪一块。状态簇各自归口——
 *   · `useDeskFilters`  阶段 / 页签 / 选中项 / 工具栏筛选 / 列表-卡片形态
 *   · `useDeskDialogs`  四个浮层的开关与目标对象
 *   · `useDeskUpload`   建包动作与拖放/上传中的 UI 态
 *   · `useDeskJudge`    归案 / 归档 / 删除动作与卡片离场标记
 * 具体的网格 / 页签 / 弹窗 / 拖放层各自下沉到子组件，副作用收敛到 hooks。
 */
export function DeskPage() {
  const navigate = useNavigate()
  // 路由里的 :id。刷新 / 直达 / 前进后退时它比 store 里的 openId **先就位**：
  // openId 要等 useDeskRouteSync 的 effect 异步打开才变。
  const { id: routeId } = useParams()
  const openPack = useReader((s) => s.open)
  const openId = useReader((s) => s.openId)

  const {
    stage,
    tab,
    setStage,
    sel,
    setSel,
    source,
    setSource,
    overrideSource,
    search,
    setSearch,
    unreadOnly,
    setUnreadOnly,
    unreadCount,
    viewMode,
    setViewMode,
  } = useDeskFilters()

  // 列表按当前页签独立取数（每页 50 条、游标续取），切页签是不同缓存槽，
  // 不再拉全量后在前端按 status 过滤
  const packList = useMaterialPacks(tab)
  const packs = useMemo(() => packList.data?.pages.flat() ?? [], [packList.data])

  const {
    assigning,
    setAssigning,
    closeAssign,
    deleteTarget,
    setDeleteTarget,
    closeDelete,
    renameTarget,
    setRenameTarget,
    closeRename,
    shareLinksOpen,
    setShareLinksOpen,
    archiveSettingsOpen,
    setArchiveSettingsOpen,
  } = useDeskDialogs()

  // 上传成功后落到「待处理」并清空选中项（新包落在那里）
  const onPackCreated = useCallback(() => {
    setStage('todo')
    setSel(0)
  }, [setStage, setSel])

  const {
    fileInputRef,
    dragging,
    uploading,
    handleFiles,
    onPickFiles,
    onDragEnter,
    onDragLeave,
    onDrop,
  } = useDeskUpload({ onCreated: onPackCreated })

  const { leaving, judge, judgeVoid, rejectPack, confirmDelete, deleting } =
    useDeskJudge({ deleteTarget, onDeleted: closeDelete })

  const gridRef = useRef<HTMLDivElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const ringRef = useRef<HTMLDivElement>(null)

  useDeskRouteSync()

  // 按页签过滤，正在离场的卡片留在本轮内做动画（但仍按原状态归属其所在分页列表）
  const visible = useMemo(() => {
    const byTab = packs.filter((p) => p.status === tab)
    return byTab.filter((p) => !leaving[p.id])
  }, [packs, tab, leaving])

  // 收件箱角标：一级页签上要能和眼前这批消息对上，故走收件箱计数接口（全来源、不随档位/搜索收窄）
  const inboxCount = useInboxCounts().total
  // 材料包三态角标走独立计数接口：分页后列表只有已加载的几页，不能从 pages 推导
  const packCounts = usePackCounts()
  const stageCounts = useMemo(
    () => ({
      inbox: inboxCount,
      todo: packCounts.todo,
      done: packCounts.done,
      filed: packCounts.filed,
    }),
    [inboxCount, packCounts.todo, packCounts.done, packCounts.filed],
  )

  // AI 动作接线：页面状态快照 / 判决广播后重拉 / 挂起队列消费。三件事都在 hook 里，
  // 这里只给「当前是哪一阶段、选中的是哪个包、各阶段几条」——全是本页已有的派生值。
  useMaterialPrepUiActions({
    stage,
    // 传 id 不传下标：模型拿到的快照要能直接拼成 ui_material_prep_judge 的 packId。
    // 收件箱阶段可见的是消息列表，visible 仍是按 packTab 过滤的材料包列表且 sel
    // 被 setStage 重置为 0：不按阶段闸门会把首个待处理包报成「已选中」，模型就能
    // 对用户看不见的包调 ui_material_prep_judge 写库
    selected: isPackStage(stage) ? (visible[sel]?.id ?? null) : null,
    counts: stageCounts,
  })

  const openAt = useCallback(
    (index: number) => {
      const p = visible[index]
      if (!p) return
      void openPack(p.id)
      // 跳详情时必须带上当前 stage。
      //
      // 不带会怎样：详情路由（/material-prep/571）没有 ?stage=，DeskPage 里
      // parseStage(null) 回落成「收件箱」——于是这一帧主区域渲染的是收件箱列表、
      // 页签也跳到收件箱，紧接着阅读器才盖上来。用户看到的就是
      // 「闪一下列表再进详情」。
      //
      // 用当前 location 的 stage 而不是写死 tab：从「已归案」点开的包，退出时
      // 也该回「已归案」。
      const q = stageToQuery(isPackStage(stage) ? stage : tab)
      void navigate(`${materialPrepDetail(p.id)}${q ? `?stage=${q}` : ''}`)
    },
    [visible, openPack, navigate, stage, tab],
  )

  // 键盘选中 / 焦点环只属于**材料包网格**：它的 `visible` 是 packs（按 tab 过滤），
  // `openAt` 打开的是包的阅读器，高亮框靠 `[data-pack-idx]` 定位。
  //
  // 收件箱阶段曾经也挂着这两个 hook（当时没加阶段闸）——后果是按 ↑↓ 会静默移动
  // 一个看不见的材料包选中项，按 Enter 直接跳到某个包的详情页，按 Space 被
  // `preventDefault` 连页面滚动都吃掉。这里补上闸门；收件箱要键盘导航的话是
  // 另建一条消息侧管线（它需要自己的 sel / 列数 / 抽屉态），不在本次范围。
  const packKeyboard = isPackStage(stage)
  useDeskKeyboard({
    visible,
    openId,
    sel,
    setSel,
    openAt,
    judge: judgeVoid,
    gridRef,
    enabled: packKeyboard,
  })
  useDeskRing({ sel, visible, tab, gridRef, wrapRef, ringRef, enabled: packKeyboard })

  /**
   * 是否处于「详情意图」：URL 带 :id，或 store 已打开。
   *
   * 为什么不能只看 openId：刷新 / 直达 / 前进后退时，URL 里的 :id 是**首帧就有**的，
   * 而 openId 要等 useDeskRouteSync 的 effect 异步打开才变。只判 openId 的话，
   * 首帧会把列表完整渲染一遍，紧接着阅读器盖上来——用户看到的就是
   * 「先闪一下列表页再进详情」。
   *
   * 同理不能只看 routeId：关闭阅读器时 navigate 是异步的，那一瞬 routeId 仍在，
   * 得靠 openId 的清除来立即反馈。两者取或，两头都不闪。
   */
  const detailIntent = routeId != null || openId != null

  return (
    // 最小高度撑满导航栏以下的整个视口（--app-navbar-h 与 AppNavbar 同源）：
    // 列表再短，把文件拖到下方空白处也能命中拖放层
    <div
      className="relative min-h-[calc(var(--app-vh)*100-var(--app-navbar-h))]"
      onDragEnter={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        onDragEnter()
      }}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        e.preventDefault()
        e.dataTransfer.dropEffect = "copy"
      }}
      onDragLeave={onDragLeave}
      onDrop={(e) => {
        e.preventDefault()
        onDrop(e.dataTransfer.files)
      }}
    >
      {/* 导航栏由 AppShell 常驻；入场过渡挂在 main 上——换页才重挂播一次，
          列表 ↔ 详情（/material-prep/:id）同一实例不重播，阅读器淡入不被叠加 */}
      <main className="app-page-enter relative flex min-h-[calc(var(--app-vh)*100-var(--app-navbar-h)-6rem)] flex-col px-7 pb-24 pt-6 max-[680px]:px-3 max-[680px]:pb-16 max-[680px]:pt-4">
        {/* 详情意图下**整块列表不渲染**（不是视觉隐藏）：
            · 避免刷新时先闪一帧列表；
            · 少跑一遍 packs 列表的派生计算与大列表渲染；
            · 阅读器是 FixedReader 覆盖层，列表留在下面只会白白参与布局。
            条件渲染比 display:none 更彻底：连 hooks 之外的子组件树都不挂载。 */}
        {!detailIntent && (
          <>
        <DeskTabs
          stage={stage}
          setStage={setStage}
          counts={stageCounts}
          uploading={uploading}
          onPickFiles={onPickFiles}
          onOpenShareLinks={() => setShareLinksOpen(true)}
          // 回传件待核对：跨案件、按可见性收窄。以**节点**插进页签行的右侧动作区，
          // 自己取数、自己开弹窗的职责一点没动（见 PendingEntry 的注释）。
          // 以前它是页签行下面独立的一行，凭空在页签与主卡片之间多出一条空白带。
          rightSlot={<PendingEntry />}
        />

        {/* 统一工具栏：阶段切换时它不重挂（在 key={stage} 那层之外），只有槽位变化，
            这样切页签时是「同一条工具栏换了控件」而不是「换了个页面」。 */}
        {/* 工具栏与主区域共用**同一个**卡片容器：工具栏是这张卡的表头（自带 border-b），
            主区域是卡身。以前这里各自套一层 DESK_SURFACE_CLASS，页面上会出现
            「两张上下叠放的独立卡片」，反而比统一前更分裂。 */}
        <div data-testid="desk-surface" className={DESK_SURFACE_CLASS}>
          <DeskToolbar
            stage={stage}
            slots={toolbarSlotsFor(stage)}
            handlers={{
              source,
              onSourceChange: setSource,
              unreadOnly,
              onUnreadOnlyChange: setUnreadOnly,
              unreadCount,
              search,
              onSearchChange: setSearch,
              onArchiveSettings: () => setArchiveSettingsOpen(true),
              viewMode,
              onViewModeChange: setViewMode,
            }}
          />

          <DeskMainArea
            stage={stage}
            tab={tab}
            viewMode={viewMode}
            source={source}
            // 主区域这条只被深链接用来「放开筛选找目标消息」，不记进偏好
            onSourceChange={overrideSource}
            search={search}
            onSearchChange={setSearch}
            unreadOnly={unreadOnly}
            onUnreadOnlyChange={setUnreadOnly}
            isLoading={packList.isLoading}
            error={packList.isLoadingError ? packList.error : null}
            visible={visible}
            leaving={leaving}
            gridRef={gridRef}
            wrapRef={wrapRef}
            ringRef={ringRef}
            onOpen={openAt}
            onReject={rejectPack}
            onAccept={setAssigning}
            onRename={setRenameTarget}
            onDelete={setDeleteTarget}
            hasMore={Boolean(packList.hasNextPage)}
            isLoadingMore={packList.isFetchingNextPage}
            loadMoreError={packList.isFetchNextPageError ? packList.error : null}
            onLoadMore={() => void packList.fetchNextPage()}
          />
        </div>
          </>
        )}
      </main>

      <DeskDropLayer
        dragging={dragging}
        fileInputRef={fileInputRef}
        onFiles={(fs) => {
          void handleFiles(fs)
        }}
      />

      {/* 详情意图但阅读器尚未就绪：显示与 ReaderLoading 同形的占位，
          而不是留一片空白。与 openId 分支共用同一层，避免两个转圈叠在一起。 */}
      {openId != null ? <Reader /> : detailIntent ? <ReaderLoading /> : null}

      <DeskDialogHost
        assigning={assigning}
        onAssignCancel={closeAssign}
        onAssignConfirm={(p: InboxMessage) => {
          closeAssign()
          void judge(p, 'done')
        }}
        deleteTarget={deleteTarget}
        onDeleteCancel={closeDelete}
        onDeleteConfirm={confirmDelete}
        deleting={deleting}
        renameTarget={renameTarget}
        onRenameClose={closeRename}
        shareLinksOpen={shareLinksOpen}
        onShareLinksOpenChange={setShareLinksOpen}
        archiveSettingsOpen={archiveSettingsOpen}
        onArchiveSettingsOpenChange={setArchiveSettingsOpen}
      />
    </div>
  )
}
