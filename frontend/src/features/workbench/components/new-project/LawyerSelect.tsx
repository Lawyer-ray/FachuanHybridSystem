import { Input } from '@/components/ui/input'

import type { useLawyerChoices } from './use-lawyer-choices'

export function LawyerSelect({ choices, label, value, onChange, exclude = [] }: {
  choices: ReturnType<typeof useLawyerChoices>
  label: string
  value: number | null
  onChange: (id: number) => void
  exclude?: number[]
}) {
  const { options, remote, nameOf, previous, next } = choices
  const keepSelection = value != null && !options.some((l) => l.id === value)
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
      {remote && (
        <div className="flex items-center gap-2 text-small">
          <Input
            type="search"
            aria-label={`搜索${label}`}
            placeholder="搜索姓名或账号"
            value={choices.text}
            onChange={(e) => choices.changeText(e.target.value)}
          />
          {(previous || next) && (
            <>
              <button type="button" className="shrink-0 disabled:opacity-40" disabled={!previous} onClick={previous}>上一页</button>
              <button type="button" className="shrink-0 disabled:opacity-40" disabled={!next} onClick={next}>下一页</button>
            </>
          )}
        </div>
      )}
      <select
        aria-label={label}
        className="h-9 w-full rounded-ctl border border-border-default bg-surface px-2 text-small pointer-coarse:min-h-11"
        value={value ?? ''}
        onChange={(e) => { if (e.target.value) onChange(Number(e.target.value)) }}
      >
        {value == null && <option value="">{label === '主办律师' ? '默认当前律师' : '＋ 指派律师'}</option>}
        {keepSelection && <option value={value}>{nameOf(value)}</option>}
        {options.filter((l) => !exclude.includes(l.id)).map((l) => (
          <option key={l.id} value={l.id}>{nameOf(l.id)}</option>
        ))}
      </select>
      {remote && !choices.loading && options.length === 0 && (
        <div role="status" className="text-meta text-muted-foreground">
          {choices.error ? <button type="button" onClick={choices.retry}>名单加载失败，重试</button> : '没有匹配的律师'}
        </div>
      )}
    </div>
  )
}
