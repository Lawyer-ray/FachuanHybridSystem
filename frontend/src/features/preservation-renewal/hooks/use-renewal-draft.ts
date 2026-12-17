import { useCallback, useRef, useState } from 'react'

import { errMessage } from '@/lib/errors'

import { extractDraftStream, renderDraftAttached, saveBlob, type RenewalProgress } from '../api'
import type { RenewalDraft } from '../types'

export type RenewalPhase = 'idle' | 'extracting' | 'preview' | 'rendering' | 'error'

export interface UseRenewalDraftResult {
  phase: RenewalPhase
  draft: RenewalDraft | null
  /** 识别阶段与百分比（只有 extracting 时有值） */
  progress: RenewalProgress | null
  error: string | null
  /** 上传并识别；成功进 preview，失败进 error 并保留原因。`caseId` = 关联案件，带了留痕才挂案件 */
  extract: (files: File[], caseId?: number | null) => Promise<void>
  /** 用当前（可能已被编辑过的）草稿生成并下载 */
  render: (draft: RenewalDraft) => Promise<void>
  /** 律师在预览里改字段：直接替换本地草稿，不触发请求 */
  update: (draft: RenewalDraft) => void
  /** 从历史留痕装载一份草稿（不重新识别、不重烧 LLM） */
  load: (draft: RenewalDraft) => void
  reset: () => void
}

/**
 * 续封申请书的两次调用编排：extract → preview → render。
 *
 * 没有轮询：两个端点都是同步返回（渲染几毫秒，抽取靠后端超时兜住），所以不需要
 * `usePollSession` 那套会话号守卫；但仍然用 `sessionRef` 挡住「上一个请求的响应晚于
 * 下一次提交」——律师连点两次上传时，先到的那份草稿会把后到的覆盖掉。
 */
export function useRenewalDraft(): UseRenewalDraftResult {
  const [phase, setPhase] = useState<RenewalPhase>('idle')
  const [draft, setDraft] = useState<RenewalDraft | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [progress, setProgress] = useState<RenewalProgress | null>(null)
  const sessionRef = useRef(0)
  //: 本次识别的原件，生成时贴在 docx 文末；律师关掉弹窗再生成也要能带上，所以放 ref 不放 state
  const filesRef = useRef<File[]>([])
  //: 识别那条留痕的行 id；生成时回传，历史里就一行（已识别 → 已生成）而不是两行
  const recordIdRef = useRef<number | null>(null)

  const extract = useCallback(async (files: File[], caseId?: number | null) => {
    const session = ++sessionRef.current
    setPhase('extracting')
    setError(null)
    setProgress({ stage: '上传文书…', percent: 2 })
    try {
      // 关联案件只在识别这一拍有效：它决定留痕挂哪个案件，生成时不再回查，
      // 所以 caseId 不需要存 ref
      const result = await extractDraftStream(
        files,
        (next) => {
          if (session === sessionRef.current) setProgress(next)
        },
        caseId,
      )
      if (session !== sessionRef.current) return
      // 原件、留痕 id、草稿必须一起更新：失败时保留上一份成功的完整快照，
      // 否则旧草稿会配上新批次原件与旧 recordId
      filesRef.current = files
      recordIdRef.current = result.recordId
      setDraft(result.draft)
      setProgress(null)
      setPhase('preview')
    } catch (err) {
      if (session !== sessionRef.current) return
      setError(errMessage(err, '识别失败，请重试'))
      setProgress(null)
      setPhase('error')
    }
  }, [])

  const render = useCallback(async (current: RenewalDraft) => {
    const session = ++sessionRef.current
    setPhase('rendering')
    setError(null)
    try {
      const blob = await renderDraftAttached(current, filesRef.current, recordIdRef.current)
      if (session !== sessionRef.current) return
      saveBlob(blob, filenameFor(current))
      setPhase('preview')
    } catch (err) {
      if (session !== sessionRef.current) return
      setError(errMessage(err, '生成失败，请重试'))
      setPhase('error')
    }
  }, [])

  const update = useCallback((next: RenewalDraft) => {
    setDraft(next)
  }, [])

  const load = useCallback((next: RenewalDraft) => {
    sessionRef.current += 1
    // 历史记录里没有原件（当时只存了摘要），所以重新生成时不会带附录——这一点在 UI 上会提示
    filesRef.current = []
    recordIdRef.current = null
    setDraft(next)
    setError(null)
    setPhase('preview')
  }, [])

  const reset = useCallback(() => {
    sessionRef.current += 1
    filesRef.current = []
    recordIdRef.current = null
    setPhase('idle')
    setDraft(null)
    setError(null)
    setProgress(null)
  }, [])

  return { phase, draft, error, progress, extract, render, update, load, reset }
}

/** 前端本地文件名的兜底：后端 `Content-Disposition` 里的名字优先，但 Blob 下载走不到它。 */
function filenameFor(draft: RenewalDraft): string {
  const applicant = draft.applicant.name.trim() || '申请人'
  const today = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${today.getFullYear()}${pad(today.getMonth() + 1)}${pad(today.getDate())}`
  return `续封申请书（${applicant}）V1_${stamp}.docx`
}
