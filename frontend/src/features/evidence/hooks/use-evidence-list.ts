import { useQuery } from '@tanstack/react-query'

import { getEvidenceList } from '../api'
import { evidenceKeys } from './query-keys'

/**
 * 单张清单 + 全部明细。
 *
 * `staleTime: 0` 同 use-evidence-lists：全局已关 `refetchOnWindowFocus`，这里只保证
 * 每次挂载重拉（切页签回来会重拉一次），并不能跟后台合并任务。
 */
export function useEvidenceList(listId: number) {
  return useQuery({
    queryKey: evidenceKeys.list(listId),
    queryFn: ({ signal }) => getEvidenceList(listId, signal),
    staleTime: 0,
  })
}
