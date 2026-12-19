import { memo } from 'react'
import { FileText, Mail, MessageSquare, PackageCheck, TriangleAlert } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { cn } from '@/lib/utils'
import { friendlyTime } from '@/lib/format'
import { SOURCE_BADGE, SOURCE_LABEL, rowSubtitle } from '../constants'
import {
  canConvert,
  isPackSource,
  returnedBadgeOf,
  skippedAttachmentsOf,
  type InboxRow,
  type ReturnedFiling,
} from '../types'
import { useInboxItemViewport, type InboxItemViewport } from '../hooks/use-inbox-viewport'
import { AttachmentCountButton } from './AttachmentPeek'
import { ReturnedFilingBadge } from './ReturnedFilingBadge'

/** 来源类型 → 卡片左上角图标（与行版同一套映射） */
function SourceIcon({ row }: { row: InboxRow }) {
  const cls = 'h-4 w-4'
  if (isPackSource(row)) return <FileText className={cls} aria-hidden />
  if (row.source_type === 'court_sms') return <MessageSquare className={cls} aria-hidden />
  return <Mail className={cls} aria-hidden />
}

/**
 * 卡片容器的结构类（尺寸 / 间距 / 描边），骨架卡 `InboxCardSkeleton` 用同一串。
 *
 * 与行版 `INBOX_ROW_SHELL` 并列而**不复用**：行是横向三栏、卡是纵向堆叠，几何
 * 没有共同项；真正的契约是「同形态里骨架与实体同盒」，所以两个形态各有一串，
 * 各自的骨架各认自己那串。把两种盒子塞进一个常量只会让人加 `variant` 参数，
 * 然后骨架契约就散了。
 *
 * 没有 `overflow-hidden`：卡内有铺满整卡的拉伸按钮，focus 环要能画在卡外一圈，
 * 裁掉就看不见键盘焦点了。
 */
export const INBOX_CARD_SHELL =
  'group relative flex w-full flex-col gap-1.5 rounded-panel border border-border bg-card p-3 text-left transition-[border-color,box-shadow]'

/**
 * 收件箱卡片（宽屏卡片墙的单元）—— 与 `InboxRowItem` **同源同字段**，只换排布。
 *
 * ═══ 为什么不是"把行塞进多列" ═══
 * 一行装一条信息、宽屏时中间空出上千像素，是页面上最贵的一段浪费。卡片墙把每条
 * 变成自带日期、来源、附件的独立单元：一屏能读的条数与列数成正比，而主题能占
 * 两行不被截断（长主题在行里只剩十几个字）。代价写在 `view-fit.ts` 的注释里。
 *
 * ═══ 整卡可点，但卡内没有 onClick ═══
 * 主操作是铺满整卡的**拉伸按钮**（`absolute inset-0`），卡内其他真按钮
 * （附件份数胶囊）用 `relative z-[1]` 浮在它上面。这是为了不嵌套 `<button>`：
 * 卡片一旦写成「容器 onClick」，胶囊的 `stopPropagation` 就从防御变成唯一防线，
 * 点预览会连带开抽屉。层序固定为 **内容 0 / 拉伸层 1 / 卡内交互 2**。
 *
 * ═══ 为什么不做封面缩略图 ═══
 * `useAttachmentThumbnail` 挂载即发一条带鉴权的 blob 请求且不做跨组件共享缓存。
 * 一屏 20–40 张卡就是 20–40 个并发 authed 请求 + 同等数量的 objectURL 常驻。
 * 卡片只显示份数胶囊（点开才预览），把请求量留给真正要看的那一份。
 *
 * ═══ 为什么卡里不做"展开附件条" ═══
 * 栅格行高由同排最高的卡片决定：一张卡展开会把整排卡片一起拉高，视觉上是一次
 * 突兀的跳。要看全部附件走抽屉或预览左栏（那边本来就有列表）。
 *
 * ═══ 窄容器（< 644px）为什么换成紧凑形态 ═══
 * 那时墙只剩一列，卡片是满宽的——横向空间绰绰有余，浪费的是竖向：完整卡约 139px，
 * 而行只有 63px。所以窄容器下砍掉「主题第二行预留」与「发件人副标题」两处纯竖向
 * 开销（`@max-[643px]` 那几档容器查询），卡片降到约 100px 而主题、来源、时间、
 * 附件、可转全部还在。这不是"退回列表"，形态仍是用户选的那个，只是按容器宽度
 * 换密度——也是同一个 `@container`（在 InboxList 的滚动容器上）在起作用。
 */
