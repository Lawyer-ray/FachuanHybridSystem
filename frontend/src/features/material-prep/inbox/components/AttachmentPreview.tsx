import { useCallback, useEffect, useState } from 'react'
import { ChevronLeft, ChevronRight, Download, Loader2, ZoomIn, ZoomOut } from 'lucide-react'

import { cn } from '@/lib/utils'
import {
  attachmentDisplayName,
  attachmentKind,
  attachmentMetaLabel,
  attachmentPagesLabel,
  attachmentSizeLabel,
} from '../domain'
import { useAttachmentOpener } from '../hooks/use-attachment-opener'
import type { AttachmentPreviewTarget } from '../hooks/use-attachment-preview'
import type { InboxAttachment } from '../types'
import { AttachmentThumb } from './AttachmentPeek'
import { AttachmentViewer } from './AttachmentViewer'

const ZOOM_STEPS = [1, 1.5, 2] as const

/**
 * 附件预览（应用内，不跳页；侧栏内容区的内联视图）。
 *
 * 与「换票 + `window.open`」那条老路径的分工：这里服务**分诊**——一条条快速看
 * 过去，判断哪条要进材料预处理；真要精读/批注仍进材料预处理阅读器（那里的
 * 页面组件带 OCR、框选、切分）。所以本弹窗刻意只做四件事：看、翻页、缩放、下载。
 *
 * 预览不再走居中弹窗：消息详情里通过 `embedded` 嵌在内容流的卡片中（外层给定
 * 明确高度，查看器内部自己滚动）。embedded 时不重复渲染标题栏与左侧附件栏，
 * 只保留 sr-only 文件名、右上角浮层关闭按钮与底部翻页/缩放工具条（下载与多附件
 * 切换统一在上方附件清单里）；列表行/卡片墙的独立调用方保持原样。
 *
 * 三条不许违反的约束：
 * 1. **不标已读**。打开预览不等于「我看过这条消息了」——收件箱的未读是按消息
 *    算的，只看附件就把 185 条未读刷没，用户会以为消息在消失。
 * 2. **不触发拆解/OCR**。这里只画页，任何 pipeline 副作用都不该由「看一眼」引发。
 * 3. **不预取**。缩略图只加载当前消息的附件，且只在弹窗打开时加载。
 */
export function AttachmentPreview({
  target,
  onClose,
  onSwitch,
  embedded = false,
}: {
  target: AttachmentPreviewTarget
  onClose: () => void
  /** 切到第 index 份附件（多附件时的左侧栏 / 左右方向键） */
  onSwitch: (index: number) => void
  /** 嵌在消息详情内容流里：外框/高度由外层卡片给，头部不再重复主题行 */
  embedded?: boolean
}) {
  const attachment = target.attachments[target.index]
  const [page, setPage] = useState(1)
  const [numPages, setNumPages] = useState(0)
  const [zoomStep, setZoomStep] = useState(0)
  const opener = useAttachmentOpener(target.messageId)

  const isPdf = attachment ? attachmentKind(attachment) === 'pdf' : false
  const pageable = isPdf && numPages > 1
  const switchable = target.attachments.length > 1

  // 换附件 = 换文档：页码与总页数必须归零，否则会停在上一份的页码上空白一片
  useEffect(() => {
    setPage(1)
    setNumPages(0)
    setZoomStep(0)
  }, [target.index, target.messageId])

  const goPage = useCallback(
    (delta: number) => {
      setPage((current) => {
        const next = current + delta
        if (numPages > 0) return Math.min(Math.max(1, next), numPages)
        return Math.max(1, next)
      })
    },
    [numPages],
  )

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      // Esc 关闭预览（原先由 Radix Dialog 提供；改成内联 section 后自己保留这条键盘语义）
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      // 左右键的语义按当前能力走：能翻页就翻页，否则（单页 / 图片）切附件
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        const delta = event.key === 'ArrowRight' ? 1 : -1
        if (pageable) {
          event.preventDefault()
          goPage(delta)
        } else if (switchable) {
          event.preventDefault()
          const next = target.index + delta
          if (next >= 0 && next < target.attachments.length) onSwitch(next)
        }
      }
    },
    [pageable, switchable, goPage, target.index, target.attachments.length, onSwitch, onClose],
  )

  return (
    <section
      aria-label="附件预览"
      className={cn(
        'flex h-full min-h-0 w-full min-w-0 flex-col gap-0 overflow-hidden',
        embedded && 'relative bg-card',
      )}
      onKeyDown={onKeyDown}
    >
      {embedded ? (
        <>
          <h2 className="sr-only">{attachment ? attachmentDisplayName(attachment) : '附件'}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭预览"
            title="关闭预览"
            className="absolute right-2 top-2 z-10 flex h-7 w-7 items-center justify-center rounded-ctl border border-border bg-card/90 text-muted-foreground shadow-sm transition-colors hover:bg-secondary hover:text-foreground"
          >
            <span className="text-lead leading-none">×</span>
          </button>
        </>
      ) : (
        <PreviewHeader
          subject={target.subject}
          attachment={attachment}
          onDownload={() => attachment && void opener.download(attachment.part_index)}
          downloading={opener.pending !== null}
          onClose={onClose}
        />
      )}

      <div className="flex min-h-0 flex-1">
        {!embedded && switchable && (
          <PreviewRail
            messageId={target.messageId}
            attachments={target.attachments}
            activeIndex={target.index}
            onSelect={onSwitch}
          />
        )}
        <div className="min-h-0 min-w-0 flex-1 overflow-auto">
          {attachment && (
            <AttachmentViewer
              messageId={target.messageId}
              attachment={attachment}
              page={page}
              zoom={ZOOM_STEPS[zoomStep]}
              onDocLoaded={setNumPages}
            />
          )}
        </div>
      </div>

      <footer className="flex flex-none items-center gap-3 border-t border-border px-4 py-2 max-[480px]:gap-1 max-[480px]:px-2">
        <div className="flex items-center gap-1">
          <IconButton label="上一页" disabled={!pageable || page <= 1} onClick={() => goPage(-1)}>
            <ChevronLeft className="h-4 w-4" />
          </IconButton>
          <span className="min-w-[68px] text-center text-meta tabular-nums text-muted-foreground max-[480px]:min-w-[48px]">
            {pageable ? `${page} / ${numPages}` : isPdf ? (numPages > 0 ? `共 ${numPages} 页` : '') : ''}
          </span>
          <IconButton label="下一页" disabled={!pageable || page >= numPages} onClick={() => goPage(1)}>
            <ChevronRight className="h-4 w-4" />
          </IconButton>
        </div>

        <div className="ml-auto flex items-center gap-1">
          <IconButton label="缩小" disabled={zoomStep === 0} onClick={() => setZoomStep((s) => Math.max(0, s - 1))}>
            <ZoomOut className="h-4 w-4" />
          </IconButton>
          <span className="text-meta tabular-nums text-muted-foreground">{Math.round((ZOOM_STEPS[zoomStep] ?? 1) * 100)}%</span>
          <IconButton
            label="放大"
            disabled={zoomStep >= ZOOM_STEPS.length - 1}
            onClick={() => setZoomStep((s) => Math.min(ZOOM_STEPS.length - 1, s + 1))}
          >
            <ZoomIn className="h-4 w-4" />
          </IconButton>
        </div>
      </footer>
    </section>
  )
}

