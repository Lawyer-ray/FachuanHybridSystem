import { Loader2 } from 'lucide-react'
import type { OcrPending } from '../../types'
import { cn } from '@/lib/utils'

export function OcrPanel({
  pending,
  fromLabel,
  toLabel,
  onText,
  onRedo,
  onCancel,
  onOk,
}: {
  pending: OcrPending
  fromLabel: string
  toLabel: string
  onText: (v: string) => void
  onRedo: () => void
  onCancel: () => void
  onOk: () => void
}) {
  return (
    <div className="fixed bottom-5 left-1/2 z-[110] w-[min(560px,92vw)] -translate-x-1/2 rounded-panel border border-border bg-card p-4 shadow-md">
      <div className="mb-2 flex items-center gap-2">
        <span className="rounded-full bg-foreground px-2 py-0.5 text-micro font-medium text-background">本地 OCR</span>
        <span className="text-small text-muted-foreground">{fromLabel}</span>
        <span className="text-small text-muted-foreground">→</span>
        <span className="text-small font-medium">{toLabel}</span>
        {pending.loading && (
          <span className="ml-auto flex items-center gap-1 text-meta text-muted-foreground">
            <Loader2 className="h-3 w-3 animate-spin" /> 识别中…
          </span>
        )}
      </div>
      <input
        value={pending.text}
        onChange={(e) => onText(e.target.value)}
        disabled={pending.loading}
        placeholder={pending.loading ? '识别中…' : '这块没识别到字，可以手打'}
        className="h-9 w-full rounded-panel border border-input bg-background px-3 text-body outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
      />
      <div className="mt-2.5 flex items-center gap-2">
        <span className={cn('min-w-0 flex-1 truncate text-meta', pending.text ? 'text-muted-foreground' : 'text-status-yellow-fg')}>
          {pending.text ? '识别结果可直接改，继续拖手柄还能调范围' : '换个位置重框，或直接手打'}
        </span>
        <button
          type="button"
          onClick={onRedo}
          disabled={pending.loading}
          className="h-8 rounded-card border border-border px-2.5 text-small text-secondary-foreground hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-45"
        >
          重框
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={pending.loading}
          className="h-8 rounded-card border border-border px-2.5 text-small text-secondary-foreground hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-45"
        >
          取消
        </button>
        <button
          type="button"
          onClick={onOk}
          disabled={pending.loading}
          className="h-8 rounded-card bg-foreground px-3 text-small font-medium text-background hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45"
        >
          填入「{toLabel}」
        </button>
      </div>
    </div>
  )
}
