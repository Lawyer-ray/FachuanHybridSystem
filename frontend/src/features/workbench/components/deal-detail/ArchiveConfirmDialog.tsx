import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { errMessage } from '@/lib/errors'

import { confirmArchive } from '../../api'
import { refetchContractAndCases } from './refetch-contract'

/**
 * 归档二次确认（抽屉里**唯一不可逆**的动作）。
 *
 * ═══ 为什么单独一个文件 ═══
 * 项目状态改成「已归档」+ 名下所有在办案件一并结案，改回「在办」不会重开。
 * 确认文案与失败处理都该和另外三行的「提交 / 轮询」分开读。
 *
 * ═══ 为什么打 `/archive/confirm` 而不是 `PUT /contracts/{id}` ═══
 * 后者只改合同那一行的 status；`confirm_archive`（admin「确认归档」按钮走的同一个
 * service）才会**连带把案件结案**。曾用 PUT 实现过，结果是「合同已归档、案件还在办」。
 */
export function ArchiveConfirmDialog({
  open,
  onOpenChange,
  contractId,
  onArchived,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  contractId: number
  /** 归档成功：调用方负责刷新合同/案件，并关掉抽屉 */
  onArchived: () => void
}) {
  const qc = useQueryClient()
  const [archiving, setArchiving] = useState(false)
  useEffect(() => {
    if (!open) setArchiving(false)
  }, [open])

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>确认归档这个项目？</AlertDialogTitle>
          <AlertDialogDescription>
            归档会把项目状态改成「已归档」，该项目下所有在办案件会一并结案；改回「在办」不会自动重开。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction
            disabled={archiving}
            onClick={() => {
              setArchiving(true)
              void confirmArchive(contractId)
                .then(() => {
                  toast.success('项目已归档')
                  refetchContractAndCases(qc, contractId)
                  void qc.invalidateQueries({ queryKey: ['workbench', 'archive-checklist', contractId] })
                  onArchived()
                })
                .catch((e) => toast.error(errMessage(e, '归档失败'), { duration: 8000 }))
                .finally(() => setArchiving(false))
            }}
          >
            {archiving ? '归档中…' : '确认归档'}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
