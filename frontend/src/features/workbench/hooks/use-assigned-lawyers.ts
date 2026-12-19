import { useQuery } from '@tanstack/react-query'

import { listLawyers } from '../api'
import type { ContractListItem } from '../types'

/** 只取当前可见合同中的指派人。相同集合即使顺序不同也复用同一缓存。 */
export function useAssignedLawyers(contracts: ContractListItem[]) {
  const ids = [...new Set(contracts.flatMap((c) => c.assignments.map((a) => a.lawyer_id)))].sort((a, b) => a - b)
  return useQuery({
    queryKey: ['workbench', 'lawyers', 'assigned', ids],
    queryFn: ({ signal }) => listLawyers({ ids, signal }),
    enabled: ids.length > 0,
    staleTime: 60_000,
  })
}
