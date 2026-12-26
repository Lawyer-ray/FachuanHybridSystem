import { useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Check, Pencil, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { errMessage } from '@/lib/errors'

import { deleteCaseLog, updateCaseLog } from '../../api'
import type { CaseListItem } from '../../types'
import { CaseLogsTimeline } from './CaseLogsTimeline'

/**
 * 案件详情页「时间线」页签：上面是时间轴，下面是事实表（仿 new-litigation-visualization V8
 * 的案件看板结构：点图上的点，下面表里对应的行随之标亮）。
 *
 * 五列：日期 / 事项 / 主要内容（照录原文，宋体引语）/ 备注（署名与附件）/ 状态。
 * 设计纪律：
 * - 照录原文：正文一个字不改，只做截断显示；
 * - 平面无阴影，行间 1px 线；
 * - 选中一行才给浅底（浅灰蓝），不靠颜色区分状态；
 * - 状态列：普通行给一个空心圆（待确认），已确认行给灰实心点（最少墨，参考 V8）。
 */
interface LogRow {
  id: number
  date: string
  isoDate: string
  text: string
  who: string
  attachments: Array<{ id: number; name: string; mediaUrl: string }>
  reminders: Array<{ id: number; content: string; due: string }>
}

function rowsOf(raw: CaseListItem): LogRow[] {
  return [...(raw.logs ?? [])]
    .filter((l) => l.id != null)
    .map((l) => {
      const created = l.created_at || ''
      return {
        id: l.id as number,
        date: created.slice(0, 10),
        isoDate: created,
        text: l.content || '',
        who: l.actor_detail?.real_name || l.actor_detail?.username || '',
        attachments: (l.attachments ?? []).map((a) => ({
          id: a.id ?? 0,
          name: a.original_filename || a.media_url || '附件',
          mediaUrl: a.media_url || '',
        })),
        reminders: (l.reminders ?? []).map((r) => ({
          id: r.id ?? 0,
          content: r.content,
          due: (r.due_at || '').slice(0, 10),
        })),
      }
    })
    // 表格按时间倒序（最新在最上，像大事记表），与时间轴的升序叙事相反
    .sort((a, b) => b.isoDate.localeCompare(a.isoDate) || b.id - a.id)
}

function fmtDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso)
  if (!m) return iso || '时间未载明'
  return `${m[1]}年${Number(m[2])}月${Number(m[3])}日`
}

