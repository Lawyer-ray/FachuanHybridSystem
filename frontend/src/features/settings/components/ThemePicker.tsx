/**
 * 外观：浅色 / 深色 / 跟随系统。
 *
 * 三联微型工作台预览卡（单色精雕，隔离明暗令牌确保预览始终真实），保留
 * `role="radiogroup"` / `role="radio"` / `aria-checked` 无障碍契约。
 */
import { Check, Monitor, Moon, Sun } from 'lucide-react'

import { useTheme, type ThemeMode } from '@/lib/theme'
import { cn } from '@/lib/utils'

const OPTIONS: ReadonlyArray<{
  value: ThemeMode
  label: string
  hint: string
  icon: typeof Sun
}> = [
  { value: 'light', label: '浅色', hint: '明亮纸感，适合白天阅卷', icon: Sun },
  { value: 'dark', label: '深色', hint: '低眩光暗面，适合夜间办案', icon: Moon },
  { value: 'system', label: '跟随系统', hint: '自动同步操作系统配色', icon: Monitor },
]

function SwatchHalf({ variant }: { variant: 'light' | 'dark' }) {
  return (
    <div
      className={cn(
        'flex h-full flex-col gap-1.5 p-2',
        variant === 'light' ? 'fc-theme-swatch-light' : 'fc-theme-swatch-dark',
      )}
      style={{ backgroundColor: 'var(--swatch-bg)' }}
    >
      <div className="flex items-center gap-1">
        <span className="h-1.5 w-6 rounded-pill" style={{ backgroundColor: 'var(--swatch-ink)' }} />
        <span className="ml-auto size-1.5 rounded-pill" style={{ backgroundColor: 'var(--swatch-muted)' }} />
      </div>
      <div
        className="flex flex-1 flex-col justify-center gap-1 rounded-tag border p-1.5"
        style={{ backgroundColor: 'var(--swatch-card)', borderColor: 'var(--swatch-border)' }}
      >
        <span className="h-1 w-3/4 rounded-pill" style={{ backgroundColor: 'var(--swatch-ink)', opacity: 0.72 }} />
        <span className="h-1 w-1/2 rounded-pill" style={{ backgroundColor: 'var(--swatch-muted)' }} />
      </div>
    </div>
  )
}

function ThemePreview({ mode }: { mode: ThemeMode }) {
  if (mode === 'system') {
    return (
      <div
        aria-hidden="true"
        className="grid h-14 w-full grid-cols-2 overflow-hidden rounded-card border border-border"
      >
        <SwatchHalf variant="light" />
        <div className="border-l border-border">
          <SwatchHalf variant="dark" />
        </div>
      </div>
    )
  }
  return (
    <div aria-hidden="true" className="h-14 w-full overflow-hidden rounded-card border border-border">
      <SwatchHalf variant={mode} />
    </div>
  )
}

export function ThemePicker() {
  const mode = useTheme((s) => s.mode)
  const setMode = useTheme((s) => s.setMode)

  return (
    <section aria-labelledby="settings-theme-title">
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="settings-theme-title" className="text-lead font-semibold tracking-[-0.01em]">
          外观
        </h2>
        <span className="text-meta text-muted-foreground">
          当前：{OPTIONS.find((o) => o.value === mode)?.label}
        </span>
      </div>
      <p className="mb-3 mt-1 text-small leading-[1.7] text-muted-foreground">
        界面配色。默认跟随系统；选过浅色或深色后不再随系统切换。
      </p>
      <div
        role="radiogroup"
        aria-labelledby="settings-theme-title"
        className="grid grid-cols-1 gap-3 @min-[480px]:grid-cols-3"
      >
        {OPTIONS.map((o) => {
          const active = mode === o.value
          const Icon = o.icon
          return (
            <button
              key={o.value}
              type="button"
              role="radio"
              aria-checked={active}
              aria-label={o.label}
              onClick={() => setMode(o.value)}
              className={cn(
                'group flex flex-col gap-2.5 rounded-panel border bg-card p-3 text-left transition-all outline-none',
                'focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 pointer-coarse:min-h-11',
                active
                  ? 'border-foreground shadow-sm ring-1 ring-foreground/15'
                  : 'border-border hover:border-foreground/35 hover:bg-secondary/40',
              )}
            >
              <ThemePreview mode={o.value} />
              <div className="flex items-center gap-1.5">
                <Icon className="size-3.5 shrink-0 text-foreground" aria-hidden />
                <span className="text-body font-semibold text-foreground">{o.label}</span>
                {active ? (
                  <span
                    aria-hidden="true"
                    className="ml-auto grid size-4 place-items-center rounded-pill bg-foreground text-background"
                  >
                    <Check className="size-2.5" />
                  </span>
                ) : null}
              </div>
              <span aria-hidden="true" className="text-meta leading-[1.5] text-muted-foreground">
                {o.hint}
              </span>
            </button>
          )
        })}
      </div>
    </section>
  )
}
