import { useState } from 'react'
import { Download } from 'lucide-react'
import { toast } from 'sonner'

import { API_BASE_URL } from '@/lib/api'
import { hasTicket, withDownloadTicket } from '@/lib/download-ticket'
import { useCopilot } from '../store'

const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i

/** 不信任工具返回的 URL；只按当前会话和校验后的标识换一次性票据。 */
export function AttachmentDownload({ attachmentId, label }: { attachmentId: string; label: string }) {
  const sessionId = useCopilot((s) => s.sessionId)
  const [busy, setBusy] = useState(false)
  if (!sessionId || !uuid.test(sessionId) || !uuid.test(attachmentId)) return null
  const download = async () => {
    setBusy(true)
    try {
      const path = `${API_BASE_URL}/agent/sessions/${sessionId}/attachments/${attachmentId}/download`
      const href = await withDownloadTicket(path)
      if (!hasTicket(href)) throw new Error('ticket')
      const response = await fetch(href, { cache: 'no-store', redirect: 'error' })
      if (!response.ok || !response.headers.get('content-disposition')?.startsWith('attachment')) throw new Error('download')
      const blob = await response.blob()
      const anchor = document.createElement('a')
      const disposition = response.headers.get('content-disposition') ?? ''
      const encoded = /filename\*=utf-8''([^;]+)/i.exec(disposition)?.[1]
      anchor.download = encoded ? decodeURIComponent(encoded) : /filename="([^"]+)"/.exec(disposition)?.[1] || '文书'
      anchor.href = URL.createObjectURL(blob)
      anchor.click()
      window.setTimeout(() => URL.revokeObjectURL(anchor.href), 30_000)
    } catch {
      toast.error('下载失败，请确认文件仍可用后重试')
    } finally {
      setBusy(false)
    }
  }
  return <button className="mt-1 flex max-w-full items-center gap-1 rounded-ctl border border-border bg-card px-2 py-1 text-small hover:bg-secondary"
    type="button" onClick={() => void download()} disabled={busy}>
    <Download className="h-3 w-3 shrink-0" aria-hidden />
    <span className="truncate">{busy ? '正在下载…' : label}</span>
  </button>
}
