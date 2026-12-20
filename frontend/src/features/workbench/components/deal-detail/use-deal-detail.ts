import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'

import { useToday } from '@/hooks/use-today'
import { errMessage } from '@/lib/errors'
import { getContract, listRemindersByCase } from '../../api'
import { useAssignedLawyers } from '../../hooks/use-assigned-lawyers'
import { buildDeals } from '../../domain'
import type { ContractReminder, ReminderOut, WorkbenchDeal } from '../../types'
import { useContractCases } from '../../hooks/use-contract-cases'
import { workbenchKeys } from '../../hooks/use-workbench-data'

/**
 * 详情页数据：单合同 + 律师（补证号/律所）+ 该合同案件（与抽屉共用缓存）+ 逐案直挂提醒。
 * 合同和案件并行；只对已取到的指派人和案件 ID 补资料、提醒。
 */
export function useDealDetail(contractId: number | null): {
  deal: WorkbenchDeal | null
  /** 合同直挂提醒（ContractOut.reminders；期限栏三源之一） */
  contractReminders: ContractReminder[]
  cases: ReturnType<typeof useContractCases>['cases']
  /** 案件直挂提醒（开庭多挂这里） */
  caseReminders: ReminderOut[]
  today: Date
  isLoading: boolean
  error: string | null
  casesError: string | null
  refetch: () => void
} {
  const today = useToday()
  const contractQ = useQuery({
    queryKey: workbenchKeys.contract(contractId ?? 0),
    queryFn: () => getContract(contractId as number),
    enabled: contractId != null,
    staleTime: 60_000,
  })
  const lawyersQ = useAssignedLawyers(contractQ.data ? [contractQ.data] : [])
  const casesQ = useContractCases(contractId)

  const caseIds = useMemo(() => casesQ.cases.map((c) => c.id).sort((a, b) => a - b), [casesQ.cases])
  const caseRemQ = useQuery({
    queryKey: workbenchKeys.caseReminders(contractId ?? 0, caseIds),
    queryFn: () => Promise.all(caseIds.map((id) => listRemindersByCase(id))).then((rs) => rs.flat()),
    enabled: contractId != null && caseIds.length > 0,
    staleTime: 60_000,
  })

  const deal = useMemo(() => {
    const contract = contractQ.data
    const lawyers = lawyersQ.data
    if (!contract) return null
    return buildDeals([contract], lawyers ?? [], today)[0] ?? null
  }, [contractQ.data, lawyersQ.data, today])

  return {
    deal,
    contractReminders: contractQ.data?.reminders ?? [],
    cases: casesQ.cases,
    caseReminders: caseRemQ.data ?? [],
    today,
    // 律师表拉不到不阻塞详情（只是缺证号/律所），合同本身失败才是页面级错误
    isLoading: contractId != null && (contractQ.isPending || casesQ.isLoading),
    error: contractQ.error ? errMessage(contractQ.error, '委托加载失败') : null,
    casesError: casesQ.error,
    refetch: () => {
      // cancelRefetch: false —— 连续两次写操作（解除→再关联）会连发刷新，
      // 默认会取消前一次在途请求；取消时机不对就会用旧响应盖掉新数据。
      void contractQ.refetch({ cancelRefetch: false })
      void casesQ.refetch()
    },
  }
}
