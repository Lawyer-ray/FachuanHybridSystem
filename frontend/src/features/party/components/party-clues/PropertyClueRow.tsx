/**
 * 一条财产线索的展示行：类型徽章 + 内容摘要（长文折叠）+ 附件 + 更新时间 + 行内操作。
 *
 * 纯展示：取数、上传、删除都在 `PropertyCluesPanel`（每行各建一个 `useMutation`
 * 就是每行一个 query client 订阅，几十条线索时白白重渲染）。
 */

import { useRef, useState, type ReactNode } from 'react'
import { Paperclip } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { friendlyTime } from '@/lib/format'
import { cn } from '@/lib/utils'

import type { PropertyClue, PropertyClueAttachment } from '../../types'
import { clueTypeLabel, clueTypeTone } from './property-clue-types'

/** 折起来的门槛：线索内容常是整段银行流水说明，三行 + 120 字之外就该收 */
const COLLAPSE_CHARS = 120

export function PropertyClueRow({
  clue,
  uploading,
  onEdit,
  onDelete,
  onUpload,
  onDeleteAttachment,
}: {
  clue: PropertyClue
  /** 本行有附件在传：禁用选择文件与其它行内动作，避免重复提交 */
  uploading: boolean
  onEdit: () => void
  onDelete: () => void
  onUpload: (file: File) => void
  onDeleteAttachment: (attachment: PropertyClueAttachment) => void
}) {
  const fileRef = useRef<HTMLInputElement | null>(null)
  const [expanded, setExpanded] = useState(false)
  const text = clue.content.trim()
  const collapsible = text.length > COLLAPSE_CHARS || text.split('\n').length > 3

  return (
    <li className="px-4 py-2.5">
      <div className="flex items-start gap-2">
        <StatusBadge tone={clueTypeTone(clue.clue_type)} className="mt-[1px]">
          {clueTypeLabel(clue)}
        </StatusBadge>

        <div className="min-w-0 flex-1">
          {text ? (
            <div className="text-[12.5px] leading-[1.7] text-foreground">
              <p className={cn('break-words whitespace-pre-wrap', !expanded && 'line-clamp-3')}>{text}</p>
              {collapsible ? (
                <button
                  type="button"
                  className="mt-0.5 cursor-pointer text-[11px] text-muted-foreground underline underline-offset-2 hover:text-foreground"
                  onClick={() => setExpanded((prev) => !prev)}
                >
                  {expanded ? '收起' : '展开'}
                </button>
              ) : null}
            </div>
          ) : (
            <p className="text-[12px] text-muted-foreground">未填写内容</p>
          )}

          {clue.attachments.length > 0 ? (
            <ul className="mt-1.5 flex flex-col gap-0.5">
              {clue.attachments.map((attachment) => (
                <li key={attachment.id} className="flex items-center gap-1.5 text-[11.5px]">
                  <Paperclip className="size-3 flex-none text-muted-foreground" />
                  {/* file_path 是库内相对路径，拼 URL 会 404：只有 media_url 能点开 */}
                  {attachment.media_url ? (
                    <a
                      href={attachment.media_url}
                      target="_blank"
                      rel="noreferrer"
                      title={attachment.file_name}
                      className="min-w-0 truncate text-secondary-foreground underline underline-offset-2 hover:text-foreground"
                    >
                      {attachment.file_name}
                    </a>
                  ) : (
                    <span className="min-w-0 truncate text-secondary-foreground" title={attachment.file_name}>
                      {attachment.file_name}
                    </span>
                  )}
                  <button
                    type="button"
                    disabled={uploading}
                    className="flex-none cursor-pointer text-[11px] text-muted-foreground hover:text-destructive disabled:cursor-not-allowed disabled:opacity-50"
                    onClick={() => onDeleteAttachment(attachment)}
                  >
                    删除
                  </button>
                </li>
              ))}
            </ul>
          ) : null}

          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
            <span className="tabular-nums">
              更新于 {friendlyTime(clue.updated_at, { fallback: clue.updated_at })}
            </span>
            <span className="tabular-nums">{clue.attachments.length} 个附件</span>
            <span className="flex-1" />
            <RowAction onClick={onEdit} disabled={uploading}>
              编辑
            </RowAction>
            <RowAction onClick={() => fileRef.current?.click()} disabled={uploading}>
              {uploading ? '上传中…' : '传附件'}
            </RowAction>
            <RowAction tone="danger" onClick={onDelete} disabled={uploading}>
              删除
            </RowAction>
          </div>
        </div>
      </div>

      {/* accept 不设限：线索附件可能是截图、PDF、Excel，甚至律师自己拍的视频 */}
      <input
        ref={fileRef}
        type="file"
        aria-label="选择财产线索附件"
        className="hidden"
        disabled={uploading}
        onChange={(e) => {
          const file = e.target.files?.[0]
          // 清空 value：选同一个文件再传一次也要能触发 change
          e.target.value = ''
          if (file) onUpload(file)
        }}
      />
    </li>
  )
}

/** 行内动作：11px 文字链（列表很密，不适合塞 4 个按钮盒） */
function RowAction({
  children,
  onClick,
  disabled,
  tone = 'default',
}: {
  children: ReactNode
  onClick: () => void
  disabled?: boolean
  tone?: 'default' | 'danger'
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'cursor-pointer underline-offset-2 hover:underline disabled:cursor-not-allowed disabled:opacity-50',
        tone === 'danger' ? 'hover:text-destructive' : 'hover:text-foreground',
      )}
    >
      {children}
    </button>
  )
}
