/**
 * 证件档案的写操作层：上传 / 删除 / 身份证正反面合成并绑定。
 *
 * 面板（`IdentityDocsPanel`）只拿「在途动作 + 失败文案」做渲染，成功与否由返回的
 * 布尔值决定 toast；失败原因在这里统一走 `errMessage`，避免每个事件处理器各写一遍。
 *
 * 三个动作共用一把在途锁：同一时刻只允许一个写操作。除了按钮防连点，也防止同一
 * `doc_type` 被连续提交两次——后端 `(client, doc_type)` 唯一约束会直接报错。
 */

import { useCallback, useRef, useState } from 'react'

import { errMessage } from '@/lib/errors'

import {
  bindMergedIdentityDoc,
  deleteIdentityDoc,
  mergeIdCardPdf,
  uploadIdentityDoc,
} from '../../api'
import type { MergeIdCardResult } from '../../types'

export type IdentityDocAction = 'upload' | 'merge' | 'delete'

export interface IdentityDocsWriteState {
  /** 当前在途动作；null = 空闲。所有写按钮据此禁用 */
  pending: IdentityDocAction | null
  /** 正在删除的证件 id（只用于给对应行显示「删除中…」） */
  deletingId: number | null
  uploadError: string | null
  mergeError: string | null
  deleteError: string | null
  /** 自动找边失败的后端原始结果（含两张临时图 URL）；成功或换图时清空 */
  mergeDetectFailure: MergeIdCardResult | null
  upload: (docType: string, file: File) => Promise<boolean>
  merge: (front: File, back: File) => Promise<boolean>
  remove: (docId: number) => Promise<boolean>
  clearMergeDetectFailure: () => void
}

export function useIdentityDocs({
  partyId,
  onChanged,
}: {
  partyId: number
  onChanged: () => void
}): IdentityDocsWriteState {
  const [pending, setPending] = useState<IdentityDocAction | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [mergeError, setMergeError] = useState<string | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [mergeDetectFailure, setMergeDetectFailure] = useState<MergeIdCardResult | null>(null)
  // state 更新是异步的：同一 tick 连点两次时 `pending` 还是旧值，挡不住第二次请求
  const inFlight = useRef(false)

  const upload = useCallback(
    async (docType: string, file: File): Promise<boolean> => {
      if (inFlight.current) return false
      inFlight.current = true
      setPending('upload')
      setUploadError(null)
      try {
        const result = await uploadIdentityDoc(partyId, file, docType)
        if (!result.success) {
          setUploadError(result.message || result.error || '上传失败，请重试')
          return false
        }
        onChanged()
        return true
      } catch (e) {
        setUploadError(errMessage(e, '上传失败，请重试'))
        return false
      } finally {
        inFlight.current = false
        setPending(null)
      }
    },
    [onChanged, partyId],
  )

  const merge = useCallback(
    async (front: File, back: File): Promise<boolean> => {
      if (inFlight.current) return false
      inFlight.current = true
      setPending('merge')
      setMergeError(null)
      setMergeDetectFailure(null)
      try {
        const result = await mergeIdCardPdf(front, back)
        if (!result.success) {
          // 自动找边失败不是通用错误：后端回了两张临时图，面板要就地给重拍提示
          if (result.error === 'AUTO_DETECT_FAILED') setMergeDetectFailure(result)
          else setMergeError(result.message || result.error || '合成失败，请重试')
          return false
        }
        if (!result.pdf_path) {
          setMergeError('后端没有返回 PDF 路径，请重试')
          return false
        }
        const bound = await bindMergedIdentityDoc({ client_id: partyId, pdf_path: result.pdf_path })
        if (!bound.success) {
          setMergeError(bound.message || bound.error || '合成件归档失败，请重试')
          return false
        }
        onChanged()
        return true
      } catch (e) {
        setMergeError(errMessage(e, '合成失败，请重试'))
        return false
      } finally {
        inFlight.current = false
        setPending(null)
      }
    },
    [onChanged, partyId],
  )

  const remove = useCallback(
    async (docId: number): Promise<boolean> => {
      if (inFlight.current) return false
      inFlight.current = true
      setPending('delete')
      setDeletingId(docId)
      setDeleteError(null)
      try {
        await deleteIdentityDoc(docId)
        onChanged()
        return true
      } catch (e) {
        setDeleteError(errMessage(e, '删除失败，请重试'))
        return false
      } finally {
        inFlight.current = false
        setPending(null)
        setDeletingId(null)
      }
    },
    [onChanged],
  )

  const clearMergeDetectFailure = useCallback(() => setMergeDetectFailure(null), [])

  return {
    pending,
    deletingId,
    uploadError,
    mergeError,
    deleteError,
    mergeDetectFailure,
    upload,
    merge,
    remove,
    clearMergeDetectFailure,
  }
}
