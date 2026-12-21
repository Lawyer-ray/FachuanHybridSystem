import { useEffect, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'

import { useToday } from '@/hooks/use-today'
import { errMessage } from '@/lib/errors'

import { getCaseDetail, getContract, listCasesByContract, listRemindersByCase } from '../../api'
import { buildDealCases, buildDeals } from '../../domain'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { DealCase, ReminderOut, WorkbenchDeal } from '../../types'

/**
 * 案件独立页（`/cases/:id`）的数据编排：
 * - 案件本体 `GET /cases/cases/{id}`（CaseOut 全量：当事人 / 律师 / 日志 / 案号 / 法院 / 联系人）；
 * - 所属合同（有 contract_id 时）→ 项目名、状态与 `deal.lit`（办理抽屉与「返回项目」用）；
 * - 同合同其他案件（项目内导航，不混入本页数据）；
 * - 案件直挂提醒（期限，`/reminders/list?case_id=`）。
 *
 * 孤案（contract_id 为空，库里有 2 个）不阻断页面：合同相关查询全部 `enabled: false`，
 * 页面按「无所属项目」降级展示。
 */
export function useCaseDetail(rawId: string | undefined) {
  const caseId = Number(rawId)
  const valid = Number.isInteger(caseId) && caseId > 0

  const caseQ = useQuery({
    queryKey: workbenchKeys.caseDetail(caseId),
    queryFn: () => getCaseDetail(caseId),
    enabled: valid,
    staleTime: 60_000,
  })
  const raw = caseQ.data ?? null
  const contractId = raw?.contract_id ?? null

  const contractQ = useQuery({
    queryKey: workbenchKeys.contract(contractId ?? 0),
    queryFn: () => getContract(contractId as number),
    enabled: contractId != null,
    staleTime: 60_000,
  })
  const siblingsQ = useQuery({
    queryKey: workbenchKeys.contractCases(contractId ?? 0),
    queryFn: () => listCasesByContract(contractId as number),
    enabled: contractId != null,
    staleTime: 60_000,
  })
  const remindersQ = useQuery({
    queryKey: workbenchKeys.caseReminders(caseId, [caseId]),
    queryFn: () => listRemindersByCase(caseId),
    enabled: valid,
    staleTime: 60_000,
  })

  const today = useToday()
  const dealCase = useMemo<DealCase | null>(
    () => (raw ? (buildDealCases([raw], today)[0] ?? null) : null),
    [raw, today],
  )
  const siblings = useMemo<DealCase[]>(
    () => (siblingsQ.data ? buildDealCases(siblingsQ.data, today) : []),
    [siblingsQ.data, today],
  )
  const deal = useMemo<WorkbenchDeal | null>(() => {
    const contract = contractQ.data
    if (!contract) return null
    return buildDeals([contract], [], today)[0] ?? null
  }, [contractQ.data, today])

  const reminders: ReminderOut[] = remindersQ.data ?? []
  const contractReminders = contractQ.data?.reminders ?? []

  return {
    caseId,
    valid,
    raw,
    dealCase,
    siblings,
    deal,
    contract: contractQ.data ?? null,
    contractId,
    contractName: deal?.client || contractQ.data?.name || (contractId != null ? `项目 #${contractId}` : ''),
    reminders,
    contractReminders,
    today,
    isLoading: valid && (caseQ.isPending || (contractId != null && contractQ.isPending)),
    error: caseQ.error ? errMessage(caseQ.error, '案件加载失败') : null,
    refetch: () => {
      void caseQ.refetch({ cancelRefetch: false })
      void remindersQ.refetch({ cancelRefetch: false })
      if (contractId != null) {
        void contractQ.refetch({ cancelRefetch: false })
        void siblingsQ.refetch({ cancelRefetch: false })
      }
    },
  }
}

/**
 * 案件独立页的助手上下文绑定：进页把全局助手绑到「本案」（`origin: 'case'`），
 * 离页解除。与 `useDealCopilotContext` 同一套边界（只退出自己绑的那个案件），
 * 避免快速切换案件时新旧 effect 交错把新绑定清掉。
 */
export function useCaseCopilotContext(
  raw: { id?: number | null; name: string } | null | undefined,
) {
  useEffect(() => {
    if (!raw?.id) return
    const id = raw.id
    let cancelled = false
    void import('@/features/copilot/store').then((m) => {
      if (cancelled) return
      const st = m.useCopilot.getState()
      st.setPageHint(`案件详情 · ${raw.name}（case_id=${id}）`)
      void st.enterContext({ origin: 'case', refId: id, title: raw.name })
    })
    return () => {
      cancelled = true
      void import('@/features/copilot/store').then((m) => {
        const st = m.useCopilot.getState()
        if (st.context?.origin === 'case' && st.context.refId === id) void st.exitContext()
      })
    }
  }, [raw?.id, raw?.name])
}
