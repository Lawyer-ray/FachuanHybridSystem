import { useCallback } from 'react'

import type { Inconsistency, PageKey, PageQualityByMi } from '../../types'
import { toggleReviewed } from '../../draft'
import { useReader } from '../../store'
import { DocTodoDrawer } from './DocTodoDrawer'
import { InconsistencyDrawer } from './InconsistencyDrawer'
import { AutoSplitProgress } from './AutoSplitProgress'
import { SelectionBar } from './SelectionBar'
import type { JobProgressSnapshot } from './auto-split-helpers'

/** 自动分段任务会话态（结构由 use-auto-split-task 定义；这里只要面板用得到的那部分） */
export type AutoSplitTaskView = {
  jobId: string | null
  snapshot: JobProgressSnapshot | null
  /** 本页面亲自发起的任务（接管来的只展示、不回写草稿） */
  owned: boolean
}

/**
 * 阅读器上「浮在三栏之上」的抽屉与底栏：跨页不一致清单、证件页待补录、
 * 自动分段进度浮条、选页汇总条。
 *
 * 与 ReaderColumns 分开：这些不是布局的一部分（不进 flex 高度分配，也不给中栏的
 * overflow 加耦合），它们的开关态由 ReaderBody 持有，这里只负责渲染。
 *
 * 唯一的例外是待补录清单的「已处理」开关：它读写的 `draft.reviewChecked` 直接在这里
 * 从 store 取。因为 `DocTodoDrawer` 只有这一个调用点，而「组件支持了 prop、调用方忘了
 * 传」正是这个开关上一版在生产里完全看不见的原因——少一层 prop 转手就少一个漏接点。
 */
export function ReaderOverlays({
  inconsistencyOpen,
  onInconsistencyOpenChange,
  inconsistencies,
  docTodoOpen,
  onDocTodoOpenChange,
  pageQualityByMi,
  onGotoAnyPage,
  autoSplitTask,
  onHideAutoSplit,
  selPages,
  selCount,
  selCross,
  onClearSel,
  onApplySel,
}: {
  inconsistencyOpen: boolean
  onInconsistencyOpenChange: (open: boolean) => void
  inconsistencies: Inconsistency[]
  docTodoOpen: boolean
  onDocTodoOpenChange: (open: boolean) => void
  pageQualityByMi: PageQualityByMi | null
  onGotoAnyPage: (p: number) => void
  autoSplitTask: AutoSplitTaskView | null
  onHideAutoSplit?: () => void
  selPages: PageKey[]
  selCount: number
  selCross: boolean
  onClearSel: () => void
  onApplySel: () => void
}) {
  // 已处理标记记的是**律师的判断**（“这页我看过了”），所以与其它草稿编辑走同一条通道：
  // store 的 `update` → 防抖保存（450ms）。参照引擎分歧的已核对（ReaderBody 传
  // `engineChecked` / `onToggleEngineChecked`），换成页级键、写另一个字段。
  const reviewChecked = useReader((s) => s.draft?.reviewChecked)
  const update = useReader((s) => s.update)
  const onToggleReviewed = useCallback(
    (key: string) => update((d) => ({ ...d, reviewChecked: toggleReviewed(d.reviewChecked, key) })),
    [update],
  )

  return (
    <>
      {/* 全本跨页不一致清单：从左栏徽标打开，点页号直接跳到那一页 */}
      <InconsistencyDrawer
        open={inconsistencyOpen}
        onOpenChange={onInconsistencyOpenChange}
        items={inconsistencies}
        onGotoPage={onGotoAnyPage}
      />

      {/* 全卷证件页待补录：从左栏证件徽标打开，「查看原页」跳到那一页 */}
      <DocTodoDrawer
        open={docTodoOpen}
        onOpenChange={onDocTodoOpenChange}
        pageQualityByMi={pageQualityByMi}
        onGotoPage={onGotoAnyPage}
        // 与 ReaderBody 传 engineChecked 同形：缺省（旧草稿）就是一条都没勾过
        reviewChecked={reviewChecked ?? []}
        onToggleReviewed={onToggleReviewed}
      />

      {/* 自动分段进度：底部浮条，与选页汇总条同一范式（不参与 flex 高度分配，
          不给中栏的 overflow 加滚动耦合）。没有快照时显示「准备中」——提交 164 页
          本身要几十秒，那段空白期也得有反馈。 */}
      {autoSplitTask &&
        (autoSplitTask.jobId || autoSplitTask.snapshot) && (
          <AutoSplitProgress
            snapshot={autoSplitTask.snapshot ?? pendingSnapshot(autoSplitTask.jobId)}
            onDismiss={onHideAutoSplit ?? (() => {})}
          />
        )}

      {/* 选页汇总条 */}
      {selPages.length > 0 && (
        <SelectionBar count={selCount} cross={selCross} onClear={onClearSel} onApply={onApplySel} />
      )}
    </>
  )
}

/**
 * 刚提交、还没轮询到第一份快照时的占位：进度 0、阶段取字（面板据此显示
 * 「正在识别文字」）。与消费它的浮条放在一起——放到 auto-split-helpers.ts 会把
 * 那个文件从 348 行顶进 351–450 的软红线区间。
 */
function pendingSnapshot(jobId: string | null): JobProgressSnapshot {
  return {
    jobId: jobId ?? '',
    status: 'pending',
    stage: '',
    progressPct: 0,
    processedPages: 0,
    totalPages: 0,
    elapsedSeconds: null,
    staleSeconds: null,
    errorMessage: '',
    dualEngines: '',
    sourceName: '',
  }
}
