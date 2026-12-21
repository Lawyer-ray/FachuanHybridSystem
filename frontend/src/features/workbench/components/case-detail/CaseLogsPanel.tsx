import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Check, Pencil, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { errMessage } from '@/lib/errors'

import { deleteCaseLog, updateCaseLog } from '../../api'
import type { CaseListItem } from '../../types'
import { CaseLogTimeline } from '../deal-detail/CaseLogTimeline'
import type { TimelineEntry } from '../deal-detail/detail-domain'

/**
 * 案件独立页「日志」面板：时间轴（复用 `CaseLogTimeline`）+ 每条日志的编辑 / 删除。
 *
 * 时间轴组件本身只做纯展示（项目页的案件卡共用）；案件独立页空间大，才把后端已有的
 * `PUT /cases/logs/{id}`、`DELETE /cases/logs/{id}` 两个写口接上，律师在案卷里改错别字
 * 不用再回助手或后台。
 */
export function CaseLogsPanel({
  raw,
  entries,
  onOpenAttachment,
  onChanged,
}: {
  raw: CaseListItem
  entries: TimelineEntry[]
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onChanged: () => void
}) {
  const [editingId, setEditingId] = useState<number | null>(null)
  const [draft, setDraft] = useState('')

  const logs = [...(raw.logs ?? [])].sort((a, b) =>
    (b.created_at || '').localeCompare(a.created_at || ''),
  )
  // timelineEntries 是升序叙事（早 → 晚），而 raw.logs 是倒序；只按 content 对应 id，
  // 避免位置错配。
  const idByContent = new Map<string, number>()
  for (const l of logs) {
    if (l.id != null && l.content && !idByContent.has(l.content)) idByContent.set(l.content, l.id)
  }

  const save = useMutation({
    mutationFn: ({ id, content }: { id: number; content: string }) => updateCaseLog(id, content),
    onSuccess: () => {
      toast.success('日志已更新')
      setEditingId(null)
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '保存日志失败')),
  })
  const del = useMutation({
    mutationFn: (id: number) => deleteCaseLog(id),
    onSuccess: () => {
      toast.success('日志已删除')
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '删除日志失败')),
  })

  if (entries.length === 0) {
    return <CaseLogTimeline entries={entries} onOpenAttachment={onOpenAttachment} />
  }

  return (
    <div className="space-y-2">
      {editingId != null ? (
        <div className="rounded-card border border-border-light bg-secondary/30 p-3">
          <div className="mb-1.5 text-meta text-muted-foreground">编辑日志</div>
          <Textarea
            aria-label="日志内容"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            rows={3}
          />
          <div className="mt-2 flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              disabled={draft.trim().length === 0 || save.isPending}
              onClick={() => save.mutate({ id: editingId, content: draft.trim() })}
            >
              <Check className="size-3.5" aria-hidden />
              保存
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => setEditingId(null)}
              disabled={save.isPending}
            >
              <X className="size-3.5" aria-hidden />
              取消
            </Button>
          </div>
        </div>
      ) : null}

      <CaseLogTimeline entries={entries} onOpenAttachment={onOpenAttachment} />

      <ul className="mt-2 space-y-1 border-t border-border-light pt-2">
        {entries.map((e) => {
          const logId = idByContent.get(e.text)
          if (logId == null) return null
          return (
            <li key={e.key} className="flex items-center gap-2 text-meta text-muted-foreground">
              <span className="tabular-nums">{e.date}</span>
              <span className="min-w-0 flex-1 truncate">{e.text}</span>
              <button
                type="button"
                title="编辑这条日志"
                aria-label={`编辑日志 ${e.date}`}
                onClick={() => {
                  setEditingId(logId)
                  setDraft(e.text)
                }}
                className="flex-none rounded-tag p-1 transition-colors hover:bg-secondary hover:text-foreground"
              >
                <Pencil className="size-3" aria-hidden />
              </button>
              <button
                type="button"
                title="删除这条日志"
                aria-label={`删除日志 ${e.date}`}
                disabled={del.isPending}
                onClick={() => del.mutate(logId)}
                className="flex-none rounded-tag p-1 transition-colors hover:bg-secondary hover:text-status-red-fg disabled:opacity-50"
              >
                <Trash2 className="size-3" aria-hidden />
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
