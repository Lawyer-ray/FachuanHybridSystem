import { useCallback, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import {
  createContractLog,
  createFolderEntry,
  deleteContractLog,
  listContractLogs,
  listFolderEntries,
  updateContractLog,
  uploadFolderFiles,
  type ContractLogRow,
} from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { byDateDescThenTitle } from './service-items'
import type { ServiceItem } from './ServiceItemStream'

/**
 * 常法「记事项」：一条日志 + 往来素材落到「邮件往来」。
 *
 * **为什么不建办案目录**：实测 124 个办案子目录里只有 2 个是空的——律师只在
 * **有产物**时才建夹。为"记一笔"自动建夹只会把命名台账冲成空夹洪水，所以：
 *
 * - 事项本身 → 一条 `ContractLog`（与诉讼的 `CaseLog` 同构）；
 * - 客户发来的合同/邮件/截图 → 合同根下的「邮件往来」目录里再按
 *   `<日期>-<事项名>` 分一层（**第一次记事项时才建这个目录**）；
 * - 律师自己做出来的产物 → 仍由律师自己建在办案下。
 *
 * 目录名口径与律师手写的一致（`2026.04.27-草拟付款确认书`），所以这些子目录
 * 之后也能被诉讼那套「邮件往来扫描导入」直接认出来。
 */

const LOGS_KEY = (contractId: number) => ['workbench', 'contract-logs', contractId] as const

/** 邮件往来目录名（各人前面序号不同：`4-邮件往来` / `5-邮件往来` 都见过） */
const MAIL_FOLDER = /邮件往来/

function safeName(raw: string): string {
  return raw.replace(/[/\\:*?"<>|]/g, '-').replace(/\s+/g, ' ').trim() || '未命名事项'
}

/** 合同根下挑出「邮件往来」目录；没有就按根层最大序号 +1 建一个 */
async function ensureMailFolder(contractId: number): Promise<string> {
  const roots = await listFolderEntries('contract', contractId, '')
  const folders = roots.folders ?? []
  const hit = folders.find((f) => MAIL_FOLDER.test(f.name))
  if (hit) return hit.subpath
  const used = folders
    .map((f) => Number((/^(\d{1,2})\s*[-.、_]/.exec(f.name) ?? [])[1] ?? Number.NaN))
    .filter((n) => Number.isFinite(n))
  const next = (used.length > 0 ? Math.max(...used) : 0) + 1
  const name = `${next}-邮件往来`
  await createFolderEntry('contract', contractId, '', name)
  return name
}

export function useContractLogs(contractId: number | null) {
  const qc = useQueryClient()
  const [saving, setSaving] = useState(false)

  const query = useQuery({
    queryKey: LOGS_KEY(contractId ?? 0),
    queryFn: () => listContractLogs(contractId!),
    enabled: contractId !== null,
    staleTime: 30_000,
    retry: false,
  })

  const logs = useMemo(() => query.data ?? [], [query.data])

  const add = useCallback(
    async (input: { date: string; title: string; content: string; files: File[] }) => {
      if (contractId === null) return
      const title = input.title.trim()
      if (!title) {
        toast.error('事项不能为空')
        return
      }
      setSaving(true)
      try {
        const mailDir = await ensureMailFolder(contractId)
        let source = ''
        if (input.files.length > 0) {
          const leaf = `${input.date}-${safeName(title)}`
          const sub = `${mailDir}/${leaf}`
          try {
            await createFolderEntry('contract', contractId, mailDir, leaf)
          } catch {
            /* 同名已存在：直接往里传（同日同名的第二次记事项） */
          }
          await uploadFolderFiles('contract', contractId, sub, input.files)
          source = sub
        }
        await createContractLog(contractId, {
          event_date: input.date,
          title,
          content: input.content.trim(),
          source_subfolder: source,
        })
        void qc.invalidateQueries({ queryKey: LOGS_KEY(contractId) })
        void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries('contract', contractId) })
        toast.success('已记事项', {
          description: input.files.length > 0 ? `${input.files.length} 份往来素材已放进「${mailDir}」` : undefined,
        })
      } catch (e) {
        toast.error('记事项失败', { description: errMessage(e, '请稍后重试') })
      } finally {
        setSaving(false)
      }
    },
    [contractId, qc],
  )

  /** 改一条：只改日期/事项/内容，磁盘上的往来素材不动 */
  const update = useCallback(
    async (id: number, input: { date: string; title: string; content: string }) => {
      if (contractId === null) return
      const title = input.title.trim()
      if (!title) {
        toast.error('事项不能为空')
        return
      }
      setSaving(true)
      try {
        await updateContractLog(contractId, id, { event_date: input.date, title, content: input.content.trim() })
        void qc.invalidateQueries({ queryKey: LOGS_KEY(contractId) })
        toast.success('事项已改')
      } catch (e) {
        toast.error('修改失败', { description: errMessage(e, '请稍后重试') })
      } finally {
        setSaving(false)
      }
    },
    [contractId, qc],
  )

  /** 删一条：**只删记录**（磁盘上的往来素材留在「邮件往来」里） */
  const remove = useCallback(
    async (id: number) => {
      if (contractId === null) return
      try {
        await deleteContractLog(contractId, id)
        void qc.invalidateQueries({ queryKey: LOGS_KEY(contractId) })
        toast.success('事项已删', { description: '磁盘上的往来素材没有动' })
      } catch (e) {
        toast.error('删除失败', { description: errMessage(e, '请稍后重试') })
      }
    },
    [contractId, qc],
  )

  return {
    logs,
    isLoading: query.isLoading,
    saving,
    add,
    update,
    remove,
    /** 日志 → 事项流的一行（与目录派生的事项同形，按日期倒序混排） */
    items: useMemo(() => logsToItems(logs), [logs]),
  }
}

/** 日志 → 事项流行。`kind` 用「事项」把"记的一笔"与"有产的活"分开显示 */
export function logsToItems(logs: ContractLogRow[]): ServiceItem[] {
  return logs
    .map<ServiceItem>((l) => ({
      date: l.event_date,
      kind: '事项',
      title: l.title,
      detail: l.content || undefined,
      subpath: l.source_subfolder || undefined,
      fileCount: l.source_subfolder ? 1 : 0,
      status: 'done',
    }))
    .sort(byDateDescThenTitle)
}