export function CaseLogsPanel({
  raw,
  onOpenAttachment,
  onChanged,
}: {
  raw: CaseListItem
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onChanged: () => void
}) {
  const [editingId, setEditingId] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const rows = useMemo(() => rowsOf(raw), [raw])
  /** 没有可解析日期的日志数（V8 的「无日期」区：不猜一个日期放上时间线） */
  const undatedCount = useMemo(() => rows.filter((r) => !/^\d{4}-\d{2}-\d{2}/.test(r.date)).length, [rows])

  const save = useMutation({
    mutationFn: ({ id, content }: { id: number; content: string }) => updateCaseLog(id, content),
    onSuccess: () => {
      toast.success('时间线已更新')
      setEditingId(null)
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '保存失败')),
  })
  const del = useMutation({
    mutationFn: (id: number) => deleteCaseLog(id),
    onSuccess: () => {
      toast.success('已删除')
      setSelectedId(null)
      onChanged()
    },
    onError: (e) => toast.error(errMessage(e, '删除失败')),
  })

  if (rows.length === 0) {
    return (
      <div className="px-4 py-6 text-center text-small text-muted-foreground/70">
        还没有项目日志。点上方「＋ 记日志」记第一笔；带日期的日志会画在上面的时间线上。
      </div>
    )
  }

  return (
    <div>
      {/* 时间线（上） */}
      <div className="px-4 pt-3 max-[680px]:px-3">
        <CaseLogsTimeline raw={raw} selectedId={selectedId} onSelect={setSelectedId} />
        {undatedCount > 0 && (
          <div className="mt-1 flex items-center gap-2 text-meta text-muted-foreground/80">
            <span>无日期 · {undatedCount} 条（未画上时间线）</span>
          </div>
        )}
      </div>

      {/* 事实表（下，五列：日期 / 序号 / 主要内容 / 备注 / 状态）。
          窄屏转为纵向卡片排布（日期 + 序号 + 状态操作置顶行，正文与备注各自占满整宽），
          避免 760px 宽表在手机上需要左右来回拖动才能读正文 */}
      <div
        className="mt-3 overflow-x-auto border-t border-border-light"
        tabIndex={0}
        role="region"
        aria-label="案件日志事实表"
      >
        <table className="w-full min-w-[760px] border-collapse text-body max-[680px]:block max-[680px]:min-w-0">
          <thead className="max-[680px]:hidden">
            <tr className="text-left text-small text-muted-foreground">
              <th className="w-[128px] border-b border-border-light px-4 py-2 font-[500]">日期</th>
              <th className="w-[54px] border-b border-border-light px-2 py-2 font-[500]">序号</th>
              <th className="border-b border-border-light px-2 py-2 font-[500]">主要内容</th>
              <th className="w-[260px] border-b border-border-light px-2 py-2 font-[500]">备注</th>
              <th className="w-[56px] border-b border-border-light px-2 py-2 font-[500]">状态</th>
            </tr>
          </thead>
          <tbody className="max-[680px]:block">
            {rows.map((r, idx) => {
              const selected = r.id === selectedId
              const editing = r.id === editingId
              const seq = rows.length - idx
              return (
                <tr
                  key={r.id}
                  id={`log-row-${r.id}`}
                  onClick={() => setSelectedId(r.id)}
                  className={
                    'cursor-pointer align-top transition-colors max-[680px]:flex max-[680px]:flex-wrap max-[680px]:items-center max-[680px]:gap-x-2 max-[680px]:gap-y-1.5 max-[680px]:border-b max-[680px]:border-border-light max-[680px]:px-3.5 max-[680px]:py-3 ' +
                    (selected ? 'bg-secondary/70' : 'hover:bg-secondary/40')
                  }
                >
                  <td className="border-b border-border-light px-4 py-3 text-small whitespace-nowrap text-secondary-foreground tabular-nums max-[680px]:border-b-0 max-[680px]:p-0 max-[680px]:text-meta">
                    {fmtDate(r.date)}
                  </td>
                  <td className="border-b border-border-light px-2 py-3 text-small text-muted-foreground tabular-nums max-[680px]:border-b-0 max-[680px]:p-0 max-[680px]:text-meta">
                    {seq}
                  </td>
                  <td className="border-b border-border-light px-2 py-3 max-[680px]:order-4 max-[680px]:w-full max-[680px]:basis-full max-[680px]:border-b-0 max-[680px]:p-0">
                    {editing ? (
                      <div onClick={(e) => e.stopPropagation()}>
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
                            onClick={() => save.mutate({ id: r.id, content: draft.trim() })}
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
                    ) : (
                      <div className="font-serif text-body leading-[1.75] break-words text-foreground">{r.text}</div>
                    )}
                  </td>
                  <td className="border-b border-border-light px-2 py-3 max-[680px]:order-5 max-[680px]:w-full max-[680px]:basis-full max-[680px]:border-b-0 max-[680px]:p-0">
                    <div className="flex flex-col gap-1 text-small text-secondary-foreground">
                      {r.who && <span>{r.who}</span>}
                      {r.reminders.map((m) => (
                        <span key={m.id} className="text-meta text-status-yellow-fg">
                          期限 {m.due} · {m.content}
                        </span>
                      ))}
                      {r.attachments.length > 0 && (
                        <span className="flex flex-wrap gap-1.5">
                          {r.attachments.map((a) => (
                            <button
                              key={a.id}
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                if (a.mediaUrl) void onOpenAttachment(a.mediaUrl)
                              }}
                              title={a.mediaUrl ? `预览 ${a.name}` : `${a.name}（原件未上传）`}
                              disabled={!a.mediaUrl}
                              className="inline-flex max-w-full items-center rounded-tag border border-border-light bg-background px-1.5 py-px text-meta text-muted-foreground hover:border-input hover:text-foreground disabled:cursor-default disabled:opacity-60"
                            >
                              <span className="truncate">📎 {a.name}</span>
                            </button>
                          ))}
                        </span>
                      )}
                    </div>
                  </td>
                  <td
                    className="border-b border-border-light px-2 py-3 max-[680px]:ml-auto max-[680px]:border-b-0 max-[680px]:p-0"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="flex items-center gap-1">
                      <span
                        aria-label="已确认"
                        title="已确认"
                        className="mr-1 inline-block size-[5px] rounded-full bg-muted-foreground/45"
                      />
                      <button
                        type="button"
                        title="编辑这条日志"
                        aria-label={`编辑日志 ${r.date}`}
                        onClick={() => {
                          setEditingId(r.id)
                          setDraft(r.text)
                        }}
                        className="flex-none rounded-tag p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
                      >
                        <Pencil className="size-3" aria-hidden />
                      </button>
                      <button
                        type="button"
                        title="删除这条日志"
                        aria-label={`删除日志 ${r.date}`}
                        disabled={del.isPending}
                        onClick={() => del.mutate(r.id)}
                        className="flex-none rounded-tag p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-status-red-fg disabled:opacity-50"
                      >
                        <Trash2 className="size-3" aria-hidden />
                      </button>
                    </div>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
