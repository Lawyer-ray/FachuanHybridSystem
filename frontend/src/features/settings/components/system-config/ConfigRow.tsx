/**
 * 单条系统配置行：左区元信息（KEY + 状态徽标 + 说明），右区智能行内控件或值摘要。
 *
 * - 布尔项（启用态）：直接行内开关切换，无需进抽屉；
 * - 枚举项（启用态）：直接行内下拉切换，也可点「编辑」在抽屉看完整选项说明；
 * - 敏感项：展示后端安全掩码概览（前4后4 / 已配置 N 个值 / 解密异常告警），永不暴露明文；
 * - 其余项：截断展示当前值 + hover 全文，点行或「编辑」打开右侧编辑抽屉。
 */
import { useState } from 'react'
import { AlertTriangle, Check, Copy, Lock, Pencil } from 'lucide-react'
import { toast } from 'sonner'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { enumOptionLabel, isBooleanConfigEnabled, nextBooleanConfigValue } from '../../domain'
import type { SystemConfigItem } from '../../types'
import { SwitchControl } from '../SwitchControl'

interface ConfigRowProps {
  item: SystemConfigItem
  savingKeys: ReadonlySet<string>
  onEdit: (item: SystemConfigItem) => void
  onQuickPatch: (key: string, value: string) => void
}

export function ConfigRow({ item, savingKeys, onEdit, onQuickPatch }: ConfigRowProps) {
  const [copied, setCopied] = useState(false)
  const isSaving = savingKeys.has(item.key)

  const handleCopyKey = (e: React.MouseEvent) => {
    e.stopPropagation()
    if (!navigator.clipboard) return
    void navigator.clipboard.writeText(item.key).then(() => {
      setCopied(true)
      toast.success(`已复制 ${item.key}`)
      window.setTimeout(() => setCopied(false), 1500)
    })
  }

  const boolEnabled = item.value_kind === 'boolean' ? isBooleanConfigEnabled(item) : false

  return (
    <div
      className={cn(
        'group flex flex-col gap-3 px-4 py-3.5 transition-colors hover:bg-secondary/40 @min-[640px]:flex-row @min-[640px]:items-center',
        !item.is_active && 'opacity-70',
      )}
    >
      {/* 左区：KEY + 状态标记 + 说明 */}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => onEdit(item)}
            className="min-w-0 truncate rounded-tag text-left font-mono text-body font-semibold text-foreground outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50"
            title={`编辑 ${item.key}`}
          >
            {item.key}
          </button>

          <button
            type="button"
            onClick={handleCopyKey}
            aria-label={`复制配置键 ${item.key}`}
            title="复制配置键"
            className="grid size-5 flex-none place-items-center rounded-tag text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 hover:bg-secondary hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring/50 outline-none"
          >
            {copied ? <Check className="size-3 text-status-green-fg" /> : <Copy className="size-3" />}
          </button>

          {item.is_secret ? (
            <StatusBadge tone="yellow" size="xs">
              <Lock className="mr-0.5 size-2.5" aria-hidden />
              敏感
            </StatusBadge>
          ) : null}

          {item.is_multi_key ? (
            <StatusBadge tone="blue" size="xs">
              多 Key
            </StatusBadge>
          ) : null}

          {!item.is_active ? (
            <StatusBadge tone="red" size="xs">
              已禁用
            </StatusBadge>
          ) : null}

          {item.decrypt_failed ? (
            <StatusBadge tone="red" size="xs" title={item.decrypt_error}>
              <AlertTriangle className="mr-0.5 size-2.5" aria-hidden />
              解密异常
            </StatusBadge>
          ) : null}
        </div>

        {item.description ? (
          <p className="mt-1 line-clamp-2 text-small leading-[1.6] text-muted-foreground">
            {item.description}
          </p>
        ) : (
          <p className="mt-1 text-meta text-muted-foreground">暂无说明</p>
        )}
      </div>

      {/* 右区：行内快捷控件 / 安全值预览 + 编辑按钮 */}
      <div className="flex flex-none items-center justify-between gap-2.5 @min-[640px]:justify-end">
        {item.value_kind === 'boolean' && item.is_active ? (
          <div className="flex items-center gap-2.5">
            <span className="text-meta tabular-nums text-muted-foreground">
              {boolEnabled ? '已开启' : '已关闭'}
            </span>
            <SwitchControl
              checked={boolEnabled}
              disabled={isSaving}
              ariaLabel={`切换 ${item.key}`}
              onChange={(checked) => onQuickPatch(item.key, nextBooleanConfigValue(item, checked))}
            />
          </div>
        ) : item.value_kind === 'enum' && item.is_active && item.options.length > 0 ? (
          <select
            aria-label={`选择 ${item.key}`}
            value={item.value}
            disabled={isSaving}
            onChange={(e) => onQuickPatch(item.key, e.target.value)}
            title={enumOptionLabel(item)}
            className="h-8 max-w-[240px] min-w-[150px] rounded-ctl border border-border bg-background px-2 text-small text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-50 pointer-coarse:h-11"
          >
            {item.options.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        ) : item.is_secret ? (
          <div className="max-w-[220px] truncate text-right">
            {item.decrypt_failed ? (
              <span className="text-meta font-medium text-status-red-fg" title={item.decrypt_error}>
                密文无法解密
              </span>
            ) : item.has_value ? (
              <span
                className="inline-flex items-center gap-1 rounded-tag border border-border bg-secondary px-2 py-0.5 font-mono text-meta text-secondary-foreground"
                title={item.value_summary}
              >
                <Lock className="size-2.5 shrink-0 text-muted-foreground" aria-hidden />
                <span className="truncate">{item.masked_display || '已配置'}</span>
              </span>
            ) : (
              <span className="text-meta text-muted-foreground">未设置</span>
            )}
          </div>
        ) : (
          <div className="max-w-[240px] truncate text-right">
            {item.has_value ? (
              <span
                title={item.value}
                className="inline-block max-w-full truncate rounded-tag bg-secondary px-2 py-0.5 font-mono text-meta text-foreground"
              >
                {item.value}
              </span>
            ) : (
              <span className="text-meta text-muted-foreground">未设置</span>
            )}
          </div>
        )}

        <Button
          type="button"
          variant="outline"
          size="xs"
          onClick={() => onEdit(item)}
          aria-label={`编辑 ${item.key}`}
        >
          <Pencil className="size-3" aria-hidden />
          编辑
        </Button>
      </div>
    </div>
  )
}
