import { useState } from 'react'
import { PencilLine, Split } from 'lucide-react'
import { reviewHintOf, segRangeText } from '../../draft'
import type { Segment } from '../../types'
import { cn } from '@/lib/utils'

export function SegmentHeader({
  seg,
  si,
  color,
  classified,
  onRename,
  onMerge,
}: {
  seg: Segment
  si: number
  color: string
  /** 已归类 = 选了类型或改过名。未归类时名字亮琥珀——这是「这份还没处理」的唯一提醒 */
  classified: boolean
  onRename: (name: string) => void
  onMerge: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [nameDraft, setNameDraft] = useState(seg.fn)
  // 复核信号（低置信度 / 未识别 / OCR 失败）：徽标与 tooltip 都读它
  const reviewHint = reviewHintOf(seg)

  // 页区间 + 页数：「P5–19 · 15 页」；跨源「跨源 · 15 页」。切几刀后名字再像，看区间就分得开
  const rangeText = `${segRangeText(seg)} · ${seg.refs.length} 页`

  const startNameEdit = () => {
    setNameDraft(seg.fn)
    setEditing(true)
  }
  const commitName = () => {
    setEditing(false)
    if (nameDraft.trim() && nameDraft.trim() !== seg.fn) onRename(nameDraft.trim())
  }

  return (
    <div
      className="relative flex items-center gap-2 rounded-card border border-transparent bg-transparent py-2 pl-4 pr-3 transition-colors hover:border-border hover:bg-secondary/50 max-[760px]:gap-1.5 max-[760px]:pl-3 max-[760px]:pr-1.5"
      style={{ width: '100%' }}
    >
      <span className="absolute left-0 top-2 bottom-2 w-[4px] flex-none rounded-full" style={{ background: color }} />

      {/* 名字是唯一控件：改个名就算归类（名字恰是类型词还会自动分类）。
          以前这里还有一个独立的类型胶囊，跟名字说同一件事，已撤——类型收进右键菜单 */}
      {editing ? (
        <input
          autoFocus
          value={nameDraft}
          onChange={(e) => setNameDraft(e.target.value)}
          onBlur={commitName}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commitName()
            if (e.key === 'Escape') setEditing(false)
          }}
          className="h-7 min-w-0 flex-1 rounded-card border border-input bg-background px-2 text-body outline-none"
        />
      ) : (
        <button
          type="button"
          onClick={startNameEdit}
          title={classified ? '点一下改名' : '还没归类：点一下给这份起个名'}
          className={cn(
            'flex min-w-0 flex-1 items-center gap-1 truncate text-left text-body font-medium',
            !classified && 'text-status-yellow-fg',
          )}
        >
          <span className="truncate">{seg.fn}</span>
          <PencilLine className="h-3.5 w-3.5 flex-none text-muted-foreground/70" />
        </button>
      )}

      {/* 复核徽标：文案与 tooltip 都走 reviewHintOf —— 右栏提示条、左栏三角标读的是同一句，
          三处各拼一遍迟早出现「徽标说 62%、提示条说 60%」，那会让律师连带不信第三处 */}
      {reviewHint && (
        <span
          data-review-badge
          className="flex-none rounded-full bg-status-yellow-bg px-2 py-1 text-micro font-medium text-status-yellow-fg"
          title={reviewHint.reason ? `${reviewHint.label}：${reviewHint.reason}` : reviewHint.label}
        >
          {reviewHint.label}
        </span>
      )}

      {/* 页区间（原型 rg） */}
      <span className="hidden flex-none text-meta tabular-nums text-muted-foreground @min-[1024px]:inline">{rangeText}</span>

      {/* 并入上一份：首段没有上一份，不渲染（灰按钮是给「永远点不了」的动作留座 */}
      {si > 0 && (
        <button
          type="button"
          onClick={onMerge}
          title="把这段并入上一份"
          aria-label="并入上一份"
          className="flex h-7 flex-none items-center gap-1 rounded-card border border-border bg-card px-2 text-small transition-colors hover:bg-secondary pointer-coarse:h-11 pointer-coarse:min-w-11 pointer-coarse:justify-center max-[760px]:w-7 max-[760px]:px-0 pointer-coarse:max-[760px]:w-11"
        >
          <Split className="h-3.5 w-3.5" />
          <span className="max-[760px]:hidden">并入上一份</span>
        </button>
      )}
    </div>
  )
}
