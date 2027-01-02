/**
 * 单项系统配置编辑抽屉（右侧滑入 DetailDrawer）。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Check, Copy, Info, Lock } from 'lucide-react'
import { toast } from 'sonner'
import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { DetailDrawer } from '@/components/shared/DetailDrawer'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import {
  buildConfigPatchPayload,
  formatConfigUpdatedAt,
  hasSystemConfigServerChanged,
  isSystemConfigDraftDirty,
  validateConfigFieldValue,
  type SystemConfigDraftSnapshot,
} from '../../domain'
import type {
  SystemConfigCategoryMeta,
  SystemConfigItem,
  SystemConfigPatchPayload,
} from '../../types'
import { ConfigAdvancedDetails } from './ConfigAdvancedDetails'
import { ConfigValueField } from './ConfigValueField'

interface ConfigEditorDrawerProps {
  item: SystemConfigItem | null
  categoryLabel: string
  categories: ReadonlyArray<SystemConfigCategoryMeta>
  saving: boolean
  deleting: boolean
  onClose: () => void
  onSave: (key: string, payload: SystemConfigPatchPayload) => Promise<void>
  onDelete: (key: string) => Promise<void>
}

export function ConfigEditorDrawer({
  item,
  categoryLabel,
  categories,
  saving,
  deleting,
  onClose,
  onSave,
  onDelete,
}: ConfigEditorDrawerProps) {
  const [draftValue, setDraftValue] = useState('')
  const [draftDescription, setDraftDescription] = useState('')
  const [draftCategory, setDraftCategory] = useState('')
  const [draftActive, setDraftActive] = useState(true)
  const [draftSecret, setDraftSecret] = useState(false)
  const [valueError, setValueError] = useState('')
  const [copiedKey, setCopiedKey] = useState(false)
  const [confirmClearOpen, setConfirmClearOpen] = useState(false)
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false)
  const [externalUpdated, setExternalUpdated] = useState(false)
  const syncedItemRef = useRef<SystemConfigItem | null>(null)
  const draftRef = useRef<SystemConfigDraftSnapshot>({
    value: '',
    description: '',
    category: '',
    is_active: true,
    is_secret: false,
  })

  useEffect(() => {
    draftRef.current = {
      value: draftValue,
      description: draftDescription,
      category: draftCategory,
      is_active: draftActive,
      is_secret: draftSecret,
    }
  }, [draftValue, draftDescription, draftCategory, draftActive, draftSecret])

  useEffect(() => {
    if (!item) {
      syncedItemRef.current = null
      setExternalUpdated(false)
      return
    }
    const prev = syncedItemRef.current
    const sameKey = prev !== null && prev.key === item.key
    if (sameKey) {
      if (!hasSystemConfigServerChanged(prev, item)) return
      if (isSystemConfigDraftDirty(prev, draftRef.current)) {
        setExternalUpdated(true)
        return
      }
    }
    syncedItemRef.current = item
    setDraftValue(item.is_secret ? '' : item.value)
    setDraftDescription(item.description)
    setDraftCategory(item.category)
    setDraftActive(item.is_active)
    setDraftSecret(item.is_secret)
    setValueError('')
    setExternalUpdated(false)
    if (!sameKey) {
      setConfirmClearOpen(false)
      setConfirmDeleteOpen(false)
    }
  }, [item])

  const isDirty = useMemo(() => {
    if (!item) return false
    return isSystemConfigDraftDirty(item, {
      value: draftValue,
      description: draftDescription,
      category: draftCategory,
      is_active: draftActive,
      is_secret: draftSecret,
    })
  }, [item, draftValue, draftDescription, draftCategory, draftActive, draftSecret])

  const handleSubmit = async () => {
    if (!item || !isDirty || saving) return
    const err = validateConfigFieldValue(item, draftValue)
    if (err) {
      setValueError(err)
      return
    }
    const payload = buildConfigPatchPayload(item, {
      value: draftValue,
      description: draftDescription,
      category: draftCategory,
      is_active: draftActive,
      is_secret: draftSecret,
    })

    await onSave(item.key, payload)
    onClose()
  }

  useEffect(() => {
    if (!item) return
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        void handleSubmit()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  })

  if (!item) return null

  const updatedText = formatConfigUpdatedAt(item.updated_at)
  const subtitle = [categoryLabel, updatedText ? `更新于 ${updatedText}` : ''].filter(Boolean).join(' · ')

  const handleCopyKey = () => {
    if (!navigator.clipboard) return
    void navigator.clipboard.writeText(item.key).then(() => {
      setCopiedKey(true)
      toast.success(`已复制 ${item.key}`)
      window.setTimeout(() => setCopiedKey(false), 1500)
    })
  }

  return (
    <>
      <DetailDrawer
        open
        onClose={onClose}
        title={item.key}
        subtitle={subtitle}
        width={560}
        badge={
          <div className="flex items-center gap-1">
            {item.is_secret ? (
              <StatusBadge tone="yellow" size="xs">
                敏感
              </StatusBadge>
            ) : null}
            <StatusBadge tone={item.is_active ? 'green' : 'red'} size="xs">
              {item.is_active ? '启用' : '已禁用'}
            </StatusBadge>
          </div>
        }
        footer={
          <div className="flex w-full items-center justify-between gap-3">
            <span className="text-meta text-muted-foreground">
              {externalUpdated && isDirty
                ? '配置已在别处更新，保存将覆盖最新值（⌘S 保存）'
                : isDirty
                  ? '有未保存更改（⌘S 保存）'
                  : '当前无未保存更改'}
            </span>
            <div className="flex items-center gap-2">
              <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={saving}>
                取消
              </Button>
              <Button type="button" size="sm" onClick={() => void handleSubmit()} disabled={!isDirty || saving}>
                {saving ? '保存中…' : '保存修改'}
              </Button>
            </div>
          </div>
        }
      >
        <div className="space-y-5">
          <div className="flex items-center justify-between rounded-card border border-border bg-secondary/45 px-3 py-2">
            <span className="truncate font-mono text-small text-foreground">{item.key}</span>
            <Button type="button" variant="ghost" size="xs" onClick={handleCopyKey}>
              {copiedKey ? <Check className="size-3 text-status-green-fg" /> : <Copy className="size-3" />}
              {copiedKey ? '已复制' : '复制键名'}
            </Button>
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <label htmlFor="cfg-desc-input" className="text-small font-medium text-foreground">
                配置说明
              </label>
              {item.description_locked ? (
                <StatusBadge tone="neutral" size="xs">
                  代码维护
                </StatusBadge>
              ) : null}
            </div>
            {item.description_locked ? (
              <div className="rounded-card border border-border bg-secondary/35 p-3 text-small leading-[1.65] text-foreground">
                <p>{item.description}</p>
                <p className="mt-1.5 flex items-center gap-1 text-meta text-muted-foreground">
                  <Info className="size-3 shrink-0" aria-hidden />
                  本说明由后端代码统一维护，不可在前端覆写。
                </p>
              </div>
            ) : (
              <Textarea
                id="cfg-desc-input"
                rows={2}
                value={draftDescription}
                onChange={(e) => setDraftDescription(e.target.value)}
                placeholder="补充该配置项的用途与格式要求"
              />
            )}
          </div>

          {item.decrypt_failed ? (
            <div
              role="alert"
              className="rounded-card border border-status-red/40 bg-status-red-bg p-3 text-small text-status-red-fg"
            >
              <div className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle className="size-4 shrink-0" aria-hidden />
                现有密文无法解密
              </div>
              <p className="mt-1 text-meta leading-[1.6]">{item.decrypt_error}</p>
            </div>
          ) : null}

          {item.is_secret && item.has_value && !item.decrypt_failed ? (
            <div className="rounded-card border border-border bg-secondary/35 p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-small font-medium text-foreground">
                  <Lock className="size-3.5 text-muted-foreground" aria-hidden />
                  当前已加密存储
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  className="text-destructive hover:text-destructive"
                  onClick={() => setConfirmClearOpen(true)}
                >
                  清空密钥
                </Button>
              </div>
              <p className="mt-1 text-meta text-muted-foreground">{item.value_summary}</p>
              {item.masked_segments.length > 0 ? (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {item.masked_segments.map((seg, idx) => (
                    <code
                      key={`${idx}-${seg}`}
                      className="rounded-tag border border-border bg-card px-2 py-0.5 font-mono text-meta text-foreground"
                    >
                      {seg}
                    </code>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          <ConfigValueField
            item={item}
            value={draftValue}
            error={valueError}
            onChange={(next) => {
              setDraftValue(next)
              if (valueError) setValueError(validateConfigFieldValue(item, next))
            }}
            onBlurValidate={(current) => setValueError(validateConfigFieldValue(item, current))}
          />

          <ConfigAdvancedDetails
            draftActive={draftActive}
            onActiveChange={setDraftActive}
            draftCategory={draftCategory}
            onCategoryChange={setDraftCategory}
            categories={categories}
            isAlreadySecret={item.is_secret}
            draftSecret={draftSecret}
            onSecretChange={setDraftSecret}
            onRequestDelete={() => setConfirmDeleteOpen(true)}
          />
        </div>
      </DetailDrawer>

      <ConfirmDialog
        open={confirmClearOpen}
        onOpenChange={setConfirmClearOpen}
        title={`清空 ${item.key} 的密钥？`}
        description="清空后当前已加密存储的凭证将被移除，相关外部集成会立即停用，直到重新填入新密钥。"
        confirmText="确认清空"
        tone="destructive"
        pending={saving}
        onConfirm={() => {
          void onSave(item.key, { value: '' }).then(() => {
            setConfirmClearOpen(false)
            onClose()
          })
        }}
      />

      <ConfirmDialog
        open={confirmDeleteOpen}
        onOpenChange={setConfirmDeleteOpen}
        title={`删除配置项 ${item.key}？`}
        description="此操作不可恢复。若该配置属于默认种子项，后续可通过「初始化默认配置」重新生成空条目。"
        confirmText="确认删除"
        tone="destructive"
        pending={deleting}
        onConfirm={() => {
          void onDelete(item.key).then(() => {
            setConfirmDeleteOpen(false)
            onClose()
          })
        }}
      />
    </>
  )
}
