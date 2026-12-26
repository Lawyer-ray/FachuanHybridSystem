import { cn } from '@/lib/utils'

/**
 * 项目类型（后端 `CaseType`）的 chip 选择器。
 *
 * ═══ 为什么标签不复用 `contract-enums.CASE_TYPE_OPTIONS` ═══
 * 那份镜像用的是旧简写（劳动 / 涉外 / 专项 / 常法），而 `CaseType` 的权威标签是
 * 「劳动仲裁 / 商事仲裁 / 专项服务 / 常法顾问」（`backend/apps/core/models/enums.py`）。
 * 新建项目是律师第一次给项目定性，这里必须用权威名——「涉外」和「商事仲裁」在建案阶段
 * 是两件事，简写会让人选错。
 *
 * 类型**只决定项目归属**：案由属于子项目（案件）层，这里不出现案由。
 */

/** 后端 `CaseType` 的 7 个代码值（写接口收的就是这些） */
export type CaseType = 'civil' | 'criminal' | 'administrative' | 'labor' | 'intl' | 'special' | 'advisor'

const CASE_TYPES: ReadonlyArray<{ value: CaseType; label: string }> = [
  { value: 'civil', label: '民商事' },
  { value: 'criminal', label: '刑事' },
  { value: 'administrative', label: '行政' },
  { value: 'labor', label: '劳动仲裁' },
  { value: 'intl', label: '商事仲裁' },
  { value: 'special', label: '专项服务' },
  { value: 'advisor', label: '常法顾问' },
]

export function TypePicker({ value, onChange }: { value: CaseType; onChange: (v: CaseType) => void }) {
  return (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label="项目类型">
      {CASE_TYPES.map((option) => {
        const active = option.value === value
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(option.value)}
            className={cn(
              'rounded-ctl border px-2 py-[3px] text-small transition-colors pointer-coarse:min-h-11 pointer-coarse:px-3',
              active
                ? 'border-foreground/40 bg-secondary font-[620] text-foreground'
                : 'border-border text-secondary-foreground hover:border-foreground/25',
            )}
          >
            {option.label}
          </button>
        )
      })}
    </div>
  )
}
