import { memo, useState } from 'react'
import { FileText, Mail, MessageSquare, PackageCheck, TriangleAlert } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { cn } from '@/lib/utils'
import { friendlyTime } from '@/lib/format'
import { SOURCE_BADGE, SOURCE_LABEL, UNREAD_ACCENT, rowSubtitle } from '../constants'
import {
  canConvert,
  isPackSource,
  returnedBadgeOf,
  skippedAttachmentsOf,
  type InboxRow,
  type ReturnedFiling,
} from '../types'
import { useAttachmentPreview } from '../hooks/use-attachment-preview'
import { useInboxItemViewport, type InboxItemViewport } from '../hooks/use-inbox-viewport'
import { AttachmentCountButton, AttachmentStrip } from './AttachmentPeek'
import { AttachmentPreview } from './AttachmentPreview'
import { ReturnedFilingBadge } from './ReturnedFilingBadge'

/** 来源类型 → 行首图标（法院类用印章感的 Mail / 短信气泡，材料包用盒子） */
function SourceIcon({ row }: { row: InboxRow }) {
  const cls = 'h-4 w-4'
  if (isPackSource(row)) return <FileText className={cls} aria-hidden />
  if (row.source_type === 'court_sms') return <MessageSquare className={cls} aria-hidden />
  return <Mail className={cls} aria-hidden />
}

/**
 * 行容器结构类（尺寸 / 间距 / 对齐），骨架行 `InboxRowSkeleton` 用同一串。
 *
 * 只放结构：`group`（交互态标记）、`relative`（整行按钮的定位上下文）、
 * `text-left` / `transition-colors` 留在 InboxRowItem 自己身上——骨架不需要它们。
 * 骨架与真行共用同一常量是「数据到位不跳」的前提，不要再复制一份。
 */
export const INBOX_ROW_SHELL = 'flex w-full items-start gap-3 px-4 py-3'

/**
 * 收件箱单行。
 *
 * 视觉四要素：未读色条（左）、来源徽章 + 主题（中）、附件小样 + 时间（右）。
 * 未读用左侧 2px 竖条而不是整行变色——整行变色在长列表里太吵，而竖条
 * 扫一眼即可定位到哪几条没看。
 *
 * ## 为什么这一行不再是 `<button>`
 *
 * 行内要放**真按钮**（预览附件、展开附件条）。`<button>` 里嵌 `<button>` 是非法
 * HTML：浏览器会把它拆开，键盘与读屏行为全乱。改成 `<li>` + 一个铺满整行的
 * 「拉伸按钮」（`absolute inset-0`）承担「打开详情」的主操作，行内的其他按钮
 * 用 `relative z-10` 浮在上面——这是不嵌套交互元素又能整行可点的标准做法。
 *
 * ## 为什么附件小样放在行内
 *
 * 收件箱里最难的判断是「这条要不要进材料预处理」，而扫描件的主题常常毫无
 * 信息（`Attached Image`、`1153_001.pdf`）。份数胶囊点开就预览第一份，
 * 多份时展开看全部——判断从「点进去看」变成「扫一眼」。
 */
