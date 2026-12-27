/**
 * 外观：浅色 / 深色 / 跟随系统。
 *
 * 三态分段控件（沿用全站 `Chip` 同款药丸），不是开关——「跟随系统」这一档
 * 在布尔开关里没有位置（用户系统切深色时页面要跟着变，不能再手动切一次）。
 *
 * 放在设置页顶部（系统状态之上）：外观是唯一一个「看一眼就知道在哪改」的设置，
 * 与下面几块只读状态卡分开。零花哨：没有图标堆叠、没有预览缩略图，文案即语义。
 */
import { Monitor, Moon, Sun } from 'lucide-react'

import { useTheme, type ThemeMode } from '@/lib/theme'
import { cn } from '@/lib/utils'

const OPTIONS: ReadonlyArray<{ value: ThemeMode; label: string; icon: typeof Sun }> = [
  { value: 'light', label: '浅色', icon: Sun },
  { value: 'dark', label: '深色', icon: Moon },
  { value: 'system', label: '跟随系统', icon: Monitor },
]

export function ThemePicker() {
  const mode = useTheme((s) => s.mode)
  const setMode = useTheme((s) => s.setMode)

  return (
    <section aria-labelledby="settings-theme-title">
      <h2 id="settings-theme-title" className="text-lead font-semibold tracking-[-0.01em]">
        外观
      </h2>
      <p className="mb-3 mt-1.5 text-small leading-[1.8] text-muted-foreground">
        界面配色。默认跟随系统；选过浅色或深色后不再随系统切换。
      </p>
      <div
        role="radiogroup"
        aria-labelledby="settings-theme-title"
        className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-panel border border-border bg-card p-1"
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
              onClick={() => setMode(o.value)}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-card px-3 py-1.5 text-small transition-colors pointer-coarse:min-h-11',
                active
                  ? 'bg-foreground font-[600] text-background'
                  : 'text-secondary-foreground hover:bg-secondary hover:text-foreground',
              )}
            >
              <Icon className="size-3.5 shrink-0" aria-hidden />
              {o.label}
            </button>
          )
        })}
      </div>
    </section>
  )
}
