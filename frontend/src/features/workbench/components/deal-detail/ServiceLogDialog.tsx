import { useEffect, useState } from 'react'

import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import type { ContractLogRow } from '../../api'

/**
 * 「＋记事项」：一条往来记录（诉讼那边是案件卡的「＋记日志」，同一个东西）。
 *
 * 只问三件事：哪天、什么事、内容（可空）。**可选**带上来往素材——带了的会落到
 * 合同根下的「邮件往来/<日期>-<事项名>/」里，不带就只留一条记录。绝不因为记了
 * 一笔就在办案下多建一个空夹（律师只在有产物时才建夹）。
 */
export function ServiceLogDialog({
  open,
  onOpenChange,
  saving,
  initial,
  onSubmit,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  saving?: boolean
  /** 给了就是「改一条」（不再上传素材，只改日期/事项/内容） */
  initial?: ContractLogRow | null
  onSubmit: (input: { date: string; title: string; content: string; files: File[] }) => void
}) {
  const editing = !!initial
  const [date, setDate] = useState(todayStr())
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [files, setFiles] = useState<File[]>([])

  // 打开时把要改的那条灌进来（关掉再打开必须重新灌，否则会看到上一条）
  useEffect(() => {
    if (!open) return
    setDate(initial?.event_date ?? todayStr())
    setTitle(initial?.title ?? '')
    setContent(initial?.content ?? '')
    setFiles([])
  }, [open, initial])

  const reset = () => {
    setTitle('')
    setContent('')
    setFiles([])
  }

  const submit = () => {
    if (!title.trim()) return
    onSubmit({ date, title, content, files })
    if (!editing) reset()
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(520px,calc(100vw-40px))] max-w-none gap-3 p-5 sm:max-w-none">
        <DialogTitle className="text-[15px] font-[680]">{editing ? '改事项' : '记事项'}</DialogTitle>
        <p className="text-[12px] leading-[1.7] text-muted-foreground">
          记的是「往来」——客户哪天来问、我们答复了什么。带上的文件放进合同根下的「邮件往来」，自己做的稿子仍放办案目录。
        </p>
        <Field label="日期">
          <input
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
            className="h-[32px] w-[160px] rounded-[7px] border border-border bg-card px-2.5 text-[13px] outline-none focus:border-input"
          />
        </Field>
        <Field label="事项">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="如：修改电梯保养合同"
            className="w-full rounded-[7px] border border-border bg-card px-2.5 py-2 text-[13px] outline-none focus:border-input"
          />
        </Field>
        <Field label="内容" note="可空：电话答复这种没有素材">
          <textarea
            value={content}
            onChange={(e) => setContent(e.target.value)}
            rows={3}
            placeholder="谁、通过什么方式、提了什么、怎么答复的"
            className="w-full resize-y rounded-[7px] border border-border bg-card px-2.5 py-2 text-[13px] leading-[1.65] outline-none focus:border-input"
          />
        </Field>
        {!editing && (
          <Field label="往来素材" note="可选：客户发来的合同/邮件/截图">
            <input
            type="file"
            multiple
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
              className="w-full text-[12px] text-muted-foreground file:mr-2 file:cursor-pointer file:rounded-[6px] file:border file:border-border file:bg-card file:px-2 file:py-1 file:text-[11.5px]"
            />
          </Field>
        )}
        <div className="mt-1 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="inline-flex h-[27px] cursor-pointer items-center rounded-[7px] border border-border bg-card px-2.5 text-[11.5px] font-[550] text-secondary-foreground transition-colors hover:bg-secondary"
          >
            取消
          </button>
          <button
            type="button"
            onClick={submit}
            disabled={saving || !title.trim()}
            className="inline-flex h-[27px] cursor-pointer items-center rounded-[7px] border border-foreground bg-foreground px-3 text-[11.5px] font-[600] text-background transition-opacity hover:opacity-85 disabled:opacity-50"
          >
            {saving ? '保存中…' : editing ? '保存修改' : '记下来'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function todayStr(): string {
  const n = new Date()
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
}

function Field({ label, note, children }: { label: string; note?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 flex items-baseline gap-1.5 text-[11.5px] font-[650] text-muted-foreground">
        {label}
        {note && <span className="font-[400] text-muted-foreground/60">{note}</span>}
      </span>
      {children}
    </label>
  )
}
