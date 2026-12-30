import { useState } from 'react'
import { Archive, ArrowRight, CheckCircle2, ChevronDown, FolderInput, Loader2, PackagePlus, Send, TriangleAlert } from 'lucide-react'
import { toast } from 'sonner'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'
import { errMessage } from '@/lib/errors'
import { useArchiveMessage, useConvertToPack, useFileToCase, useSubmitToSms } from '../hooks/use-inbox'
import {
  canArchive,
  canConvert,
  isPackSource,
  packIdOf,
  reviewPromptOf,
  type MessageContentRow,
  type ReturnedFiling,
} from '../types'
import { ConfirmCasePanel } from './ConfirmCaseDialog'

const PRIMARY_BUTTON =
  'flex h-[28px] items-center gap-1.5 rounded-ctl bg-foreground px-2.5 text-small font-semibold text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45'
const SECONDARY_BUTTON =
  'flex h-[28px] items-center gap-1.5 rounded-ctl bg-secondary px-2.5 text-small font-semibold text-foreground transition-colors hover:bg-secondary/70 disabled:cursor-not-allowed disabled:opacity-45'
const MENU_ITEM = 'w-full flex-col items-start gap-0.5 whitespace-normal py-2 text-left'

/**
 * 收件箱消息底部动作区（正文、附件之后）。
 *
 * ## 为什么把三个「文件夹」动作收进一个菜单
 *
 * 旧版对 IMAP 邮件同时平铺「转材料包并打开 / 归位到案件文件夹 / 指定案件并归位 /
 * 归档到文件夹」四个按钮：后三个的区别全在内部实现上（拆分扫描件写案件卷宗 /
 * 认不出案件时人工选案 / 按日期-事由复制到本地根目录），按钮文字既没说清对象、
 * 也没说清结果，律师只能靠猜。「归位」更是只有读过代码才知道指什么。
 *
 * 现在：
 * - 常驻动作只留「转材料包并打开」这类一句话能看懂的主操作；
 * - 两个「放文件夹」动作收进「存到文件夹」菜单，每项带**一句人话解释**（给谁用、
 *   放到哪、是否需要后台处理）；
 * - 回传件已有结论时直接摆状态：待选案件给琥珀色提示 +「选案件并存入卷宗」按钮，
 *   已存入给绿色提示。不再同时给「归位到案件文件夹」和「指定案件并归位」两个按钮
 *   （前者重跑也解决不了「认不出案件」，两者并列只会让人以为要做两次）。
 */
