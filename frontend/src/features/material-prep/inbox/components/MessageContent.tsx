import { useState } from 'react'
import { Download, Eye, FolderInput, Loader2, PackagePlus, ArrowRight, ExternalLink, Send } from 'lucide-react'
import { toast } from 'sonner'
import { useQuery } from '@tanstack/react-query'

import { ErrorBlock } from '@/components/shared/AsyncState'
import { errMessage } from '@/lib/errors'
import { getInboxMessage } from '../api'
import { attachmentDisplayName, attachmentMetaLabel } from '../domain'
import { useArchiveMessage, useConvertToPack, useFileToCase, useSubmitToSms } from '../hooks/use-inbox'
import { useAttachmentOpener } from '../hooks/use-attachment-opener'
import { useAttachmentPreview } from '../hooks/use-attachment-preview'
import {
  canArchive,
  canConvert,
  isPackSource,
  packIdOf,
  type InboxDetail,
  type PackJudgement,
  type ReturnedFiling,
} from '../types'
import { AttachmentThumb } from './AttachmentPeek'
import { AttachmentPreview } from './AttachmentPreview'
import { ConfirmCaseDialog } from './ConfirmCaseDialog'
import { ContractMatchPanel } from './ContractMatchPanel'
import { MailHtmlBody } from './MailHtmlBody'

/**
 * 内容组件需要的行形状：判定三件套的字段 + 详情查询用的 id。
 *
 * 不收完整 InboxRow —— 首页收件箱卡拿到的是 Pick 投影，硬要求完整行
 * 就会逼调用方写 `as` 假行（当初就是那么干的），假行一多，转包/下载判定
 * 就会因漏字段而静默出错。
 */