/** 头部：消息主题（小字，用来定位「这是哪一条」）+ 附件名 + 体积/页数 */
function PreviewHeader({
  subject,
  attachment,
  downloading,
  onDownload,
  onClose,
}: {
  subject: string
  attachment: InboxAttachment | undefined
  downloading: boolean
  onDownload: () => void
  onClose: () => void
}) {
  const name = attachment ? attachmentDisplayName(attachment) : '附件'
  const pages = attachment ? attachmentPagesLabel(attachment) : ''
  const meta = [attachment ? attachmentSizeLabel(attachment) : '', pages].filter(Boolean).join(' · ')

  return (
    <header className="flex flex-none items-start gap-3 border-b border-border px-4 py-3">
      <div className="min-w-0 flex-1">
        {subject && (
          <p className="truncate text-meta text-muted-foreground" title={subject}>
            {subject}
          </p>
        )}
        <h2 className="truncate text-body font-semibold leading-snug" title={name}>
          {name}
        </h2>
        {meta && <p className="mt-0.5 text-meta text-muted-foreground">{meta}</p>}
      </div>

      <button
        type="button"
        onClick={onDownload}
        disabled={!attachment || downloading}
        className="flex h-7 flex-none items-center gap-1.5 rounded-ctl border border-border px-2.5 text-small text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
      >
        {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
        下载
      </button>
      <IconButton label="关闭预览" onClick={onClose}>
        <span className="text-lead leading-none">×</span>
      </IconButton>
    </header>
  )
}

/** 左侧附件栏：多附件时用来横向切换（缩略图 + 名字） */
function PreviewRail({
  messageId,
  attachments,
  activeIndex,
  onSelect,
}: {
  messageId: number
  attachments: InboxAttachment[]
  activeIndex: number
  onSelect: (index: number) => void
}) {
  return (
    <aside className="w-[188px] flex-none overflow-y-auto border-r border-border bg-secondary/20 p-2 max-[480px]:w-[112px]">
      <p className="px-1 pb-1.5 text-micro font-semibold text-muted-foreground">{attachments.length} 个附件</p>
      <ul className="space-y-1">
        {attachments.map((att, index) => (
          <li key={att.part_index}>
            <button
              type="button"
              onClick={() => onSelect(index)}
              aria-current={index === activeIndex}
              className={cn(
                'flex w-full items-center gap-2 rounded-ctl border p-1.5 text-left transition-colors',
                index === activeIndex
                  ? 'border-foreground/25 bg-card'
                  : 'border-transparent hover:border-border hover:bg-card/70',
              )}
            >
              <AttachmentThumb messageId={messageId} attachment={att} width={160} className="h-10 w-8" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-meta leading-tight" title={attachmentDisplayName(att)}>
                  {attachmentDisplayName(att)}
                </span>
                <span className="text-micro text-muted-foreground">
                  {attachmentMetaLabel(att)}
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </aside>
  )
}

function IconButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string
  disabled?: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className="flex h-6 w-6 items-center justify-center rounded-ctl text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
    >
      {children}
    </button>
  )
}
