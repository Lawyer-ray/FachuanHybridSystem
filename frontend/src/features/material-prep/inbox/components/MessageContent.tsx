import { Download, Eye, ExternalLink, Loader2 } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'

import { ErrorBlock } from '@/components/shared/AsyncState'
import { errMessage } from '@/lib/errors'
import { getInboxMessage } from '../api'
import { attachmentDisplayName, attachmentMetaLabel } from '../domain'
import { useAttachmentOpener } from '../hooks/use-attachment-opener'
import { useAttachmentPreview } from '../hooks/use-attachment-preview'
import type { InboxDetail, MessageContentRow, ReturnedFiling } from '../types'
import { AttachmentThumb } from './AttachmentPeek'
import { AttachmentPreview } from './AttachmentPreview'
import { ContractMatchPanel } from './ContractMatchPanel'
import { MailHtmlBody } from './MailHtmlBody'
import { MessageActions } from './MessageActions'

// 行形状已移到 types.ts（MessageActions 也要用）；这里重新导出，旧导入路径保持可用。
export type { MessageContentRow }

/**
 * 一条收件箱消息的可读内容（正文 + 附件 + 底部动作）。
 *
 * **为什么抽出来**：右侧滑出的 `MessageDrawer` 和首页收件箱卡的**就地展开**
 * 是同一份内容、同一组动作（进材料预处理 / 转材料包），只有外壳不同
 * （抽屉会遮住列表，展开是手风琴）。两处各写一份必然漂移——尤其是附件
 * 下载必须走「换一次性票据」那条路径（见 use-attachment-opener 的 401 教训），
 * 漏抄一次就是「用自己的账号下自己的材料也失败」。
 *
 * 加载态沿用收件箱页的约定：查询失败必须与「没有正文」区分开（同 SideCards 的空态纪律）。
 */
