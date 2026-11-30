import { useMutation, useQueryClient } from '@tanstack/react-query'

import { createEvidenceItem, deleteEvidenceItem, updateEvidenceItem, uploadEvidenceItemFile } from '../api'
import type { EvidenceItemDraft, EvidenceItemPatch } from '../types'
import { evidenceKeys } from './query-keys'

/** 失效范围要知道「这条明细属于哪张清单、哪个案件」：详情页两个都有，列表页也一样 */
export interface EvidenceMutationScope {
  caseId: number
  listId: number
}

/**
 * 证据明细的四个写操作：新建 / 局部更新 / 删除 / 传（换）文件。
 *
 * 失效范围统一两把 key：明细一变，清单详情（items + 页码）和案件下的清单列表
 * （item_count / total_pages / 审计计数）都会变，只失效一把会让另一处显示旧数。
 *
 * 错误处理：`onError` 刻意留空——错误由调用方 `mutateAsync(...).catch` 弹 toast。
 * 留一个空 onError 是给全局 MutationCache 的抑制标记：`main.tsx` 的兜底只在
 * mutation 没有自己的 onError 时才弹，少了它同一次失败会弹两个 toast。
 */
export function useEvidenceMutations({ caseId, listId }: EvidenceMutationScope) {
  const queryClient = useQueryClient()
  const invalidateList = () => {
    void queryClient.invalidateQueries({ queryKey: evidenceKeys.list(listId) })
    void queryClient.invalidateQueries({ queryKey: evidenceKeys.caseLists(caseId) })
    // 体检结论是现算的：明细一变（含上传文件后页数/名称变化），红黄计数与发现都会变
    void queryClient.invalidateQueries({ queryKey: evidenceKeys.audit(listId) })
  }
  const suppressedError = () => {
    /* 已由调用方处理，刻意留空 */
  }

  const createItem = useMutation({
    mutationFn: (draft: EvidenceItemDraft) => createEvidenceItem(listId, draft),
    onSuccess: invalidateList,
    onError: suppressedError,
  })

  const updateItem = useMutation({
    mutationFn: (input: { itemId: number; patch: EvidenceItemPatch }) =>
      updateEvidenceItem(input.itemId, input.patch),
    onSuccess: invalidateList,
    onError: suppressedError,
  })

  const deleteItem = useMutation({
    mutationFn: (itemId: number) => deleteEvidenceItem(itemId),
    onSuccess: invalidateList,
    onError: suppressedError,
  })

  const uploadItemFile = useMutation({
    mutationFn: (input: { itemId: number; file: File }) => uploadEvidenceItemFile(input.itemId, input.file),
    onSuccess: invalidateList,
    onError: suppressedError,
  })

  return { createItem, updateItem, deleteItem, uploadItemFile }
}
