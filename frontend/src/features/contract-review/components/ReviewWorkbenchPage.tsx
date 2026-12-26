import { useCallback, useEffect, useRef, useState } from 'react'
import { projectDetail } from '@/app/paths'
import { useNavigate, useParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { toast } from 'sonner'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { OfficeView, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'
import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import { getContentVersion, getTaskStatus, listVersions } from '../api'
import { RevisionList } from '../components/RevisionList'
import { DEFAULT_REVIEW_INSTRUCTION } from '../constants'
import { ReviewAssistant } from './ReviewAssistant'
import { VersionChainButton, VersionChainPanel } from '../components/VersionChainPanel'
import { progressText, revisedFileName } from '../domain'
import { useRevisions } from '../hooks/use-revisions'
import type { ReviewEditorMode, ReviewRevision } from '../types'

/** 本页 query key 工厂（修订清单的键在 use-revisions 里，同一前缀 contract-review） */
const reviewPageKeys = {
  versions: (taskId: string | null) => ['contract-review', 'versions', taskId] as const,
  contentVersion: (taskId: string | null) => ['contract-review', 'content-version', taskId] as const,
  taskStatus: (taskId: string | null) => ['contract-review', 'task-status', taskId] as const,
}

/**
 * 合同复审工作台。
 *
 * 三栏与律师的真实动作一一对应：
 * - 左：AI 建议清单（看 AI 想改什么 → 采纳 / 驳回）
 * - 中：OnlyOffice 画布（真文档、真修订痕迹）
 * - 右：AI 对话（选中文档原文 → 指令 → 以修订插入）
 *
 * 路由：`/projects/:id/review/:taskId`
 */
export function ReviewWorkbenchPage() {
  const { id: projectId, taskId } = useParams<{ id: string; taskId: string }>()
  const navigate = useNavigate()
  const { items, isLoading, error, busyId, pendingCount, decide } = useRevisions(taskId ?? null)
  const [mode, setMode] = useState<ReviewEditorMode>('review')
  /** 画布里有未保存的手工修改（DS onDocumentStateChange）；返回 / 关页前要拦一下 */
  const [dirty, setDirty] = useState(false)
  /** 脏着点「返回项目」时先弹确认，不直接卸载页面 */
  const [confirmLeave, setConfirmLeave] = useState(false)
  /**
   * 当前选区（来自 OnlyOffice 插件桥）。
   *
   * 选区只存在于 DS 内核上下文，React 侧拿不到，必须由插件通过
   * `window.parent.parent.postMessage` 递出来。这里只做一件事：收下并交给右栏。
   *
   * `explicit` 表示用户主动框选（而非光标移动导致的空选），只有它为真才更新 ——
   * 否则点一下文档空白就把选区清掉，律师刚框好的条款会消失。
   */
  const [selection, setSelection] = useState('')
  /**
   * 从左侧建议卡带进右栏的选区与指令。
   *
   * 文档里的真实选区只存在于 OnlyOffice 内核，靠插件桥递出来；演示时人工框选
   * 不稳定，而左栏每条建议本身就带条款原文。点「定位」时把它当选区送进右栏，
   * AI 立刻能出改法 —— 这条路径不依赖选区桥，也不改文档，只是把上下文搬过去。
   */
  const [autoPrompt, setAutoPrompt] = useState<{ text: string; instruction: string; seq: number } | null>(null)
  const promptSeq = useRef(0)
  /**
   * 文档内容版本（喂给 OfficeView 的 version）。
   *
   * 以前这里拼的是 `taskId:acceptedCount`——每采纳一条就变，于是 OfficeView
   * 把 DS 画布整篇销毁重建（首次 5–15 秒）。律师逐条过 30 处建议就要等 30 次。
   *
   * 真正该重建的时机只有「文档内容变了」：即编辑器保存回写（人工改动 /
   * 插件写入修订后保存）导致 saved_version 递增。采纳只改 DB 状态、不写
   * docx，不该动画布。
   *
   * 不轮询：只有「可能在文档里落痕」的动作（写入AI修订 / 强制保存）之后才需要重查，
   * 常态下每 2 秒一次请求只是白烧带宽。首挂与切换任务时拉一次拿到当前值，
   * 之后由 contentVersionQuery.refetch 按需重查。
   */
  const contentVersionQuery = useQuery({
    queryKey: reviewPageKeys.contentVersion(taskId ?? null),
    queryFn: ({ signal }) => getContentVersion(taskId as string, signal),
    enabled: taskId != null,
    // 版本取不到不阻断阅读：OfficeView 仍能用空版本挂载，只是不会自动重建
    retry: false,
  })
  const contentVersion = contentVersionQuery.data?.content_version ?? ''

  /** 版本链：右侧面板显示「改过几轮、每轮谁改的、从哪版改出来」 */
  const [showVersions, setShowVersions] = useState(false)
  // 面板打才拉（enabled）：版本链不是高频信息，不值得进首屏关键路径
  const versionsQuery = useQuery({
    queryKey: reviewPageKeys.versions(taskId ?? null),
    queryFn: ({ signal }) => listVersions(taskId as string, signal),
    enabled: taskId != null && showVersions,
  })
  const versions = versionsQuery.data?.items ?? []
  const versionsLoading = versionsQuery.isPending && showVersions
  const versionsError = versionsQuery.error ? errMessage(versionsQuery.error, '加载版本链失败') : null

  /** DS 顶栏文件名：优先任务产物真名（与 /download 返回的文件一致，自带 .docx） */
  const taskStatusQuery = useQuery({
    queryKey: reviewPageKeys.taskStatus(taskId ?? null),
    queryFn: ({ signal }) => getTaskStatus(taskId as string, signal),
    enabled: taskId != null,
    // 文件名只影响 DS 标题展示：取不到就沿用兜底名，不重试也不打断复审
    retry: false,
    select: (task) => task.output_filename,
  })
  const fileName = taskStatusQuery.data || '合同（法穿SI修订）.docx'

  const total = items.length

  /** 定位：跳到文档对应处。当前由编辑器侧完成（DS 内建查找），这里只做提示。 */
  const locate = useCallback((rev: ReviewRevision) => {
    // 带上这一条的原文与依据，右栏据此直接出改法
    promptSeq.current += 1
    setAutoPrompt({
      text: rev.original,
      instruction: rev.reason
        ? `按这个依据改写：${rev.reason.slice(0, 120)}`
        : DEFAULT_REVIEW_INSTRUCTION,
      seq: promptSeq.current,
    })
  }, [])

  const onDecide = useCallback(
    (rev: ReviewRevision, action: 'accept' | 'reject', reason?: string): void => {
      // decide 是异步的，但这里是 UI 回调：返回 void，失败由 hook 内部回滚
      void decide(rev, action, reason)
    },
    [decide],
  )

  /**
   * 未决策的建议不会写入文档，所以还有 pending 时必须二次确认；
   * 全部决策完就没有可丢的东西，不必再拦一道。
   * 确认用全站统一的 AlertDialog（window.confirm 在 OnlyOffice 画布内会被
   * 浏览器的「阻止此页面创建更多对话框」吞掉，且样式与其他确认框不一致）。
   */
  const [confirmFinalize, setConfirmFinalize] = useState(false)

  const saveFinalCopy = useCallback(() => {
    toast.success('已保存定稿', {
      description: revisedFileName('合同.docx'),
    })
  }, [])

  const finalize = useCallback(() => {
    if (pendingCount > 0) {
      setConfirmFinalize(true)
      return
    }
    saveFinalCopy()
  }, [pendingCount, saveFinalCopy])

  /** 关页签/刷新最后一道提醒（页面内返回走确认弹窗，浏览器原生关闭只能靠 beforeunload） */
  useEffect(() => {
    if (!dirty) return
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])

  const backToProject = useCallback(() => {
    if (dirty) {
      setConfirmLeave(true)
      return
    }
    void navigate(projectDetail(projectId))
  }, [dirty, navigate, projectId])

  if (!taskId) {
    return <CenterHint text="缺少审查任务 ID" />
  }

  return (
    <main className="app-page-enter @container mx-auto flex h-[calc(var(--app-vh)*100-56px)] max-w-[1600px] flex-col px-[22px] pb-4 pt-3">
      {/* 页头：窄屏允许折行（此前 6 个控件挤在一行，320/390 视口直接顶出视口右侧 65px） */}
      <div className="flex flex-none flex-wrap items-center gap-x-3 gap-y-2 pb-2.5">
        <button
          type="button"
          className="inline-flex h-[31px] items-center gap-1.5 rounded-card border border-border bg-card px-2.5 text-small font-[550] text-secondary-foreground transition-colors hover:bg-secondary"
          onClick={backToProject}
        >
          <ArrowLeft className="size-3.5" />
          返回项目
        </button>
        <div className="min-w-0 flex-1">
          <h1 className="text-lead font-[650] tracking-[-0.01em]">合同复审</h1>
          <p className="mt-0.5 text-meta text-muted-foreground">
            {isLoading ? '正在加载修订清单…' : progressText(total, pendingCount)}
          </p>
        </div>
        <div className="flex flex-none flex-wrap items-center gap-1.5 max-[680px]:basis-full">
          {(['review', 'view', 'edit'] as ReviewEditorMode[]).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setMode(m)}
              className={cn(
                'h-[27px] rounded-ctl border px-2.5 text-meta font-medium transition-colors',
                mode === m
                  ? 'border-foreground bg-foreground text-background'
                  : 'border-border bg-card text-secondary-foreground hover:bg-secondary',
              )}
            >
              {m === 'review' ? '锁定修订' : m === 'view' ? '只读' : '完全编辑'}
            </button>
          ))}
          <VersionChainButton count={versions.length} onClick={() => setShowVersions((v) => !v)} />
          <button
            type="button"
            className="ml-1 h-[31px] rounded-card border border-foreground bg-foreground px-3.5 text-small font-semibold text-background transition-opacity hover:opacity-85 max-[680px]:ml-auto"
            onClick={finalize}
          >
            保存定稿
          </button>
        </div>
      </div>

      {error && (
        <ErrorBlock
          error={error}
          // error 已是 errMessage 抽好的中文：直接回显，不再二次抽取（原样报错，不加新交互）
          fallback={error}
          className="mb-2 px-3 py-2 text-left text-meta"
        />
      )}

      {/* 三栏。断点全部走容器查询（本路由在宽屏恒并排 Bot，视口断点
          量不到被吃掉的几百像素，三栏会挤成一条条窄缝）：
          ≥1150 三栏（≈ 旧视口 1200 扣页边距）／≥850 建议清单+画布／再窄只留画布 */}
      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden rounded-panel border border-border bg-card shadow-sm @min-[850px]:grid-cols-[260px_minmax(0,1fr)] @min-[1150px]:grid-cols-[290px_minmax(0,1fr)_320px]">
        {/* 左：建议清单 */}
        <aside className="min-h-0 border-r border-border-light @max-[850px]:hidden">
          {isLoading ? (
            <LoadingBlock className="h-full" />
          ) : (
            <RevisionList items={items} busyId={busyId} onDecide={onDecide} onLocate={locate} />
          )}
        </aside>

        {/* 中：编辑器 */}
        <div className="min-h-0 overflow-hidden">
          <OfficeView
            fileUrl={`/api/v1/contract-review/${encodeURIComponent(taskId)}/download`}
            fileName={fileName}
            mode={mode}
            version={contentVersion}
            onDirtyChange={setDirty}
            onPluginMessage={(msg: PluginBridgeMessage) => {
              if (msg.type === 'selection' && msg.explicit) {
                setSelection(msg.text ?? '')
                // 律师主动框选新选区：清掉左栏「定位」带进来的原文，否则右栏
                // effectiveSelection 永远优先 autoPrompt，新选区被永久遮蔽
                setAutoPrompt(null)
              }
            }}
          />
        </div>

        {/* 右：版本链 / AI 对话。版本链展开时占据右栏（同一块地方不并排挤） */}
        <aside className="flex min-h-0 flex-col border-l border-border-light @max-[1150px]:hidden">
          {showVersions ? (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex flex-none items-center justify-between border-b border-border-light px-3.5 py-2.5">
                <span className="text-small font-semibold">版本链</span>
                <button
                  type="button"
                  className="text-meta text-muted-foreground transition-colors hover:text-foreground"
                  onClick={() => setShowVersions(false)}
                >
                  收起
                </button>
              </div>
              <VersionChainPanel
                items={versions}
                isLoading={versionsLoading}
                error={versionsError}
              />
            </div>
          ) : (
            <ReviewAssistant
              taskId={taskId ?? ''}
              selection={selection}
              autoPrompt={autoPrompt}
              onApplied={() => void contentVersionQuery.refetch()}
            />
          )}
        </aside>
      </div>

      <AlertDialog open={confirmLeave} onOpenChange={setConfirmLeave}>
        <AlertDialogContent className="max-w-none sm:max-w-[360px]">
          <AlertDialogHeader>
            <AlertDialogTitle>还有未保存的修改</AlertDialogTitle>
            <AlertDialogDescription>
              文档里手工修改的内容尚未保存，离开后这些修改会丢失。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续编辑</AlertDialogCancel>
            <AlertDialogAction onClick={() => void navigate(projectDetail(projectId))}>
              放弃修改并返回
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={confirmFinalize} onOpenChange={setConfirmFinalize}>
        <AlertDialogContent className="max-w-none sm:max-w-[360px]">
          <AlertDialogHeader>
            <AlertDialogTitle>还有 {pendingCount} 处建议未决策</AlertDialogTitle>
            <AlertDialogDescription>
              未决策的建议不会写入文档。仍要保存定稿吗？
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续审阅</AlertDialogCancel>
            <AlertDialogAction onClick={saveFinalCopy}>保存定稿</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </main>
  )
}

function CenterHint({ text }: { text: string }) {
  return (
    <main className="grid min-h-[calc(var(--app-vh)*60)] place-items-center px-6">
      <p className="text-body text-muted-foreground">{text}</p>
    </main>
  )
}