export type MessageContentRow = PackJudgement & {
  is_read?: boolean
}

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
   * 若把按钮判存挂在回调上，首页就地展开与抽屉两处调用方（都不传）就永远看不到它。
   */
  onSubmittedToSms?: () => void
  /**
   * 归档到文件夹成功后的回调（可选，纯通知）。
   *
   * 与 `onSubmittedToSms` 同口径：**不传也照常给按钮**。归档结果（新建的文件夹名 /
   * 已经归档过）由按钮自己的 toast 传达，回调只是给外层补动作——收件箱抽屉与
   * 首页就地展开这两处调用方都不传，按钮判存挂在回调上就永远看不到它。
   */
  onArchive?: () => void
  /**
   * 这条消息的回传件归位台账（可选）。
   *
   * 只在抽屉里由 MessageDrawer 传入（它按当前消息单取一条）。首页的就地展开不传：
   * 那边是「顺手看一眼」的快速通道，为它再挂一条台账查询不划算；归位这种要落卷宗的动作
   * 仍从收件箱抽屉里发起，结果（归到哪个案子）也在同一处看得见。
   */
  returnedFiling?: ReturnedFiling
}) {
  const convert = useConvertToPack()
  const fileToCase = useFileToCase()
  const submitToSms = useSubmitToSms()
  const archive = useArchiveMessage()
  const packId = packIdOf(row)
  const packSource = isPackSource(row)
  // 用台账 id 而不是布尔记「哪个弹窗开着」：抽屉里换一条消息时组件不重挂，
  // 布尔值会把上一个弹窗带到新消息上；比对 id 自然就关了。
  const [confirmFilingId, setConfirmFilingId] = useState<number | null>(null)
  const confirmTarget =
    returnedFiling?.status === 'needs_confirm' && returnedFiling.id === confirmFilingId ? returnedFiling : undefined

  const detail = useQuery({
    queryKey: ['inbox-detail', row.id],
    queryFn: () => getInboxMessage(row.id),
    // 详情含正文，一条消息入库后正文不会变；转换只改 converted_message_id，
    // 由列表失效负责，详情不必反复重拉
    staleTime: 5 * 60_000,
  })

  return (
    <div className="space-y-3">
      {detail.isLoading && (
        <p className="py-4 text-center text-small text-muted-foreground">正在载入正文…</p>
      )}
      {detail.isError && (
        <ErrorBlock error={detail.error} fallback={errMessage(detail.error, '正文加载失败')} />
      )}
      {detail.data && <MessageBody detail={detail.data} />}

      {/* 邮件才做合同匹配：一张网/短信是法院送达，与「我方在办项目」没有对应关系；
          材料包本身就是项目的产物，反向匹配没有意义。 */}
      {row.source_type === 'imap' && detail.data && <ContractMatchPanel messageId={detail.data.id} />}

      {/* 动作区：材料包 → 打开；可转 → 转材料包；一张网送达 → 提交短信流程；
          邮件 → 归档到文件夹；其余说明为什么没有动作 */}
      <div className="flex items-center gap-2 border-t border-border/60 pt-2.5">
        {packId != null && onOpenPack && (
          <button
            type="button"
            onClick={() => onOpenPack(packId)}
            className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-foreground px-2.5 text-small font-semibold text-background transition-opacity hover:opacity-85"
          >
            {packSource ? '打开材料预处理' : '打开已转的材料包'}
            <ArrowRight className="h-3 w-3" aria-hidden />
          </button>
        )}
        {canConvert(row) && onConverted && (
          <button
            type="button"
            onClick={() => {
              void convert
                .mutateAsync(row.id)
                .then((res) => onConverted(res.pack_id))
                .catch((e) => toast.error(errMessage(e, '转材料包失败')))
            }}
            disabled={convert.isPending}
            className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-foreground px-2.5 text-small font-semibold text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {convert.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <PackagePlus className="h-3 w-3" />}
            转材料包并打开
          </button>
        )}
        {/* 邮件 → 案件文件夹（回传件归位）：扫描件拆单份、认案、落卷宗。
            入队执行（后台要跑整本 OCR + 分段，分钟级），所以这里只说「已开始」。 */}
        {canArchive(row) && (
          <button
            type="button"
            onClick={() => {
              fileToCase.mutate(row.id, {
                onSuccess: () => toast.success('已开始归位：跑完在首页「机器人汇报」里看结果'),
              })
            }}
            disabled={fileToCase.isPending}
            className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-secondary px-2.5 text-small font-semibold text-foreground transition-colors hover:bg-secondary/70 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {fileToCase.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <FolderInput className="h-3 w-3" />}
            归位到案件文件夹
          </button>
        )}
        {/* 认不出案件 → 律师点一个案件重放归位。
            只在台账状态是 needs_confirm 时给：已归位再给按钮会诱导重复写卷宗。 */}
        {returnedFiling?.status === 'needs_confirm' && (
          <button
            type="button"
            onClick={() => setConfirmFilingId(returnedFiling.id)}
            className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-foreground px-2.5 text-small font-semibold text-background transition-opacity hover:opacity-85"
          >
            <FolderInput className="h-3 w-3" aria-hidden />
            指定案件并归位
          </button>
        )}
        {/* 一张网送达 → 法院短信流程：与「转材料包」并列的第二条去处。
            只在有附件时给：短信流程要靠附件做文书识别，没附件进去只会建一条空记录。 */}
        {(row.source_type === 'court_inbox' || row.source_type === 'court') && row.has_attachments && (
          <button
            type="button"
            onClick={() => submitToSms.mutate(row.id, { onSuccess: () => onSubmittedToSms?.() })}
            disabled={submitToSms.isPending}
            className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-secondary px-2.5 text-small font-semibold text-foreground transition-colors hover:bg-secondary/70 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {submitToSms.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Send className="h-3 w-3" />}
            提交短信流程
          </button>
        )}
        {/* 邮件 → 本地文件夹：与「转材料包」并列的第二条去处，但要先在各来源上配好
            归档根目录（否则后端拒绝）。次操作样式：主操作仍是把材料推进流水线。 */}
        {canArchive(row) && (
          <button
            type="button"
            onClick={() => archive.mutate(row.id, { onSuccess: () => onArchive?.() })}
            disabled={archive.isPending}
            className="flex h-[28px] items-center gap-1.5 rounded-ctl bg-secondary px-2.5 text-small font-semibold text-foreground transition-colors hover:bg-secondary/70 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {archive.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <FolderInput className="h-3 w-3" />}
            归档到文件夹
          </button>
        )}
        {packId == null && !canConvert(row) && (
          <p className="text-meta text-muted-foreground">
            {row.source_type === 'court_message' || (row.source_type === 'court' && !row.has_attachments)
              ? '这是一条法院通知，无附件。'
              : '这条消息没有附件，无可拆分材料。'}
          </p>
        )}
      </div>

      {confirmTarget && (
        <ConfirmCaseDialog filing={confirmTarget} onClose={() => setConfirmFilingId(null)} />
      )}
    </div>
  )
}

/** 正文 + 附件清单（把详情查询的结果渲染成可读内容） */
function MessageBody({ detail }: { detail: InboxDetail }) {
  const hasText = Boolean(detail.body_text?.trim())
  const hasHtml = Boolean(detail.body_html?.trim())
  const attachments = detail.attachments ?? []
  const open = useAttachmentOpener(detail.id)
  const preview = useAttachmentPreview()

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
                  onClick={() => preview.open({ messageId: detail.id, subject: detail.subject, attachments, index })}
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
                  onClick={() => preview.open({ messageId: detail.id, subject: detail.subject, attachments, index })}
                  className="flex h-6 w-6 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
                  aria-label="预览附件"
                  title="预览（应用内）"
                >
                  <Eye className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => void open.run(att.part_index, 'preview')}
                  disabled={open.pending?.partIndex === att.part_index}
                  className="flex h-6 w-6 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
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
                  className="flex h-6 w-6 flex-none items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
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

      {preview.target && (
        <AttachmentPreview target={preview.target} onClose={preview.close} onSwitch={preview.select} />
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