export const InboxCardItem = memo(function InboxCardItem({
  row,
  active,
  onSelect,
  onPreview,
  returnedFiling,
  viewport,
}: {
  row: InboxRow
  viewport?: InboxItemViewport
  /** 当前在详情抽屉里打开的那条 */
  active: boolean
  onSelect: (row: InboxRow) => void
  /** 点附件份数胶囊：预览第一份附件（弹窗由列表层统一持有，见 InboxList） */
  onPreview: (row: InboxRow, index: number) => void
  /** 这条消息的回传件归位台账（由 InboxList 按页批量取好后逐卡下发，卡内不发请求） */
  returnedFiling?: ReturnedFiling
}) {
  const { itemProps, hidden, height } = useInboxItemViewport(viewport, active)
  const subject = row.subject || '(无主题)'
  const subtitle = rowSubtitle(row)
  const openButton = (
    <button
      type="button"
      onClick={() => onSelect(row)}
      aria-label={`打开：${subject}`}
      className="absolute inset-0 z-[1] cursor-pointer rounded-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-status-blue"
    />
  )
  if (hidden) {
    return (
      <article {...itemProps} className="relative min-h-35 @max-[643px]:min-h-25" style={{ minHeight: height }}>
        {openButton}
        <span className="sr-only">{subject} {subtitle}</span>
      </article>
    )
  }

  const packSource = isPackSource(row)
  const converted = Boolean(row.converted_message_id)
  const convertible = canConvert(row)
  const badge = returnedBadgeOf(row, returnedFiling)
  const attachments = row.attachments ?? []
  const skipped = skippedAttachmentsOf(attachments)
  const skippedTitle = skipped
    .map((att) => `${att.filename}：取回失败（${att.convert_skipped?.code ?? 'unknown'}）`)
    .join('\n')

  return (
    <article
      {...itemProps}
      className={cn(
        INBOX_CARD_SHELL,
        // hover 只加阴影、不改描边：`hover:border-*` 会盖掉下面的状态描边
        // （未读 / 选中都是靠描边表达的），v4 里变体规则排在基础工具类之后，
        // 类名顺序与 twMerge 都救不回来——所以状态色自带 hover 变体。
        'hover:shadow-sm',
        // 选中（抽屉开着）用描边而不是整卡铺色：卡片面积大，满铺色块在墙里太吵
        active && 'border-status-blue ring-1 ring-status-blue hover:border-status-blue',
        // 未读也用描边 + 一个小圆点，理由同上
        !row.is_read &&
          !active &&
          'border-status-blue/35 bg-status-blue-bg/30 hover:border-status-blue/60',
      )}
    >
      {/* 主操作：拉伸层。可访问名与行版**逐字一致**（`打开：{主题}`），
          现有 InboxView 的用例靠这个名字找"第几条消息"，换形态不用改测试。 */}
      {openButton}

      <div className="flex items-center gap-1.5">
        <span
          className={cn(
            'flex h-6 w-6 flex-none items-center justify-center rounded-ctl border',
            row.is_read
              ? 'border-border bg-card text-muted-foreground'
              : 'border-status-blue/30 bg-status-blue-bg text-status-blue',
          )}
        >
          <SourceIcon row={row} />
        </span>
        <span
          className={cn(
            // `source_name` 后端上限 128 字符：不截断会把整排挤爆（栅格是
            // `minmax(0,1fr)`，超出就在滚动容器里变成横向滚动条）
            'min-w-0 max-w-[14ch] truncate rounded-tag border px-1 text-micro font-medium leading-[15px]',
            SOURCE_BADGE[row.source_type] ?? 'border-border bg-secondary text-secondary-foreground',
          )}
          title={SOURCE_LABEL[row.source_type] ?? row.source_name}
        >
          {SOURCE_LABEL[row.source_type] ?? row.source_name}
        </span>
        {converted && (
          <span className="flex flex-none items-center gap-0.5 rounded-tag border border-status-green/30 bg-status-green-bg px-1.5 py-px text-micro font-medium leading-[15px] text-status-green-fg">
            <PackageCheck className="h-2.5 w-2.5" aria-hidden />
            已转
          </span>
        )}
        <span className="ml-auto flex min-w-0 flex-none items-center gap-1 text-meta text-muted-foreground">
          {!row.is_read && (
            <span
              data-testid="inbox-card-unread-dot"
              className="h-1.5 w-1.5 flex-none rounded-full bg-status-blue"
              aria-hidden
            />
          )}
          {/* fallback 会把原始 ISO 串整条倒出来，必须截断 */}
          <span className="max-w-[12ch] truncate tabular-nums">
            {friendlyTime(row.received_at, { fallback: row.received_at })}
          </span>
        </span>
      </div>

      {/* 主题两行：卡片墙存在的理由之一。`min-h` 撑住两行，短主题的卡不会比
          长主题的矮一截——否则同一排卡片会参差不齐。 */}
      {/* 两行主题是卡片墙存在的理由之一；`min-h-[2.7em]` = 2 × leading-[1.35]，
          短主题的卡不会比长主题的矮一截（否则同排卡片参差不齐）。
          窄容器（< 644px）收成单行：那时卡片满宽，一行就够，省下的 17.5px 是纯收益。 */}
      <h4
        className={cn(
          'line-clamp-2 min-h-[2.7em] text-body leading-[1.35] text-foreground',
          '@max-[643px]:line-clamp-1 @max-[643px]:min-h-[1.35em]',
          !row.is_read && 'font-semibold',
        )}
        title={subject}
      >
        {subject}
      </h4>

      {/* 发件人副标题：窄容器下省掉（同一发件人常常重复整屏，它在窄屏的性价比最低） */}
      <div className="truncate text-meta text-muted-foreground @max-[643px]:hidden" title={subtitle}>
        {subtitle}
      </div>

      {/* 归位徽标单独一行：案件名最多 12 字（约 130px），塞进底部的胶囊行后
          与「附件份数 + 可转材料包」拼起来会超出 300px 的最小卡宽（卡片不裁切，会溢出到邻卡上）。
          「未转入」跟它同一行且允许换行：两者同时出现时再各占一行，卡片会多出一条空白。 */}
      {(badge || skipped.length > 0) && (
        <div className="flex min-w-0 flex-wrap items-center gap-1">
          {badge && <ReturnedFilingBadge badge={badge} />}
          {skipped.length > 0 && (
            // 待办色（不是危险色）：包已经建好、其余附件都能用，只是少了几份要补
            <StatusBadge tone="yellow" size="xs" className="gap-0.5" title={skippedTitle}>
              <TriangleAlert className="h-2.5 w-2.5" aria-hidden />
              {skipped.length} 份附件未转入
            </StatusBadge>
          )}
        </div>
      )}

      <div className="mt-auto flex items-center gap-1.5 pt-0.5">
        {attachments.length > 0 ? (
          // 卡内不做展开条：`expandable={false}` 去掉箭头，避免整排卡被拉高。
          // 这一层 `z-[2]` 是关键：`AttachmentCountButton` 内部自带 `relative z-10`
          // （那是行为版调的），但本层是定位元素且有自己的 stacking context，
          // 内部 z-10 只在本层内部比较 —— 对外仍按 2 参与卡片内的层序竞争，
          // 因此稳定压过 z-[1] 的拉伸层。别删这一层只留内部的 z-10。
          <span data-testid="inbox-card-attachments" className="relative z-[2]">
            <AttachmentCountButton
              count={attachments.length}
              expanded={false}
              expandable={false}
              onPreview={() => onPreview(row, 0)}
              onToggleExpand={() => {}}
            />
          </span>
        ) : (
          row.has_attachments && (
            <span className="rounded-tag bg-secondary px-1 py-px text-micro text-secondary-foreground">
              {row.attachment_count} 附件
            </span>
          )
        )}
        {convertible && (
          <span className="rounded-tag border border-border px-1 py-px text-micro text-muted-foreground">
            可转材料包
          </span>
        )}
        {packSource && (
          <span className="rounded-tag border border-border px-1 py-px text-micro text-muted-foreground">
            材料包
          </span>
        )}
      </div>
    </article>
  )
})
