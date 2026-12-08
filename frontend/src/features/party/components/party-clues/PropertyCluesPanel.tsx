/**
 * 当事人的财产线索面板：可增 / 可改 / 可删 / 可挂附件。
 *
 * 后端 `/client/clients/{id}/property-clues` 一族 8 个端点早就全通（含附件与内容模板），
 * 此前 360 的「财产线索」tab 只读。取数只用一把 query：整包返回里带 attachments，
 * 一个当事人名下的线索是个数级别，不分页。
 *
 * 失效口径分成两种，别各自 `invalidateQueries`：
 * - **线索本身变了**（增 / 改 / 删）→ 右栏 tab 的「财产线索 N」计数来自父级的
 *   relations，所以连 `onChanged` 一起叫；
 * - **只动附件** → 线索条数没变，通知父级只会白刷一遍关系面。
 */

import { useCallback, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'

import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { ConfirmDialog } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { errMessage } from '@/lib/errors'

import {
  deleteClueAttachment,
  deletePropertyClue,
  listPropertyClues,
  uploadClueAttachment,
} from '../../api'
import type { PropertyClue, PropertyClueAttachment } from '../../types'
import { PropertyClueForm } from './PropertyClueForm'
import { PropertyClueRow } from './PropertyClueRow'
import { clueTypeLabel } from './property-clue-types'

/** 与当事人域其它 query 同前缀 `party`，将来按前缀批量失效只需写一次 */
const propertyCluesKey = (partyId: number) => ['party', 'property-clues', partyId] as const

/** 删除线索的后果说明：附件是 CASCADE，删线索就连附件一起没了 */
function clueDeleteDescription(clue: PropertyClue): string {
  const attachments = clue.attachments.length
  return `「${clueTypeLabel(clue)}」${attachments > 0 ? `及其中 ${attachments} 个附件` : ''}会一起删除，无法恢复。`
}

export function PropertyCluesPanel({
  partyId,
  onChanged,
}: {
  partyId: number
  /** 线索增 / 改 / 删成功后调（父级据此刷新 relations 里的条数） */
  onChanged?: () => void
}) {
  const queryClient = useQueryClient()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<PropertyClue | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<PropertyClue | null>(null)
  const [attachmentTarget, setAttachmentTarget] = useState<PropertyClueAttachment | null>(null)

  const clues = useQuery({
    queryKey: propertyCluesKey(partyId),
    queryFn: ({ signal }) => listPropertyClues(partyId, signal),
  })

  const refreshList = useCallback(
    () => void queryClient.invalidateQueries({ queryKey: propertyCluesKey(partyId) }),
    [queryClient, partyId],
  )
  const refreshClues = useCallback(() => {
    refreshList()
    onChanged?.()
  }, [refreshList, onChanged])

  const removeClue = useMutation({
    mutationFn: (clueId: number) => deletePropertyClue(clueId),
    onSuccess: () => {
      toast.success('线索已删除')
      refreshClues()
    },
    onError: (err) => toast.error(errMessage(err, '删除失败，请稍后重试')),
    onSettled: () => setDeleteTarget(null),
  })

  const removeAttachment = useMutation({
    mutationFn: (attachmentId: number) => deleteClueAttachment(attachmentId),
    onSuccess: () => {
      toast.success('附件已删除')
      refreshList()
    },
    onError: (err) => toast.error(errMessage(err, '附件删除失败，请稍后重试')),
    onSettled: () => setAttachmentTarget(null),
  })

  /** 上传只支持单文件（后端一次一个 file），在途时按线索 id 只灰掉对应那一行 */
  const upload = useMutation({
    mutationFn: ({ clueId, file }: { clueId: number; file: File }) => uploadClueAttachment(clueId, file),
    onSuccess: (attachment) => {
      toast.success(`已上传 ${attachment.file_name}`)
      refreshList()
    },
    onError: (err) => toast.error(errMessage(err, '附件上传失败，请稍后重试')),
  })

  const rows = clues.data ?? []

  const closeForm = () => {
    setDialogOpen(false)
    setEditing(null)
  }

  return (
    <div>
      {/* 新建 / 编辑就地把 tab 内容换成表单：不再弹第二个窗口压在这个抽屉上 */}
      {dialogOpen ? (
        <div className="px-4 py-3">
          <PropertyClueForm
            key={editing?.id ?? 'new'}
            partyId={partyId}
            clue={editing}
            onClose={closeForm}
            onSaved={refreshClues}
          />
        </div>
      ) : (
      <>
        <div className="flex items-center justify-between gap-2 px-4 pt-2.5 pb-1.5">
          <span className="text-meta text-muted-foreground tabular-nums">
            {clues.data ? `${rows.length} 条线索` : null}
          </span>
          <Button
            type="button"
            size="xs"
            variant="outline"
            onClick={() => {
              setEditing(null)
              setDialogOpen(true)
            }}
          >
            <Plus className="size-3" />
            新建线索
          </Button>
        </div>

        {clues.isPending ? (
          <LoadingBlock size="sm" text="正在加载财产线索…" />
        ) : clues.error ? (
          <ErrorBlock error={clues.error} onRetry={() => void clues.refetch()} />
        ) : rows.length === 0 ? (
          <EmptyBlock className="py-10">还没有财产线索</EmptyBlock>
        ) : (
          <ul className="divide-y divide-border-light">
            {rows.map((clue) => (
              <PropertyClueRow
                key={clue.id}
                clue={clue}
                uploading={upload.isPending && upload.variables?.clueId === clue.id}
                onEdit={() => {
                  setEditing(clue)
                  setDialogOpen(true)
                }}
                onDelete={() => setDeleteTarget(clue)}
                onUpload={(file) => upload.mutate({ clueId: clue.id, file })}
                onDeleteAttachment={setAttachmentTarget}
              />
            ))}
          </ul>
        )}
      </>
      )}

      <ConfirmDialog
        open={deleteTarget != null}
        onOpenChange={(next) => {
          if (!next) setDeleteTarget(null)
        }}
        title="删除这条财产线索？"
        description={deleteTarget ? clueDeleteDescription(deleteTarget) : ''}
        confirmText="删除"
        tone="destructive"
        pending={removeClue.isPending}
        onConfirm={() => {
          if (deleteTarget) removeClue.mutate(deleteTarget.id)
        }}
      />

      <ConfirmDialog
        open={attachmentTarget != null}
        onOpenChange={(next) => {
          if (!next) setAttachmentTarget(null)
        }}
        title="删除这个附件？"
        description={attachmentTarget ? `「${attachmentTarget.file_name}」删除后无法恢复。` : ''}
        confirmText="删除"
        tone="destructive"
        pending={removeAttachment.isPending}
        onConfirm={() => {
          if (attachmentTarget) removeAttachment.mutate(attachmentTarget.id)
        }}
      />
    </div>
  )
}
