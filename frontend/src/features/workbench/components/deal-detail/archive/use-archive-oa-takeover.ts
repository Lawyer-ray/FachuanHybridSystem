import { useState } from 'react'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import { startArchiveTakeover } from '../../../api'

/**
 * 归档页远程接管：调 `archive-takeover` 建无头预填会话，拿到 session 即弹
 * BrowserTakeoverDialog 让律师接管（核对小结/补附件并自己保存）。
 *
 * 从 `use-archive-checklist.ts` 拆出（该文件已到 450 行 lint 红线）；用 `busy` 槽位
 * 与 toast.error 报失败，**不弹成功 toast**（弹窗本身就是结果）。
 */
export function useArchiveOATakeover(
  contractId: number,
  busy: string | null,
  setBusy: (v: string | null) => void,
) {
  const [archiveTakeover, setArchiveTakeover] = useState<{ sessionId: string; url: string } | null>(null)

  async function openOA() {
    if (busy) {
      toast.error('上一个操作还在进行中，请稍候再试')
      return
    }
    setBusy('open-oa')
    try {
      const r = await startArchiveTakeover(contractId)
      if (r.session_id) setArchiveTakeover({ sessionId: r.session_id, url: r.url })
    } catch (e) {
      toast.error(errMessage(e, '打开 OA 失败'), { duration: 8000 })
    } finally {
      setBusy(null)
    }
  }

  return { archiveTakeover, dismissArchiveTakeover: () => setArchiveTakeover(null), openOA }
}