export function MessageContent({
  row,
  onConverted,
  /** 已存在可打开的材料包时点「打开」 */
  onOpenPack,
  onSubmittedToSms,
  onArchive,
  returnedFiling,
}: {
  row: MessageContentRow
  /** 转成材料包后回调；不传则不给「转材料包」按钮（调用方自己决定跳转） */
  onConverted?: (packId: number) => void
  onOpenPack?: (packId: number) => void
  /**
   * 提交短信流程成功后的回调（可选，纯通知）。
   *
   * 与 `onConverted` 不同，**不传也照常给按钮**：提交的结果（新建/已提交过）
   * 完全由按钮自己的 toast 传达，回调只是给外层补动作（关抽屉、打点之类）。
   */
  onSubmittedToSms?: () => void
  /**
   * 复制到本地归档文件夹成功后的回调（可选，纯通知）。
   *
   * 与 `onSubmittedToSms` 同口径：**不传也照常给按钮**。归档结果（新建的文件夹名 /
   * 已经归档过）由按钮自己的 toast 传达，回调只是给外层补动作。
   */
  onArchive?: () => void
  /**
   * 这条消息的回传件台账（可选）。
   *
   * 只在抽屉里由 MessageDrawer 传入（它按当前消息单取一条）。首页的就地展开不传：
   * 那边是「顺手看一眼」的快速通道，为它再挂一条台账查询不划算；卷宗落盘这种动作
   * 仍从收件箱抽屉里发起，结果也在同一处看得见。
   */
  returnedFiling?: ReturnedFiling
}) {
  const detail = useQuery({
    queryKey: ['inbox-detail', row.id],
    queryFn: () => getInboxMessage(row.id),
    // 详情含正文，一条消息入库后正文不会变；转换只改 converted_message_id，
    // 由列表失效负责，详情不必反复重拉
    staleTime: 5 * 60_000,
  })
  const preview = useAttachmentPreview()

  // 附件预览直接占据侧栏内容区（不再弹居中 Dialog）：同层不再同时显示正文/操作按钮，
  // 外层 h-full min-h-0 把高度约束交给侧栏，预览内部 viewer 自己滚动。
  if (preview.target) {
    return (
      <div className="h-full min-h-0 min-w-0 overflow-hidden">
        <AttachmentPreview target={preview.target} onClose={preview.close} onSwitch={preview.select} />
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {detail.isLoading && (
        <p className="py-4 text-center text-small text-muted-foreground">正在载入正文…</p>
      )}
      {detail.isError && (
        <ErrorBlock error={detail.error} fallback={errMessage(detail.error, '正文加载失败')} />
      )}
      {detail.data && <MessageBody detail={detail.data} onPreview={preview.open} />}

      {/* 邮件才做合同匹配：一张网/短信是法院送达，与「我方在办项目」没有对应关系；
          材料包本身就是项目的产物，反向匹配没有意义。 */}
      {row.source_type === 'imap' && detail.data && <ContractMatchPanel messageId={detail.data.id} />}

      <MessageActions
        row={row}
        onConverted={onConverted}
        onOpenPack={onOpenPack}
        onSubmittedToSms={onSubmittedToSms}
        onArchive={onArchive}
        returnedFiling={returnedFiling}
      />
    </div>
  )
}

/** 正文 + 附件清单（把详情查询的结果渲染成可读内容） */
function MessageBody({
  detail,
  onPreview,
}: {
  detail: InboxDetail
  onPreview: ReturnType<typeof useAttachmentPreview>['open']
}) {
  const hasText = Boolean(detail.body_text?.trim())
  const hasHtml = Boolean(detail.body_html?.trim())
  const attachments = detail.attachments ?? []
  const open = useAttachmentOpener(detail.id)

  return (
    <div className="space-y-3">
      {attachments.length > 0 && (
        <section>
          <h3 className="mb-1.5 text-meta font-semibold text-muted-foreground">附件</h3>
          <ul className="space-y-1">
            {attachments.map((att, index) => (
              <li
                key={att.part_index}
                className="flex items-center gap-2 rounded-card border border-border bg-secondary/30 px-2 py-1.5"
              >
                {/* 左侧小样：与行内附件条同源（服务端渲染的首页缩略图） */}
                <AttachmentThumb messageId={detail.id} attachment={att} className="h-9 w-7" />
                <button
                  type="button"
                  onClick={() => onPreview({ messageId: detail.id, subject: detail.subject, attachments, index })}
                  className="min-w-0 flex-1 text-left"
                  title={`预览 ${attachmentDisplayName(att)}`}
                >
                  <span className="block truncate text-small">{attachmentDisplayName(att)}</span>
                  <span className="block text-micro text-muted-foreground">
                    {attachmentMetaLabel(att)}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => onPreview({ messageId: detail.id, subject: detail.subject, attachments, index })}
                  className="flex h-6 w-6 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:h-11 pointer-coarse:w-11"
                  aria-label="预览附件"
                  title="预览（应用内）"
                >
                  <Eye className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => void open.run(att.part_index, 'preview')}
                  disabled={open.pending?.partIndex === att.part_index}
                  className="flex h-6 w-6 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50 pointer-coarse:h-11 pointer-coarse:w-11"
                  aria-label="在新窗口打开附件"
                  title="新窗口打开（可打印/批注）"
                >
                  {open.pending?.partIndex === att.part_index && open.pending.kind === 'preview' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ExternalLink className="h-3.5 w-3.5" />
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => void open.run(att.part_index, 'download')}
                  disabled={open.pending?.partIndex === att.part_index}
                  className="flex h-6 w-6 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50 pointer-coarse:h-11 pointer-coarse:w-11"
                  aria-label="下载附件"
                  title="下载"
                >
                  {open.pending?.partIndex === att.part_index && open.pending.kind === 'download' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="h-3.5 w-3.5" />
                  )}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {hasText ? (
        <section>
          <h3 className="mb-1.5 text-meta font-semibold text-muted-foreground">正文</h3>
          {/* 纯文本原样展示：法院送达正文里常有空格对齐的表格，富文本渲染会把它搅碎 */}
          <pre className="max-h-[280px] overflow-y-auto rounded-card border border-border bg-secondary/20 p-3 text-small leading-relaxed whitespace-pre-wrap break-words font-sans text-foreground/90">
            {detail.body_text}
          </pre>
        </section>
      ) : hasHtml ? (
        /* 只有 HTML、没有 text/plain 的邮件（银行到账通知、Outlook 导出件等）
           以前这里两不沾——hasText 为假、hasHtml 分支又只判「都没有」，
           结果正文渲染成一片空白。现在只要 HTML 非空就渲染它。 */
        <section>
          <h3 className="mb-1.5 text-meta font-semibold text-muted-foreground">正文</h3>
          <MailHtmlBody html={detail.body_html} />
        </section>
      ) : (
        <p className="py-4 text-center text-small text-muted-foreground">这条消息没有正文内容</p>
      )}
    </div>
  )
}
