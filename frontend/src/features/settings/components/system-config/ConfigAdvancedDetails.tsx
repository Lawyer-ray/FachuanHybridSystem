/**
 * 配置编辑抽屉中的次级折叠面板（启用开关、所属分类、敏感单向升级、删除危险区）。
 *
 * 使用原生 `<details>` 默认折叠，减少日常调值时的视觉干扰（content-first-noise-reduction）。
 */
import { Lock, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { SystemConfigCategoryMeta } from '../../types'
import { SwitchControl } from '../SwitchControl'

interface ConfigAdvancedDetailsProps {
  draftActive: boolean
  onActiveChange: (next: boolean) => void
  draftCategory: string
  onCategoryChange: (next: string) => void
  categories: ReadonlyArray<SystemConfigCategoryMeta>
  isAlreadySecret: boolean
  draftSecret: boolean
  onSecretChange: (next: boolean) => void
  onRequestDelete: () => void
}

export function ConfigAdvancedDetails({
  draftActive,
  onActiveChange,
  draftCategory,
  onCategoryChange,
  categories,
  isAlreadySecret,
  draftSecret,
  onSecretChange,
  onRequestDelete,
}: ConfigAdvancedDetailsProps) {
  return (
    <details className="rounded-card border border-border bg-secondary/25">
      <summary className="cursor-pointer px-3.5 py-2.5 text-small font-medium text-foreground select-none">
        高级属性与安全设置
      </summary>
      <div className="space-y-4 border-t border-border px-3.5 py-3.5">
        <SwitchControl
          checked={draftActive}
          label="启用此配置项"
          description="禁用后运行时读取将自动回落到代码默认值。"
          onChange={onActiveChange}
        />

        <div className="space-y-1.5 border-t border-border-light pt-3">
          <label htmlFor="cfg-category-select" className="block text-small font-medium text-foreground">
            所属分类
          </label>
          <select
            id="cfg-category-select"
            value={draftCategory}
            onChange={(e) => onCategoryChange(e.target.value)}
            className="h-9 w-full rounded-ctl border border-border bg-card px-2.5 text-small text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
          >
            {categories.map((cat) => (
              <option key={cat.value} value={cat.value}>
                {cat.label}（{cat.value}）
              </option>
            ))}
          </select>
        </div>

        <div className="border-t border-border-light pt-3">
          {isAlreadySecret ? (
            <div className="flex items-start gap-2 text-meta leading-[1.6] text-muted-foreground">
              <Lock className="mt-0.5 size-3.5 shrink-0" aria-hidden />
              <span>该配置已开启加密保护（敏感标志仅支持单向升级，不允许降级为明文）。</span>
            </div>
          ) : (
            <SwitchControl
              checked={draftSecret}
              label="升级为敏感配置"
              description="开启后将加密落库并脱敏显示，保存后不可再降级回明文。"
              onChange={onSecretChange}
            />
          )}
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-border-light pt-3">
          <div>
            <div className="text-small font-medium text-destructive">删除配置项</div>
            <p className="text-meta text-muted-foreground">
              删除后依赖该键的服务会退回默认行为，请确认无误再操作。
            </p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="border-destructive/40 text-destructive hover:bg-status-red-bg hover:text-destructive"
            onClick={onRequestDelete}
          >
            <Trash2 className="size-3.5" aria-hidden />
            删除
          </Button>
        </div>
      </div>
    </details>
  )
}