export const InboxRowItem = memo(function InboxRowItem({
  row,
  active,
  onSelect,
  returnedFiling,
  viewport,
}: {
  row: InboxRow
  viewport?: InboxItemViewport
  /** 当前在右侧详情抽屉里打开的那条 */
  active: boolean
  onSelect: (row: InboxRow) => void
  /** 这条消息的回传件归位台账（由 InboxList 按页批量取好后逐行下发，行内不发请求） */
  returnedFiling?: ReturnedFiling
}) {
  const [expanded, setExpanded] = useState(false)
  const preview = useAttachmentPreview()
  const { itemProps, hidden, height } = useInboxItemViewport(viewport, active || expanded || !!preview.target)
  const subject = row.subject || '(无主题)'
  const openButton = (
    <button
      type="button"
      onClick={() => onSelect(row)}
      aria-label={`打开：${subject}`}
      className="absolute inset-0 z-0 cursor-pointer focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-status-blue"
    />
  )
  if (hidden) {
    return (
      <li {...itemProps} className="relative h-16 max-[520px]:h-20" style={{ height }}>
        {openButton}
        <span className="sr-only">{subject} {rowSubtitle(row)}</span>
      </li>
    )
  }

  const packSource = isPackSource(row)
  const converted = Boolean(row.converted_message_id)
  const convertible = canConvert(row)
  const badge = returnedBadgeOf(row, returnedFiling)
  // 老后端 / 旧缓存里没有 attachments 字段时不至于整页崩掉
  const attachments = row.attachments ?? []
  // 包少了几份是必须让律师看见的待办（且只能从源消息上看到），所以每次渲染都算一遍；
  // 名单很短，不值得为它加 memo 或缓存。
  const skipped = skippedAttachmentsOf(attachments)
  const skippedTitle = skipped
    .map((att) => `${att.filename}：取回失败（${att.convert_skipped?.code ?? 'unknown'}）`)
    .join('\n')
  const openPreview = (index: number) => preview.open({ messageId: row.id, subject, attachments, index })

  return (
    <li
      {...itemProps}
      className={cn(
        'group relative text-left transition-colors',
        INBOX_ROW_SHELL,
        active ? 'bg-secondary/70' : 'hover:bg-secondary/40',
        !row.is_read && 'font-medium',
      )}
    >
      {/* 整行主操作：打开右侧详情抽屉（不是预览——预览由份数胶囊承担） */}
      {openButton}

      {/* 未读色条 */}
      {!row.is_read && (
        <span className={cn('absolute inset-y-2 left-0 w-[2px] rounded-full', UNREAD_ACCENT)} aria-hidden />
      )}

      <span
        className={cn(
          'mt-0.5 flex h-8 w-8 flex-none items-center justify-center rounded-card border',
          row.is_read
            ? 'border-border bg-card text-muted-foreground'
            : 'border-status-blue/30 bg-status-blue-bg text-status-blue',
        )}
      >
        <SourceIcon row={row} />
      </span>

      <span className="min-w-0 flex-1">
        {/* 允许换行：手机窄屏（320px 时中栏只剩 ~120px）里「待选案件（5 个候选）」
            这类徽标本身就有 111px，和主题挤在同一行会把主题压成 0 宽。折到下一行后
            主题独占整行，徽标仍完整可见。 */}
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span
            className={cn(
              // 窄屏给主题两行：一行只够十来个字，收件箱里最先要看的就是主题
              'truncate text-body leading-[1.35] max-[520px]:line-clamp-2 max-[520px]:whitespace-normal',
              row.is_read ? 'text-foreground/85' : 'text-foreground',
              !row.is_read && 'font-semibold',
            )}
            title={subject}
          >
            {subject}
          </span>
          {converted && (
            <span className="flex flex-none items-center gap-0.5 rounded-tag border border-status-green/30 bg-status-green-bg px-1.5 py-px text-micro font-medium text-status-green-fg">
              <PackageCheck className="h-2.5 w-2.5" aria-hidden />
              已转
            </span>
          )}
          {skipped.length > 0 && (
            // 待办色（不是危险色）：包已经建好、其余附件都能用，只是少了几份要补
            <StatusBadge tone="yellow" size="xs" className="gap-0.5" title={skippedTitle}>
              <TriangleAlert className="h-2.5 w-2.5" aria-hidden />
              {skipped.length} 份附件未转入
            </StatusBadge>
          )}
          {badge && <ReturnedFilingBadge badge={badge} />}
        </span>
        <span className="mt-0.5 flex items-center gap-1.5 text-meta text-muted-foreground">
          <span
            className={cn(
              'flex-none rounded-tag border px-1 py-px text-micro font-medium',
              SOURCE_BADGE[row.source_type] ?? 'border-border bg-secondary text-secondary-foreground',
            )}
          >
            {SOURCE_LABEL[row.source_type] ?? row.source_name}
          </span>
          <span className="min-w-0 truncate" title={rowSubtitle(row)}>
            {rowSubtitle(row)}
          </span>
        </span>

        {expanded && attachments.length > 0 && (
          <AttachmentStrip messageId={row.id} attachments={attachments} onPreview={openPreview} />
        )}
      </span>

      <span className="flex flex-none flex-col items-end gap-1">
        <span className="text-meta text-muted-foreground">
          {friendlyTime(row.received_at, { fallback: row.received_at })}
        </span>
        <span className="flex items-center gap-1.5">
          {attachments.length > 0 ? (
            <AttachmentCountButton
              count={attachments.length}
              expandable={attachments.length > 1}
              expanded={expanded}
              onPreview={() => openPreview(0)}
              onToggleExpand={() => setExpanded((v) => !v)}
            />
          ) : (
            row.has_attachments && (
              // 后端说「有附件」但没带元信息（老数据 / 消息未同步完）：保留原提示，
              // 不给假的可点入口
              <span className="rounded-tag bg-secondary px-1 py-px text-micro text-secondary-foreground">
                {row.attachment_count} 附件
              </span>
            )
          )}
          {/* 可转但未转：给一个极简提示，不放大成按钮（行本身就是入口） */}
          {/* 窄屏收起这两个次要徽标：它们把主题/发送人挤成五六个字，
              而「能不能转」在点开的抽屉里同样看得到 */}
          {convertible && (
            <span className="rounded-tag border border-border px-1 py-px text-micro text-muted-foreground max-[520px]:hidden">
              可转材料包
            </span>
          )}
          {packSource && (
            <span className="rounded-tag border border-border px-1 py-px text-micro text-muted-foreground max-[520px]:hidden">
              材料包
            </span>
          )}
        </span>
      </span>

      {/* 预览弹窗：portal 到 body，放在行内只是为了让它跟着这一行的状态走 */}
      {preview.target && (
        <AttachmentPreview target={preview.target} onClose={preview.close} onSwitch={preview.select} />
      )}
    </li>
  )
})
