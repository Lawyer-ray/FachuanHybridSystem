/**
 * 演示专用的「真上传」：把 `public/` 下那份 45 页扫描件当成一次真拖拽送进收件箱。
 *
 * ## 为什么单独一个文件
 *
 * 从 `useActor.ts` 拆出来（那里贴着 450 行硬红线）：这里是**和世界打交道的一次 IO**，
 * 与「谁演哪一拍」的编排无关，而编排才是 actor 的职责。
 *
 * ## 为什么走 `fetch` 而不是复用 `inboxApi`
 *
 * actor 属于 demo feature，跨 feature 引 `features/material-prep/api` 会踩仓库
 * 「禁止跨 feature 深路径 import」的红线；这里只借共享的 `getAccessToken()`，
 * URL 与字段名照抄 `inbox-packs.ts`（`messages/upload` + `files`）。
 *
 * ## 失败就往回退
 *
 * 返回 `null`：演示里宁可少演一次上传，也不能把整幕卡死（调用方只记一条 note 就跳过）。
 */

import { getAccessToken } from '@/lib/token'

export async function uploadDemoPdf(
  fileUrl: string,
  filename: string,
  subject: string | undefined,
  alive: () => boolean,
): Promise<number | null> {
  try {
    const res = await fetch(fileUrl)
    if (!res.ok) return null
    const blob = await res.blob()
    if (!alive()) return null
    const form = new FormData()
    form.append('files', new File([blob], filename, { type: 'application/pdf' }))
    if (subject) form.append('subject', subject)
    const token = getAccessToken()
    const created = await fetch('/api/v1/inbox/messages/upload', {
      method: 'POST',
      body: form,
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    })
    if (!created.ok) return null
    const data = (await created.json()) as { id?: number; data?: { id?: number } }
    return data.id ?? data.data?.id ?? null
  } catch {
    return null
  }
}
