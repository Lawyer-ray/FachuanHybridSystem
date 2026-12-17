import type { MouseEvent } from 'react'
import { ExternalLink, MapPin, TriangleAlert, UserRound } from 'lucide-react'
import { toast } from 'sonner'

import { DOC_TYPE_LABELS, EXTRACTION_METHOD_LABELS } from '../constants'
import { formatContacts } from '../domain'
import type { RecognitionInfo, TaskOut } from '../types'
import { hasTicket, stripTicket, withDownloadTicket } from '@/lib/download-ticket'
import { safeHttpUrl } from '@/lib/url'
import { cn } from '@/lib/utils'

interface Props {
  task: TaskOut
  recognition: RecognitionInfo
  /**
   * 已换好票据的预览 URL。由 RecognizeDialog 统一签发（见 D-P2-4），
   * 避免同一 file_url 被两个组件各换一张一次性票据（后换的那张永远用不上）。
   */
  previewUrl: string
}

const DOC_TYPE_STYLES: Record<string, string> = {
  summons: 'border-status-blue/40 bg-status-blue-bg text-status-blue',
  execution: 'border-status-purple/40 bg-status-purple-bg text-status-purple',
}

/** 识别结果摘要卡：类型/案号/置信度/引擎 + 联系人/地址 + 文书预览。 */
export function RecognitionSummary({ task, recognition, previewUrl }: Props) {
  const contactsText = formatContacts(task.contacts ?? [])
  const fileUrl = previewUrl
  // previewUrl 里的下载票据是一次性的：左侧 iframe/img 先兑现后，复用同一 URL 打开
  // 必 403（换票失败时它也可能根本没带票）。点击时按原路径现换一张新票再开新窗口，
  // 换票仍失败就提示而不是开一个 403 空白页。
  const openFile = async (e: MouseEvent<HTMLAnchorElement>) => {
    e.preventDefault()
    const base = safeHttpUrl(stripTicket(previewUrl))
    if (!base) return
    const signed = await withDownloadTicket(base)
    if (!hasTicket(signed)) {
      toast.error('文书打开失败，请刷新后重试')
      return
    }
    window.open(signed, '_blank', 'noopener,noreferrer')
  }
  const methodLabel = recognition.extraction_method
    ? EXTRACTION_METHOD_LABELS[recognition.extraction_method] ?? recognition.extraction_method
    : null

  return (
    <div className="dr-stagger flex animate-in fade-in slide-in-from-top-1 duration-300 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1.5 text-small">
        <span
          className={cn(
            'rounded-ctl border px-2 py-[3px] font-semibold',
            DOC_TYPE_STYLES[recognition.document_type ?? ''] ?? 'border-border bg-secondary',
          )}
        >
          {DOC_TYPE_LABELS[recognition.document_type ?? ''] ?? '文书'}
        </span>
        {recognition.case_number && (
          <span className="rounded-ctl bg-secondary/60 px-2 py-[3px] font-medium tabular-nums">
            {recognition.case_number}
          </span>
        )}
        {recognition.confidence != null && (
          <span className="tabular-nums text-muted-foreground">
            置信度 {Math.round(recognition.confidence * 100)}%
          </span>
        )}
        <span className="text-muted-foreground">
          {recognition.llm_model ?? '关键词+规则'}
          {methodLabel ? ` · ${methodLabel}` : ''}
        </span>
        {recognition.degraded && (
          <span className="inline-flex items-center gap-1 rounded-ctl border border-status-yellow/50 bg-status-yellow-bg px-1.5 py-[2px] text-micro font-semibold text-status-yellow-fg">
            <TriangleAlert className="h-3 w-3" />
            降级识别·建议核对
          </span>
        )}
        {fileUrl && (
          <a
            href={safeHttpUrl(fileUrl)}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(e) => void openFile(e)}
            className="ml-auto inline-flex items-center gap-1 rounded-ctl border border-border px-2 py-[3px] text-meta text-muted-foreground transition-colors hover:border-ring/40 hover:text-foreground"
          >
            <ExternalLink className="h-3 w-3" />
            查看文书
          </a>
        )}
      </div>

      {(contactsText || task.address) && (
        <div className="flex animate-in fade-in slide-in-from-bottom-1 delay-150 duration-300 flex-col gap-1 rounded-card border border-border bg-secondary/40 px-3 py-2 text-small">
          {contactsText && (
            <div className="flex items-center gap-1.5">
              <UserRound className="h-3.5 w-3.5 flex-none text-muted-foreground" />
              <span className="min-w-0 truncate">{contactsText}</span>
            </div>
          )}
          {task.address && (
            <div className="flex items-center gap-1.5">
              <MapPin className="h-3.5 w-3.5 flex-none text-muted-foreground" />
              <span className="min-w-0 truncate">{task.address}</span>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
