import { useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ChevronDown, ChevronRight, Pencil } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useReader } from '../../store'
import { runLine, useRunInfo } from './use-run-info'

/** 阅读器顶栏（≥1100px 单行合一）：返回 + 标题/副标题 + 工具组 + 不接/归案。
 *
 *  只有「不接 / 归案」两个真决策和工具组留在这里；「关闭」与返回是同一动作（close），已删。
 *  归案恒可点：没归完类时点击会跳到第一个未归类的段并提示（引导在 Reader），
 *  比禁用按钮 + 猜原因更省一个状态。未归类数是例外状态才出现的琥珀标——
 *  归类完了它就消失，顶栏回归安静。
 *
 *  <1100px（抽屉布局）与手机放不下工具组，由 Reader 在顶栏下方另渲染一行
 *  （ReaderToolbar 非 inline 形态），此处只接收桌面内联形态。
 *
 *  副标题行里还有一块「识别记录」（`RecognitionRun`）：能折叠的一行小字，只在草稿的段
 *  带 `splitRef` 时出现——律师问「这包上次什么时候识别、用了哪几个引擎、为什么失败」
 *  时才有东西可看，人工拆分 / 旧草稿不会凭空多一个空入口。 */
export function ReaderTopBar({
  title,
  subtitle,
  unclassified,
  tools,
  onBack,
  onReject,
  onAssign,
  onRename,
  onReplayTrigger,
}: {
  title: string
  subtitle: string
  unclassified: number
  tools?: ReactNode
  onBack: () => void
  onReject: () => void
  onAssign: () => void
  onRename: () => void
  /** 隐藏彩蛋入口：在顶栏「识别：…」小字上三连击或 Option+单击 触发多机器人识别回放 */
  onReplayTrigger?: () => void
}) {
  return (
    <div className="flex h-[54px] flex-none items-center gap-2 border-b border-border bg-card px-2.5">
      {/* 手机只留箭头：「材料预处理」四个字占掉标题的地盘，标题本身更要紧 */}
      <button
        type="button"
        onClick={onBack}
        className="flex h-8 flex-none items-center gap-1.5 rounded-panel px-2 text-body font-medium text-secondary-foreground hover:bg-secondary pointer-coarse:h-11 pointer-coarse:min-w-11 pointer-coarse:justify-center"
        title="返回列表 (Esc)"
        aria-label="返回材料预处理列表"
      >
        <ArrowLeft className="h-4 w-4" />
        <span className="hidden @min-[1100px]:inline">材料预处理</span>
      </button>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <span className="truncate text-body font-semibold">{title}</span>
          <button
            type="button"
            onClick={onRename}
            className="tap-expand grid h-[18px] w-[18px] flex-none place-items-center rounded text-secondary-foreground opacity-70 transition-colors hover:bg-secondary hover:opacity-100"
            title="重命名材料包"
            aria-label="重命名材料包"
          >
            <Pencil className="h-3 w-3" />
          </button>
        </div>
        <div className="flex items-center gap-2 truncate text-meta text-muted-foreground">
          <span className="truncate">{subtitle}</span>
          {unclassified > 0 && (
            <span className="flex-none rounded-full bg-status-yellow-bg px-1.5 py-px text-micro font-medium text-status-yellow-fg">
              {unclassified} 段未归类
            </span>
          )}
          <RecognitionRun onReplayTrigger={onReplayTrigger} />
        </div>
      </div>
      {/* 工具组（桌面内联形态，≥1100 才显示；<1100 由 Reader 渲染在顶栏下方一行） */}
      {tools}
      <div className="ml-auto flex flex-none items-center gap-1 max-[760px]:gap-1">
        <button
          type="button"
          onClick={onReject}
          className="flex h-8 flex-none items-center gap-1.5 rounded-panel border border-transparent bg-transparent px-2 text-body font-medium text-secondary-foreground transition-colors hover:border-border hover:bg-secondary pointer-coarse:h-11 pointer-coarse:min-w-11 pointer-coarse:justify-center"
          title="不接：已归档留痕，未建案"
        >
          不接
        </button>
        <button
          type="button"
          onClick={onAssign}
          title="归案：绑定案件后进入办案流程"
          className={cn(
            'flex h-8 flex-none items-center gap-1.5 rounded-panel bg-foreground px-2 text-body font-medium text-background transition-colors hover:opacity-85 pointer-coarse:h-11 pointer-coarse:min-w-11 pointer-coarse:justify-center',
          )}
        >
          归案
        </button>
      </div>
    </div>
  )
}

/**
 * 这批段来自哪次识别（时间 / 引擎 / 状态）。
 *
 * 为什么在这里破例直接读全局 store：需要的只是「当前草稿第一个带 splitRef 的段」的
 * 任务号，而 Reader 不在本次可改范围；为一个字符串把 jobId 从 Reader 一路 prop 穿过
 * 顶栏，会把两边契约都拉进同一次改动。这里只读不写。
 *
 * 多源包里各源各有自己的任务：顶栏只代表**第一个**带 splitRef 的段（这批段的起始来源）。
 * 一份都没有（人工拆分 / 旧草稿）时整块不渲染——没有识别记录就不给假入口。
 *
 * 折叠状态不落盘：它只是一行显示与否，下次打开重新展开比记住一个隐藏开关更好。
 */
function RecognitionRun({ onReplayTrigger }: { onReplayTrigger?: () => void }) {
  const jobId = useReader((s) => s.draft?.segs.find((sg) => sg.splitRef)?.splitRef?.jobId)
  const info = useRunInfo(jobId)
  const [open, setOpen] = useState(true)
  const clicksRef = useRef<number[]>([])
  // 还没查到（或查失败）时什么都不显示：这是附加信息，不给空壳和转圈
  if (!jobId || !info) return null

  const onRunTextClick = (e: React.MouseEvent) => {
    if (!onReplayTrigger) return
    if (e.altKey) {
      e.preventDefault()
      onReplayTrigger()
      return
    }
    const now = Date.now()
    const recent = clicksRef.current.filter((ts) => now - ts < 650)
    recent.push(now)
    clicksRef.current = recent
    if (recent.length >= 3) {
      clicksRef.current = []
      onReplayTrigger()
    }
  }

  // 允许收缩（不 flex-none）：这一行很长时先截自己，不去挤标题与右侧的「不接 / 归案」
  return (
    <span className="flex min-w-0 items-center gap-1 border-l border-border pl-2">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label={open ? '收起识别记录' : '展开识别记录'}
        title={open ? '收起识别记录' : '展开识别记录'}
        className="grid h-4 w-4 flex-none place-items-center rounded text-muted-foreground transition-colors hover:bg-secondary"
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
      </button>
      {open && (
        <span className="truncate select-none" onClick={onRunTextClick}>
          识别：{runLine(info)}
        </span>
      )}
    </span>
  )
}
