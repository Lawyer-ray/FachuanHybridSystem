import { useQuery } from '@tanstack/react-query'

import { auditEvidenceList } from '../api'
import { evidenceKeys } from './query-keys'

/**
 * 单张清单的审计结果（红/黄计数 + 逐条发现）。
 *
 * `staleTime: 0` 同 use-evidence-lists：全局已关 `refetchOnWindowFocus`，这里只保证
 * 每次挂载重拉（切页签回来会重拉一次）；后台合并任务不追踪，明细一改靠本页 invalidate。
 */
export function useEvidenceAudit(listId: number) {
  return useQuery({
    queryKey: evidenceKeys.audit(listId),
    queryFn: ({ signal }) => auditEvidenceList(listId, signal),
    staleTime: 0,
  })
}