export function MessageActions({
  row,
  onConverted,
  onOpenPack,
  onSubmittedToSms,
  onArchive,
  returnedFiling,
}: {
  row: MessageContentRow
  /** 转成材料包后回调；不传则不给「转材料包并打开」按钮（调用方自己决定跳转） */
  onConverted?: (packId: number) => void
  /** 已存在可打开的材料包时点「打开」 */
  onOpenPack?: (packId: number) => void
  /** 提交短信流程成功后的回调（可选，纯通知） */
  onSubmittedToSms?: () => void
  /** 复制到本地归档文件夹成功后的回调（可选，纯通知） */
  onArchive?: () => void
  /** 这条消息的回传件台账（只在收件箱抽屉里传入） */
  returnedFiling?: ReturnedFiling
}) {
  const convert = useConvertToPack()
  const fileToCase = useFileToCase()
  const submitToSms = useSubmitToSms()
  const archive = useArchiveMessage()
  const packId = packIdOf(row)
  const packSource = isPackSource(row)
  // 只认属于这条消息的台账：抽屉换消息时组件不重挂，传错条目会把别人的案件名/状态
  // 贴到当前这封邮件上，界面上完全看不出来。
  const filing = returnedFiling?.inbox_message_id === row.id ? returnedFiling : undefined
  // 用台账 id 而不是布尔记「选择面板给哪条台账展开」：抽屉里换一条消息时组件不重挂，
  // 布尔值会把上一封邮件的面板带到新消息上；比对 id 自然就收起了。
  const [confirmFilingId, setConfirmFilingId] = useState<number | null>(null)
  const confirmTarget =
    filing?.status === 'needs_confirm' && filing.id === confirmFilingId ? filing : undefined

  const busy = fileToCase.isPending || archive.isPending
  const showPendingText = fileToCase.isPending
    ? '正在拆分并存入案件卷宗…'
    : archive.isPending
      ? '正在复制到本地归档文件夹…'
      : ''

  // 已经认出目标并存入（或已进待选案件队列）时，不再给「拆分并存入案件卷宗」重跑项：
  // 待选案件重跑一次 OCR 仍然认不出，已存入则命中幂等，只会让人误以为没成功。
  const canFileToCase = canArchive(row) && (!filing || filing.status === 'failed')

  const hasMenu = canFileToCase || canArchive(row)
  const hasPrimary =
    (packId != null && onOpenPack != null) ||
    (canConvert(row) && onConverted != null) ||
    (row.source_type === 'court' && row.has_attachments)
  const isEmpty = !hasPrimary && !hasMenu && filing == null

  return (
    <div className="space-y-2 border-t border-border/60 pt-2.5">
      {/* 回传件状态：认不出目标要当场说清楚，并给唯一出口；已存入只做确认，不再给按钮。
          不按 canArchive 门控：台账是历史事实，即便来源类型以后变了也要能看见结论。 */}
      {filing?.status === 'needs_confirm' && (
        <div className="flex flex-wrap items-center gap-2 rounded-card border border-status-yellow/40 bg-status-yellow-bg px-2.5 py-2">
          <TriangleAlert className="size-3.5 flex-none text-status-yellow-fg" aria-hidden />
          <p className="min-w-0 flex-1 text-meta leading-relaxed text-status-yellow-fg">
            {reviewPromptOf(filing)}
          </p>
          <button
            type="button"
            onClick={() => setConfirmFilingId(filing.id)}
            aria-expanded={confirmTarget != null}
            aria-controls={confirmTarget ? 'inbox-confirm-case-panel' : undefined}
            className={PRIMARY_BUTTON}
          >
            <FolderInput className="h-3 w-3" aria-hidden />
            选案件并存入卷宗
          </button>
        </div>
      )}
      {filing?.status === 'filed' && (
        <p className="flex items-start gap-1.5 rounded-card border border-status-green/30 bg-status-green-bg px-2.5 py-1.5 text-meta leading-relaxed text-status-green-fg">
          <CheckCircle2 className="mt-0.5 size-3 flex-none" aria-hidden />
          <span>已存入{filing.case_name ? `《${filing.case_name}》` : ''}卷宗</span>
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {packId != null && onOpenPack && (
          <button type="button" onClick={() => onOpenPack(packId)} className={PRIMARY_BUTTON}>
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
            className={PRIMARY_BUTTON}
          >
            {convert.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <PackagePlus className="h-3 w-3" />}
            转材料包并打开
          </button>
        )}
        {/* 一张网送达 → 法院短信流程：与「转材料包」并列的第二条去处。
            只在有附件时给：短信流程要靠附件做文书识别，没附件进去只会建一条空记录。 */}
        {row.source_type === 'court' && row.has_attachments && (
          <button
            type="button"
            onClick={() => submitToSms.mutate(row.id, { onSuccess: () => onSubmittedToSms?.() })}
            disabled={submitToSms.isPending}
            className={SECONDARY_BUTTON}
          >
            {submitToSms.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Send className="h-3 w-3" />}
            提交短信流程
          </button>
        )}

        {/* 两个「放文件夹」动作：菜单项带说明，区分「案件卷宗」与「本地归档文件夹」 */}
        {hasMenu && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                disabled={busy}
                title="拆分存入案件卷宗 / 复制到本地归档文件夹"
                className={cn(SECONDARY_BUTTON, 'gap-1')}
              >
                {busy && <Loader2 className="h-3 w-3 animate-spin" aria-hidden />}
                存到文件夹
                <ChevronDown className="h-3 w-3 text-muted-foreground" aria-hidden />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" sideOffset={6} className="w-[320px]">
              {canFileToCase && (
                <DropdownMenuItem
                  disabled={busy}
                  className={MENU_ITEM}
                  onSelect={() => {
                    fileToCase.mutate(row.id, {
                      onSuccess: () =>
                        toast.success('已开始拆分并存入卷宗，完成后到首页「机器人」里看结果'),
                    })
                  }}
                >
                  <span className="flex items-center gap-1.5 text-small font-medium">
                    <FolderInput className="size-3.5" aria-hidden />
                    拆分并存入案件卷宗
                  </span>
                  <span className="pl-5 text-micro leading-snug text-muted-foreground">
                    客户盖章寄回的扫描件：自动拆成单份、认出案件，写进该案卷宗（后台执行）
                  </span>
                </DropdownMenuItem>
              )}
              {canArchive(row) && (
                <DropdownMenuItem
                  disabled={busy}
                  className={MENU_ITEM}
                  onSelect={() => archive.mutate(row.id, { onSuccess: () => onArchive?.() })}
                >
                  <span className="flex items-center gap-1.5 text-small font-medium">
                    <Archive className="size-3.5" aria-hidden />
                    复制到本地归档文件夹
                  </span>
                  <span className="pl-5 text-micro leading-snug text-muted-foreground">
                    按邮件内容新建「日期-事由」文件夹，把附件复制到邮箱设置的归档根目录
                  </span>
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}

        {isEmpty && (
          <p className="text-meta text-muted-foreground">
            {row.source_type === 'court' ? '这是一条法院通知，无附件。' : '这条消息没有附件，无可拆分材料。'}
          </p>
        )}
      </div>

      {showPendingText && <p className="text-meta text-muted-foreground">{showPendingText}</p>}

      {confirmTarget && (
        <ConfirmCasePanel
          id="inbox-confirm-case-panel"
          filing={confirmTarget}
          onClose={() => setConfirmFilingId(null)}
        />
      )}
    </div>
  )
}
