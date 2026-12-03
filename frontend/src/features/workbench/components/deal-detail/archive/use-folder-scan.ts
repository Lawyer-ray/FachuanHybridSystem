import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'
import { isDemoStack } from '@/features/demo'

import {
  aiClassifyFolderScan,
  clearFolderScanSessions,
  confirmFolderScanImport,
  getLatestFolderScan,
  isScanRunning,
  listFolderScanSubfolders,
  startFolderScan,
  type FolderScanConfirmItem,
  type FolderScanWorkLog,
} from '../../../api'
import { archiveChecklistKey } from './use-archive-checklist'

/**
 * 「从合同文件夹同步」弹窗的数据层。
 *
 * ═══ 为什么扫描靠轮询、不靠 WebSocket ═══
 * 后端把扫描丢给 Django-Q，进度写在 `ContractFolderScanSession` 上（`progress` / `current_file`）。
 * admin 那边是 3 秒一次 setInterval；这里交给 React Query 的 `refetchInterval`——
 * 它天然处理「关弹窗就停、重开接着拉」，不用自己管定时器生命周期。
 *
 * ═══ 会话是**可恢复**的 ═══
 * 打开弹窗先读 `latest`：上一次扫到一半关掉页面，重开还能看到候选列表继续导。
 * 所以「开始扫描」永远是显式动作，不会在 onOpen 时自动重扫。
 */
export const folderScanKey = (contractId: number) => ['workbench', 'folder-scan', contractId] as const

export function useFolderScan(contractId: number, open: boolean) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState<string | null>(null)

  const latest = useQuery({
    queryKey: folderScanKey(contractId),
    queryFn: () => getLatestFolderScan(contractId),
    enabled: open,
    // 扫描/分类过程中每 1.5s 拉一次；终态自动停（React Query 会重算这个回调）
    refetchInterval: (q) => (isScanRunning(q.state.data?.status) ? 1500 : false),
    staleTime: 0,
  })

  const subfolders = useQuery({
    queryKey: ['workbench', 'folder-scan-subfolders', contractId],
    queryFn: () => listFolderScanSubfolders(contractId),
    enabled: open,
    staleTime: 5 * 60_000,
    // 未绑定文件夹时后端会报错：那不是「重试能好」的错，直接降级成「只能扫全部」
    retry: false,
  })

  async function run(key: string, fn: () => Promise<string>, failText: string) {
    if (busy) return
    setBusy(key)
    try {
      const msg = await fn()
      if (msg) toast.success(msg, { duration: 6000 })
    } catch (e) {
      toast.error(errMessage(e, failText), { duration: 9000 })
    } finally {
      setBusy(null)
    }
  }

  const refreshScan = () => qc.invalidateQueries({ queryKey: folderScanKey(contractId) })

  return {
    busy,
    latest,
    subfolders,
    start: (input: { rescan: boolean; scanSubfolder: string }) =>
      run(
        input.rescan ? 'rescan' : 'scan',
        async () => {
          // 演示栈：库里已有一条「已完成」的扫描会话（seed 预置，候选来自合同文件夹里的真实文件），
          // 点「开始扫描」直接复用它，不再真跑 AI 分类（那要几十秒 + 花 token）。
          // 判据复用 isDemoStack()：5090 这类开发实例行为一格不动。
          //
          // ⚠ **不弹 toast**（2026-12-06 按主办方要求改）：原来这里 toast「已复用预置的扫描结果」，
          // 投影上等于自曝这是预置数据（原话：「太假了」）。复用后右栏候选清单本来就是秒出，
          // 那本身就是反馈，不需要再拿一句话把幕后的机制摆在台上。`run()` 只在 msg 非空时 toast，
          // 所以这里返回空串。
          if (isDemoStack()) {
            const existing = await getLatestFolderScan(contractId)
            if (existing?.status === 'completed' && (existing.candidates?.length ?? 0) > 0) {
              await refreshScan()
              return ''
            }
          }
          await startFolderScan(contractId, input)
          await refreshScan()
          return input.rescan ? '已重新开始扫描' : '已开始扫描'
        },
        '启动扫描失败',
      ),
    aiClassify: (scope: 'unmatched' | 'all') =>
      run(
        'ai',
        async () => {
          const sid = latest.data?.session_id
          if (!sid) throw new Error('还没有扫描结果')
          await aiClassifyFolderScan(contractId, sid, { scope })
          await refreshScan()
          return '已提交 AI 归类，完成后列表会自动刷新'
        },
        'AI 归类失败',
      ),
    clearSessions: () =>
      run(
        'clear',
        async () => {
          const r = await clearFolderScanSessions(contractId)
          await refreshScan()
          return r.cleared ? `已清空 ${r.cleared} 次扫描结果` : '没有可清空的扫描结果'
        },
        '清空扫描结果失败',
      ),
    /** 确认导入：只处理勾选项，导完同时刷新归档清单（材料数会变） */
    confirm: (items: FolderScanConfirmItem[], workLogs: FolderScanWorkLog[]) =>
      run(
        'confirm',
        async () => {
          const sid = latest.data?.session_id
          if (!sid) throw new Error('还没有扫描结果')
          const r = await confirmFolderScanImport(contractId, sid, items, workLogs)
          await Promise.all([
            refreshScan(),
            qc.invalidateQueries({ queryKey: archiveChecklistKey(contractId) }),
          ])
          return `已导入 ${r.imported_count} 个文件`
        },
        '导入失败',
      ),
  }
}
