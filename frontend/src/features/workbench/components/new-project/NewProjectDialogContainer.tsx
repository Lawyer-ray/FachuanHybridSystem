import { useCallback } from 'react'
import { useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { projectDetail } from '@/app/paths'
import { errMessage } from '@/lib/errors'
import { DEFAULT_STAGES_BY_CASE_TYPE } from '../../contract-enums'
import { createClient, searchCompanies } from '../../api/client-enterprise'
import { checkConflicts } from '../../api/conflict'
import { draftFeeClause } from '../../api/fee-clause'
import { createProject, currentLawyerId } from '../../api/project'
import type { CreateClientInput, PartyRole } from './PartyChips'
import type { FeeClauseDraftInput } from './FeeClauseField'
import { NewProjectDialog, type NewProjectPayload, type NewProjectPrefill } from './NewProjectDialog'

/**
 * 新建项目对话框的**接线层**：把纯展示的 `NewProjectDialog` 接到真实接口上。
 *
 * ═══ 为什么拆成「组件 + 容器」 ═══
 * 弹窗本体（解析、chips、类型、收费条款）全是纯交互，没有任何副作用——它靠 props 拿
 * `onSubmit` / `onCheckConflicts` / `onDraftFeeClause`。接线（调哪个端点、建完跳哪、
 * 哪些缓存要失效）集中在这一个文件里，好处有两条：
 *   1. 弹窗的 dom 测试不需要 mock 五个模块，注入假函数即可；
 *   2. 换实现（比如把利冲改成批量 job）只动这里，不动 UI。
 *
 * ═══ 建完跳哪 ═══
 * 只建了**项目**（合同），没有子项目 —— 所以跳 `projectDetail(contractId)`（`/projects/:id`），
 * 而不是办案工作台。案由/阶段/标的额那一层在项目页里由「＋ 新建子项目」补。
 */
export function NewProjectDialogContainer({
  open,
  onOpenChange,
  prefill,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  prefill?: NewProjectPrefill | null
}) {
  const navigate = useNavigate()
  const qc = useQueryClient()

  const handleSubmit = useCallback(
    async (payload: NewProjectPayload) => {
      const lawyerId = await currentLawyerId()
      const parties = payload.parties
        .filter((p) => p.clientId != null)
        .map((p) => ({ clientId: Number(p.clientId), role: p.role }))

      toast.loading('正在建项目…', { id: 'newproj' })
      const { contractId } = await createProject({
        name: payload.name,
        caseType: payload.caseType,
        causeOfAction: payload.causeOfAction,
        feeMode: payload.feeMode,
        fixedAmount: payload.fixedAmount,
        riskRate: payload.riskRate,
        customTerms: payload.customTerms,
        // 代理阶段**必须**给默认集：空集时项目页推不出「下一步」，等于建了个死项目
        representationStages: DEFAULT_STAGES_BY_CASE_TYPE[payload.caseType] ?? [],
        lawyerId,
        parties,
      })
      await qc.invalidateQueries({ queryKey: ['cases'] })
      toast.success('项目已创建', { id: 'newproj', duration: 4000 })
      onOpenChange(false)
      if (contractId != null) void navigate(projectDetail(contractId))
    },
    [navigate, onOpenChange, qc],
  )

  const handleCheckConflicts = useCallback(
    (names: string[], side: PartyRole) => checkConflicts({ names, side }),
    [],
  )

  const handleDraftFeeClause = useCallback(
    (input: FeeClauseDraftInput) => draftFeeClause({ draft: input }),
    [],
  )

  const handleSearchCompany = useCallback(async (keyword: string) => searchCompanies(keyword), [])

  const handleCreateClient = useCallback(
    async (input: CreateClientInput) => {
      try {
        const created = await createClient({
          name: input.name,
          client_type: input.client_type,
          is_our_client: true,
          phone: input.phone,
        })
        toast.success(`已建档：${created.name}`)
        return created
      } catch (e) {
        toast.error(errMessage(e, '建档失败，可在项目页补'))
        throw e
      }
    },
    [],
  )

  return (
    <NewProjectDialog
      open={open}
      onOpenChange={onOpenChange}
      onSubmit={handleSubmit}
      onCheckConflicts={handleCheckConflicts}
      onDraftFeeClause={handleDraftFeeClause}
      onSearchCompany={handleSearchCompany}
      onCreateClient={handleCreateClient}
      prefill={prefill}
    />
  )
}
