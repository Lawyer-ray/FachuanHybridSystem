/**
 * 系统配置抽屉中的「按类型值编辑控件」（从 ConfigEditorDrawer 拆分以保持单文件聚焦 ≤ 260 行）。
 */
import { useMemo, useState } from 'react'
import { AlertTriangle, Check, Eye, EyeOff, KeyRound } from 'lucide-react'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import {
  countMultiKeyEntries,
  extractTemplatePlaceholders,
  isBooleanConfigEnabled,
  nextBooleanConfigValue,
} from '../../domain'
import type { SystemConfigItem } from '../../types'
import { SwitchControl } from '../SwitchControl'

interface ConfigValueFieldProps {
  item: SystemConfigItem
  value: string
  error: string
  onChange: (next: string) => void
  onBlurValidate: (current: string) => void
}

export function ConfigValueField({
  item,
  value,
  error,
  onChange,
  onBlurValidate,
}: ConfigValueFieldProps) {
  const [showSecretInput, setShowSecretInput] = useState(false)

  const placeholders = useMemo(
    () => (item.value_kind === 'template' ? extractTemplatePlaceholders(item.description) : []),
    [item.value_kind, item.description],
  )
  const multiKeyCount = useMemo(
    () => (item.is_multi_key ? countMultiKeyEntries(value) : 0),
    [item.is_multi_key, value],
  )
  const boolChecked = item.value_kind === 'boolean' ? isBooleanConfigEnabled({ ...item, value }) : false

  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <label htmlFor="cfg-value-input" className="text-small font-medium text-foreground">
          {item.is_secret ? '替换配置值' : '配置值'}
        </label>
        {item.is_multi_key && multiKeyCount > 0 ? (
          <StatusBadge tone="blue" size="xs">
            <KeyRound className="mr-1 size-2.5" aria-hidden />
            将写入 {multiKeyCount} 个 Key
          </StatusBadge>
        ) : null}
      </div>

      {item.value_kind === 'enum' && item.options.length > 0 ? (
        <div role="radiogroup" aria-label="选择配置选项" className="space-y-2">
          {item.options.map((opt) => {
            const selected = value === opt.value
            return (
              <button
                key={opt.value}
                type="button"
                role="radio"
                aria-checked={selected}
                onClick={() => onChange(opt.value)}
                className={cn(
                  'flex w-full items-start gap-2.5 rounded-card border p-3 text-left transition-colors outline-none',
                  'focus-visible:ring-2 focus-visible:ring-ring/50',
                  selected
                    ? 'border-foreground bg-secondary/60'
                    : 'border-border bg-card hover:bg-secondary/30',
                )}
              >
                <span
                  className={cn(
                    'mt-0.5 grid size-4 flex-none place-items-center rounded-pill border',
                    selected ? 'border-foreground bg-foreground text-background' : 'border-border',
                  )}
                >
                  {selected ? <Check className="size-2.5" /> : null}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-body font-medium text-foreground">{opt.label}</span>
                  <code className="mt-0.5 block font-mono text-micro text-muted-foreground">{opt.value}</code>
                </span>
              </button>
            )
          })}
        </div>
      ) : item.value_kind === 'boolean' ? (
        <div className="rounded-card border border-border bg-card p-3.5">
          <SwitchControl
            id="cfg-value-input"
            checked={boolChecked}
            label={boolChecked ? '当前已开启' : '当前已关闭'}
            description={`存储字面量：${nextBooleanConfigValue(item, boolChecked)}（可选 ${item.boolean_values.join(' / ')}）`}
            onChange={(checked) => onChange(nextBooleanConfigValue(item, checked))}
          />
        </div>
      ) : item.value_kind === 'multi_key' ? (
        <div className="space-y-2">
          <p id="cfg-value-hint" className="text-meta leading-[1.6] text-muted-foreground">
            每行填写一个 API Key（也兼容逗号或分号分隔），调用时自动轮询切换。留空保存会保留当前密文不变。
          </p>
          <Textarea
            id="cfg-value-input"
            aria-describedby={error ? 'cfg-value-hint cfg-value-err' : 'cfg-value-hint'}
            aria-invalid={Boolean(error)}
            rows={6}
            spellCheck={false}
            autoComplete="off"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onBlur={(e) => onBlurValidate(e.target.value)}
            placeholder={item.has_value ? '留空表示保持现有密钥不变；输入新内容将整体替换' : '每行粘贴一个 API Key'}
            className="font-mono text-small"
          />
        </div>
      ) : item.is_secret ? (
        <div className="space-y-2">
          <p id="cfg-value-hint" className="text-meta leading-[1.6] text-muted-foreground">
            敏感信息采用服务端 Fernet 加密存储。留空保存会保留原值不变；如需更换请直接输入新值。
          </p>
          <div className="relative">
            <Input
              id="cfg-value-input"
              type={showSecretInput ? 'text' : 'password'}
              aria-describedby={error ? 'cfg-value-hint cfg-value-err' : 'cfg-value-hint'}
              aria-invalid={Boolean(error)}
              autoComplete="new-password"
              spellCheck={false}
              value={value}
              onChange={(e) => onChange(e.target.value)}
              onBlur={(e) => onBlurValidate(e.target.value)}
              placeholder={item.has_value ? '留空不修改当前密文…' : '输入新的密钥或密码'}
              className="pr-10 font-mono text-small"
            />
            <button
              type="button"
              aria-label={showSecretInput ? '隐藏输入内容' : '显示输入内容'}
              onClick={() => setShowSecretInput((v) => !v)}
              className="absolute top-1/2 right-2 grid size-7 -translate-y-1/2 place-items-center rounded-ctl text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              {showSecretInput ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
            </button>
          </div>
        </div>
      ) : item.value_kind === 'number' ? (
        <div className="space-y-1.5">
          <p id="cfg-value-hint" className="text-meta text-muted-foreground">
            请输入数值（端口号、秒数或次数）。
          </p>
          <Input
            id="cfg-value-input"
            type="number"
            inputMode="numeric"
            aria-describedby={error ? 'cfg-value-hint cfg-value-err' : 'cfg-value-hint'}
            aria-invalid={Boolean(error)}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onBlur={(e) => onBlurValidate(e.target.value)}
            className="fc-settings-field font-mono tabular-nums"
          />
        </div>
      ) : item.value_kind === 'url' ? (
        <div className="space-y-1.5">
          <p id="cfg-value-hint" className="text-meta text-muted-foreground">
            完整服务地址（以 http:// 或 https:// 开头）。
          </p>
          <Input
            id="cfg-value-input"
            type="url"
            aria-describedby={error ? 'cfg-value-hint cfg-value-err' : 'cfg-value-hint'}
            aria-invalid={Boolean(error)}
            spellCheck={false}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onBlur={(e) => onBlurValidate(e.target.value)}
            placeholder="https://example.com"
            className="fc-settings-field font-mono text-small"
          />
        </div>
      ) : item.value_kind === 'template' ? (
        <div className="space-y-2">
          {placeholders.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-meta text-muted-foreground">点击插入占位符：</span>
              {placeholders.map((ph) => (
                <button
                  key={ph}
                  type="button"
                  onClick={() => onChange(`${value}${ph}`)}
                  className="rounded-tag border border-border bg-secondary px-1.5 py-0.5 font-mono text-micro text-foreground transition-colors hover:bg-accent"
                >
                  {ph}
                </button>
              ))}
            </div>
          ) : null}
          <Textarea
            id="cfg-value-input"
            rows={3}
            spellCheck={false}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="font-mono text-small"
          />
        </div>
      ) : (
        <Textarea
          id="cfg-value-input"
          rows={4}
          spellCheck={false}
          aria-invalid={Boolean(error)}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onBlur={(e) => onBlurValidate(e.target.value)}
          className="font-mono text-small"
        />
      )}

      {error ? (
        <p id="cfg-value-err" role="alert" className="mt-1.5 flex items-center gap-1 text-meta text-destructive">
          <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
          {error}
        </p>
      ) : null}
    </div>
  )
}
