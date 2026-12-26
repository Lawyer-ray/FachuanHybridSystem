import { useCallback } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router'
import { X } from 'lucide-react'

import { cn } from '@/lib/utils'
import { materialPrepDetail } from '@/app/paths'
import { SOURCE_BADGE, SOURCE_LABEL } from '../constants'
import { useReturnedFilings } from '../hooks/use-inbox'
import type { InboxRow } from '../types'
import { MessageContent } from './MessageContent'

/**
 * 消息详情抽屉（右侧滑出）。
 *
 * 内容与动作全部在 `MessageContent`（首页收件箱卡的就地展开共用同一份），
 * 本组件只负责抽屉外壳：遮罩、头部来源徽章、关闭按钮。这样两处不会出现
 * 「抽屉能下载附件、首页展开不能」这类漂移。
 *
 * 为什么不直接进材料预处理：收件箱里绝大多数是**纯通知**（一张网告知书正文、
 * 判决书送达通知），没有附件可拆。对这类消息给一个能读正文的抽屉，比硬塞进
 * 材料预处理阅读器（会得到一个空包 + 「附件解析失败」的误导性提示）诚实得多。
 *
 * ## 进出场动画
 *
 * 沿用仓库既有的那套（`tw-animate-css` 的 `animate-in/out` + Tailwind 的
 * `duration-*` + 父层定时器收尾），与 `CopilotPanel` / `Sheet` 同构：
 *   遮罩：淡入 / 淡出；面板：从右滑入 / 向右滑出。
 *
 * - `fill-mode-both` 不能省：`animate-out` 默认 `fill-mode: none`，退场结束的
 *   下一帧会回跳到初始态，肉眼就是「滑出去又闪回来」。仓库为这个 bug 修过一次
 *   （changelog v27.8.7），这里直接带上。
 * - 时长 220ms / 入场曲线 `cubic-bezier(.16,1,.3,1)`：与 `.mp-reader`(0.24s)、
 *   `drawer-in`(0.2s) 同一节奏带，不自立一套。
 * - 两个 `motion-reduce:animate-none`：本文件不是 `index.css` 里那四个带
 *   `prefers-reduced-motion` 覆盖的手写 keyframe，`animate-in/out` 全仓没有统一兜底，
 *   所以在这里显式关掉。父层的等待时间也会一起归零（见 `drawer-motion.ts`）。
 * - **面板自身的 `transform` 不影响层级**：遮罩 `z-[60]` 与面板 `z-[61]` 是兄弟
 *   节点，各自建层叠上下文互不压制。但**不要**在外面再包一层带 `transform` 的
 *   容器——那会让两个 `fixed` 相对它定位（本页祖先里 `app-page-enter` 就有 transform）。
 *
 * ⚠️ 仍未做（与动画无关的存量债，不在本次范围）：Esc 关闭、焦点陷阱、`aria-modal`、
 * 打开时初始聚焦与关闭后焦点归还。`hooks/use-focus-trap.ts` 是现成的，接上即可。
 */
export function MessageDrawer({
  row,
  closing = false,
  onClose,
  onConverted,
}: {
  row: InboxRow
  /**
   * true = 正在播退场。此时组件仍挂载（否则 React 会在同一提交里卸载它，
   * 动画没机会播），类名切到 `animate-out`，且整层不再接收点击。
   */
  closing?: boolean
  onClose: () => void
  /** 转成材料包后跳转（由页面决定怎么走，抽屉不自己 navigate） */
  onConverted: (packId: number) => void
}) {
  const navigate = useNavigate()
  // 抽屉只开一条，单取这一条的台账：列表那份按页取回的 map 在 InboxList 里，
  // 不上提到 InboxView 是因为抽屉不总是开着，为一个弹窗把整页台账的状态往上抬不划算。
  const returnedFilings = useReturnedFilings([row.id])
  const returnedFiling = returnedFilings.data?.find((filing) => filing.inbox_message_id === row.id)

  const openPack = useCallback(
    (packId: number) => {
      // 同上：转到的是材料包，带 stage=todo 才不会在打开时闪一帧收件箱列表
      void navigate(`${materialPrepDetail(packId)}?stage=todo`)
      onClose()
    },
    [navigate, onClose],
  )

  // 必须 portal 到 body：AppShell 的 main 带 app-page-enter 入场动画，动画结束后
  // computed transform 仍是单位矩阵（animation-fill-mode: both），它会被当成
  // fixed 后代的包含块——消息抽屉变成了相对整张 7000px 长的列表定位（实测
  // top=54/bottom=7014，视口里只剩空白，看不到头部与关闭钮）。DetailDrawer 已因
  // 同一坑 portal 到 body（见其文件头注释），这里同口径修补。
  return createPortal(
    <>
      {/* 遮罩：点击关闭（抽屉内部点击不冒泡到遮罩，因为抽屉单独叠在上层）。
          退场期间 `pointer-events-none`：220ms 里它还在淡出，但不能挡住用户对
          页面的下一次点击。 */}
      <div
        data-state={closing ? 'closed' : 'open'}
        className={cn(
          'fixed inset-0 z-[60] bg-foreground/20 backdrop-blur-[1px]',
          'duration-200 fill-mode-both motion-reduce:animate-none',
          closing ? 'animate-out fade-out-0 pointer-events-none' : 'animate-in fade-in-0',
        )}
        onClick={onClose}
        aria-hidden
      />
      <aside
        data-state={closing ? 'closed' : 'open'}
        className={cn(
          'fixed inset-y-0 right-0 z-[61] flex w-full max-w-[560px] flex-col border-l border-border bg-card shadow-md',
          'duration-[220ms] ease-[cubic-bezier(.16,1,.3,1)] fill-mode-both motion-reduce:animate-none',
          closing ? 'animate-out slide-out-to-right pointer-events-none' : 'animate-in slide-in-from-right',
        )}
        role="dialog"
        aria-label="消息详情"
      >
        {/* 头部：主题 + 来源 + 关闭 */}
        <header className="flex items-start gap-3 border-b border-border px-5 py-4">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span
                className={cn(
                  'flex-none rounded-tag border px-1.5 py-px text-micro font-medium',
                  SOURCE_BADGE[row.source_type] ?? 'border-border bg-secondary text-secondary-foreground',
                )}
              >
                {SOURCE_LABEL[row.source_type] ?? row.source_name}
              </span>
              {row.has_attachments && (
                <span className="text-meta text-muted-foreground">{row.attachment_count} 个附件</span>
              )}
            </div>
            <h2 className="mt-1.5 text-body font-semibold leading-snug break-words">{row.subject || '(无主题)'}</h2>
            <p className="mt-1 text-meta text-muted-foreground break-all">
              {row.sender || row.source_name}
              {row.recipient ? ` · ${row.recipient}` : ''}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-7 w-7 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        {/* 主体：正文 + 附件 + 动作（与首页就地展开共用 MessageContent） */}
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <MessageContent row={row} onConverted={onConverted} onOpenPack={openPack} returnedFiling={returnedFiling} />
        </div>
      </aside>
    </>,
    document.body,
  )
}
