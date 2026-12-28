/**
 * 新增自定义系统配置弹窗。
 *
 * 遵循 modern-web-guidance `validate-input-after-interaction`：
 * - 格式提示放在输入框上方（避免被自动填充浮层或移动键盘遮挡）；
 * - 仅在失焦或提交尝试后才展示字段校验错误与 `aria-invalid`。
 */
import { useEffect, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { SECRET_MASK_LITERAL } from '../../constants'
import type { SystemConfigCategoryMeta, SystemConfigCreatePayload } from '../../types'
import { SwitchControl } from '../SwitchControl'

const KEY_PATTERN = /^[A-Z0-9_-]+$/

interface CreateConfigDialogProps {
  open: boolean
  defaultCategory: string
  categories: ReadonlyArray<SystemConfigCategoryMeta>
  pending: boolean
  onOpenChange: (open: boolean) => void
  onCreate: (payload: SystemConfigCreatePayload) => Promise<void>
}

export function CreateConfigDialog({
  open,
  defaultCategory,
  categories,
  pending,
  onOpenChange,
  onCreate,
}: CreateConfigDialogProps) {
  const [key, setKey] = useState('')
  const [category, setCategory] = useState(defaultCategory || 'general')
  const [value, setValue] = useState('')
  const [description, setDescription] = useState('')
  const [isSecret, setIsSecret] = useState(false)
  const [keyTouched, setKeyTouched] = useState(false)
  const [submitted, setSubmitted] = useState(false)

  useEffect(() => {
    if (!open) return
    setKey('')
    setCategory(defaultCategory || categories[0]?.value || 'general')
    setValue('')
    setDescription('')
    setIsSecret(false)
    setKeyTouched(false)
    setSubmitted(false)
  }, [open, defaultCategory, categories])

  const normalizedKey = key.trim().toUpperCase()
  const keyError =
    keyTouched || submitted
      ? !normalizedKey
        ? '请填写配置键名。'
        : !KEY_PATTERN.test(normalizedKey)
          ? '配置键仅允许大写字母、数字、下划线或连字符（例如 CUSTOM_API_URL）。'
          : ''
      : ''

  const valueError =
    submitted && value === SECRET_MASK_LITERAL
      ? '不能把掩码 ****** 作为配置值保存。'
      : ''

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSubmitted(true)
    if (!normalizedKey || !KEY_PATTERN.test(normalizedKey) || value === SECRET_MASK_LITERAL) {
      return
    }
    await onCreate({
      key: normalizedKey,
      value,
      category,
      description: description.trim(),
      is_secret: isSecret,
    })
    onOpenChange(false)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[480px]">
        <DialogHeader>
          <DialogTitle>新增系统配置</DialogTitle>
          <DialogDescription>
            常用内置配置可通过「初始化默认配置」批量生成；仅在接入扩展模块或自定义参数时手工新增。
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="create-cfg-key" className="block text-small font-medium text-foreground">
              配置键名
            </label>
            <p id="create-cfg-key-hint" className="text-meta text-muted-foreground">
              格式：大写字母、数字与下划线（如 FEISHU_APP_ID），自动转为大写。
            </p>
            <Input
              id="create-cfg-key"
              required
              pattern="[A-Za-z0-9_-]+"
              spellCheck={false}
              autoComplete="off"
              aria-describedby={keyError ? 'create-cfg-key-hint create-cfg-key-err' : 'create-cfg-key-hint'}
              aria-invalid={Boolean(keyError)}
              value={key}
              onChange={(e) => setKey(e.target.value.toUpperCase())}
              onBlur={() => setKeyTouched(true)}
              placeholder="例如 CUSTOM_WEBHOOK_URL"
              className="fc-settings-field font-mono text-small"
            />
            {keyError ? (
              <p id="create-cfg-key-err" role="alert" className="flex items-center gap-1 text-meta text-destructive">
                <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
                {keyError}
              </p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="create-cfg-category" className="block text-small font-medium text-foreground">
              所属分类
            </label>
            <select
              id="create-cfg-category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="h-9 w-full rounded-ctl border border-border bg-card px-2.5 text-small text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
            >
              {categories.map((cat) => (
                <option key={cat.value} value={cat.value}>
                  {cat.label}（{cat.value}）
                </option>
              ))}
            </select>
          </div>

          <div className="rounded-card border border-border bg-secondary/35 px-3.5 py-2.5">
            <SwitchControl
              checked={isSecret}
              label="标记为敏感配置"
              description="密钥、Token、密码请开启，服务端会加密落库并在列表脱敏展示。"
              onChange={setIsSecret}
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="create-cfg-value" className="block text-small font-medium text-foreground">
              初始值
            </label>
            <p id="create-cfg-value-hint" className="text-meta text-muted-foreground">
              可先留空稍后填写；支持多行文本或每行一个 Key。
            </p>
            {isSecret ? (
              <Input
                id="create-cfg-value"
                type="password"
                autoComplete="new-password"
                aria-describedby="create-cfg-value-hint"
                aria-invalid={Boolean(valueError)}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder="输入敏感配置值（留空稍后填写）"
                className="font-mono text-small"
              />
            ) : (
              <Textarea
                id="create-cfg-value"
                rows={3}
                aria-describedby="create-cfg-value-hint"
                aria-invalid={Boolean(valueError)}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder="输入配置值"
                className="font-mono text-small"
              />
            )}
            {valueError ? (
              <p role="alert" className="flex items-center gap-1 text-meta text-destructive">
                <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
                {valueError}
              </p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="create-cfg-desc" className="block text-small font-medium text-foreground">
              说明（可选）
            </label>
            <Input
              id="create-cfg-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="简要说明用途与期望格式"
            />
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)} disabled={pending}>
              取消
            </Button>
            <Button type="submit" size="sm" disabled={pending}>
              {pending ? '创建中…' : '创建配置'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
