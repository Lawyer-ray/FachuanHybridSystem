import { useEffect, useState, type ChangeEvent } from 'react'
import { toast } from 'sonner'

import { DetailDrawer } from '@/components/shared/DetailDrawer'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { errMessage } from '@/lib/errors'
import { DIRECTION_LABEL, EVIDENCE_TYPE_LABEL, ORIGINAL_STATUS_LABEL } from '../constants'
import { isDraftDirty } from '../domain'
import { useEvidenceMutations } from '../hooks/use-evidence-mutations'
import type { EvidenceItem, Opinion } from '../types'
import { EvidenceFileSection } from './drawer/EvidenceFileSection'
import { ThreePropertiesFields } from './drawer/ThreePropertiesFields'
import { EnumSelect, Field } from './drawer/fields'
import type { ThreeKey } from './drawer/item-form'
import { emptyForm, formFromItem, toDraft, toPatch, type ItemForm } from './drawer/item-form'

/**
 * 证据明细抽屉：新建与编辑共用。
 *
 * 保存成功/失败的 toast 都在这里弹；`useEvidenceMutations` 的 onError 刻意留空，
 * 同一处失败只出一条 toast。
 */
export function EvidenceItemDrawer({ open, onClose, caseId, listId, item }: {
  open: boolean
  onClose: () => void
  caseId: number
  listId: number
  /** null = 新建（保存时才 create） */
  item: EvidenceItem | null
}) {
  const { createItem, updateItem, deleteItem, uploadItemFile } = useEvidenceMutations({ caseId, listId })
  const [form, setForm] = useState<ItemForm>(emptyForm)
  const [nameError, setNameError] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)

  useEffect(() => {
    if (!open) {
      setConfirmDelete(false)
      return
    }
    setForm(item ? formFromItem(item) : emptyForm())
    setNameError('')
    // 只在打开 / 切换条目时重置：上传成功后 query 刷新会换 item 引用，不能把未保存的输入冲掉
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, item?.id])

  const saving = createItem.isPending || updateItem.isPending
  const dirty = item === null || isDraftDirty(item, toPatch(form))

  const patchForm = (patch: Partial<ItemForm>) => setForm((current) => ({ ...current, ...patch }))

  const setOpinion = (key: ThreeKey, patch: Partial<Opinion>) => {
    setForm((current) => ({
      ...current,
      threeProperties: {
        ...current.threeProperties,
        [key]: { opinion: '', reason: '', ...current.threeProperties[key], ...patch },
      },
    }))
  }

  const submit = async () => {
    if (!form.name.trim()) {
      setNameError('请填写证据名称')
      return
    }
    setNameError('')
    try {
      if (item) {
        await updateItem.mutateAsync({ itemId: item.id, patch: toPatch(form) })
      } else {
        await createItem.mutateAsync(toDraft(form))
      }
      toast.success('已保存')
      onClose()
    } catch (e) { toast.error(errMessage(e, '保存失败')) }
  }

  const remove = async () => {
    if (!item) return
    try {
      await deleteItem.mutateAsync(item.id)
      toast.success('已删除')
      setConfirmDelete(false)
      onClose()
    } catch (e) { toast.error(errMessage(e, '删除失败')) }
  }

  const pickFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    // 清空 value：同一个文件重选一次也要能触发 change（替换场景常见）
    e.target.value = ''
    if (!file || !item) return
    try {
      await uploadItemFile.mutateAsync({ itemId: item.id, file })
      toast.success('文件已上传')
    } catch (err) { toast.error(errMessage(err, '上传失败')) }
  }

  return (
    <>
      <DetailDrawer
        open={open}
        onClose={onClose}
        title={item ? item.name : '新增证据'}
        subtitle={item ? `第 ${item.order} 条 · ${item.page_range_display || '无页码'}` : '保存后出现在当前清单'}
        width={560}
        footer={
          <>
            {item ? (
              <Button variant="ghost" className="text-destructive hover:text-destructive" onClick={() => setConfirmDelete(true)}>删除</Button>
            ) : null}
            <Button className="ml-auto" disabled={saving || !dirty} onClick={() => void submit()}>
              {saving ? '保存中…' : '保存'}
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-3.5">
          <Field label="证据名称" error={nameError}>
            <Input value={form.name} onChange={(e) => patchForm({ name: e.target.value })} placeholder="例：借款合同" />
          </Field>
          <Field label="证明目的">
            <Textarea
              className="min-h-[72px]"
              value={form.purpose}
              onChange={(e) => patchForm({ purpose: e.target.value })}
              placeholder="这份证据要证明什么"
            />
          </Field>
          <div className="grid grid-cols-2 gap-3 max-[520px]:grid-cols-1">
            <Field label="证据种类">
              <EnumSelect value={form.evidenceType} labels={EVIDENCE_TYPE_LABEL} onChange={(evidenceType) => patchForm({ evidenceType })} />
            </Field>
            <Field label="方向">
              <EnumSelect value={form.direction} labels={DIRECTION_LABEL} onChange={(direction) => patchForm({ direction })} />
            </Field>
            <Field label="原件状态">
              <EnumSelect value={form.originalStatus} labels={ORIGINAL_STATUS_LABEL} onChange={(originalStatus) => patchForm({ originalStatus })} />
            </Field>
            <Field label="原件存放位置">
              <Input value={form.originalLocation} onChange={(e) => patchForm({ originalLocation: e.target.value })} placeholder="例：客户档案盒 3" />
            </Field>
          </div>
          <Field label="来源渠道">
            <Input value={form.sourceChannel} onChange={(e) => patchForm({ sourceChannel: e.target.value })} placeholder="例：客户提供" />
          </Field>

          <ThreePropertiesFields enabled={item !== null} value={form.threeProperties} onChange={setOpinion} />

          <EvidenceFileSection item={item} uploading={uploadItemFile.isPending} onPick={(e) => void pickFile(e)} />
        </div>
      </DetailDrawer>

      <AlertDialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除这条证据？</AlertDialogTitle>
            <AlertDialogDescription>删除后不可恢复，后续证据的序号与页码会由后端重新分配。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <Button variant="destructive" disabled={deleteItem.isPending} onClick={() => void remove()}>删除</Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
