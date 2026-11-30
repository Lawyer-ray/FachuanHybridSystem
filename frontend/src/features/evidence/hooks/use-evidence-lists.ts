import { useQuery } from '@tanstack/react-query'

import { listCaseEvidenceLists } from '../api'
import { evidenceKeys } from './query-keys'

/**
 * 某案件的全部证据清单（含每张清单的 item_count / total_pages / 审计计数）。
 *
 * `staleTime: 0` 只保证**每次挂载重拉**（切页签回来会重拉一次）：全局已关
 * `refetchOnWindowFocus`，这里不靠焦点事件刷新；它也跟不到后台合并任务——那类
 * 变更由本页写操作自己 invalidate（见 use-evidence-mutations）。
 */
export function useEvidenceLists(caseId: number) {
  return useQuery({
    queryKey: evidenceKeys.caseLists(caseId),
    queryFn: ({ signal }) => listCaseEvidenceLists(caseId, signal),
    staleTime: 0,
  })
}
