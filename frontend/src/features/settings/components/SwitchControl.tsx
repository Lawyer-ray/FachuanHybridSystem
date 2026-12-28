/**
 * 无障碍开关控件：基于原生 `<input type="checkbox" switch>`，辅以跨浏览器样式降级。
 *
 * 保留原生复选框的键盘操作（Space 切换）、表单关联与 `role="switch"` 语义，
 * 并在所有桌面/移动浏览器下呈现一致的单色高对比轨道与焦点环（≥3:1）。
 */
import { useId } from 'react'
import { cn } from '@/lib/utils'

interface SwitchControlProps {
  checked: boolean
  onChange: (checked: boolean) => void
  label?: string
  ariaLabel?: string
  description?: string
  disabled?: boolean
  id?: string
  className?: string
}

/** React 尚未在 JSX IntrinsicElements 内置 HTML `switch` 布尔属性，集中在此透传 */
const NATIVE_SWITCH_ATTR = { switch: '' } as Record<string, string>

export function SwitchControl({
  checked,
  onChange,
  label,
  ariaLabel,
  description,
  disabled = false,
  id,
  className,
}: SwitchControlProps) {
  const autoId = useId()
  const inputId = id ?? autoId

  if (!label) {
    return (
      <input
        id={inputId}
        type="checkbox"
        role="switch"
        aria-label={ariaLabel}
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className={cn('fc-switch', className)}
        {...NATIVE_SWITCH_ATTR}
      />
    )
  }

  return (
    <label
      htmlFor={inputId}
      className={cn(
        'flex cursor-pointer items-center justify-between gap-3 select-none',
        disabled && 'cursor-not-allowed opacity-60',
        className,
      )}
    >
      <span className="min-w-0 flex-1">
        <span className="block text-body font-medium text-foreground">{label}</span>
        {description ? (
          <span className="mt-0.5 block text-meta leading-[1.6] text-muted-foreground">{description}</span>
        ) : null}
      </span>
      <input
        id={inputId}
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className="fc-switch"
        {...NATIVE_SWITCH_ATTR}
      />
    </label>
  )
}
