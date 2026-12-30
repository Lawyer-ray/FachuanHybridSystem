import { useCallback } from 'react'
import { useNavigate } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { projectDetail } from '@/app/paths'
import { errMessage } from '@/lib/errors'
import { DEFAULT_STAGES_BY_CASE_TYPE } from '../../contract-enums'
import { createClient, searchCompanies } from '../../api/client-enterprise'
import { searchPartyClients } from '../../api/party'
import { checkConflicts, type ConflictSide } from '../../api/conflict'
import { draftFeeClause } from '../../api/fee-clause'
import { ensureContractFolder, generateCaseFolder } from '../../api/folder'
import { listLawyers } from '../../api/contract'
import { createProject, currentLawyerId } from '../../api/project'
import { analyzeContractIntake, analyzePartiesIntake } from '../../api/intake'
import { enrichParties } from '@/lib/enterprise-lookup'
import { linkContractToOa, lookupOaGuids, previewOaProject } from '../../api/oa-link'
import { toAmount } from './dialog-helpers'
import type { CreateClientInput } from './PartyChips'
import type { FeeClauseDraftInput } from './FeeClauseField'
import { NewProjectDialog } from './NewProjectDialog'
import type { NewProjectPayload, NewProjectPrefill } from './new-project-types'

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
 *
 * ═══ 建完自动建文件夹（用户第 3 步）═══
 * 新建出来的合同没有 `ContractFolderBinding`，而 `POST /cases/{id}/generate-folder` 未绑定时
 * 只回 ZIP（前端按「请先绑定文件夹」报错，卷宗根本落不了盘）。所以建完项目先调
 * `POST /contracts/{id}/folder-binding/ensure`（服务端在允许的根目录下找到或创建
 * `<根>/<合同名>` 并绑定，幂等），再按案件 id 生成卷宗。
 *
 * **任一步失败只 toast、不阻塞进项目页**：合同已经建好了，文件夹没建出来不该把律师
 * 卡在对话框前面——他可以在项目页手动绑定后重生成。
 *
 * ═══ 从 OA 案号立项：建完要把 OA 三个字段写回合同 ═══
 * 不回写的话，项目建出来就是「未建卷」，律师还得去项目页再导一次 OA——那正是本需求要
 * 消掉的那几次点击。回写走 `POST /{id}/oa/link`（带已选定的 guid，不再按案号重新猜），
 * 失败只 toast：立项本身已经成功，OA 关联可以在项目页补。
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

  /** 建文件夹 + 生成卷宗：每步自己吞失败，只 toast（见文件头「建完自动建文件夹」） */
  const autoCreateCaseFolder = useCallback(async (contractId: number, caseId: number | null, name: string) => {
    toast.loading('正在建项目文件夹…', { id: 'newproj-folder' })
    try {
      const ensured = await ensureContractFolder(contractId, name)
      if (!ensured.success || !ensured.folder_path) {
        toast.warning(ensured.message || '自动建项目文件夹没成功，可在项目页手动绑定', { id: 'newproj-folder' })
        return
      }
    } catch (e) {
      /**
       * 404 = 这个端点还没部署（后端在并行加）：说清楚是「没部署」而不是「建失败」，
       * 否则律师会一直点重试。其它错误按可读文案给。
       */
      const status = (e as { response?: { status?: number } })?.response?.status
      toast.warning(
        status === 404
          ? '自动建文件夹接口未部署，可稍后在项目页手动绑定'
          : errMessage(e, '自动建项目文件夹失败，可在项目页手动绑定'),
        { id: 'newproj-folder' },
      )
      return
    }

    if (caseId == null) {
      toast.warning('已建项目文件夹，但找不到初始案件，卷宗未生成', { id: 'newproj-folder' })
      return
    }
    try {
      // 后端失败也是 200 + success:false（无匹配模板 / 绑定目录不存在），必须看 success
      const generated = await generateCaseFolder(caseId)
      if (!generated.success) {
        toast.warning(`项目文件夹已建，卷宗没生成：${generated.message}`, { id: 'newproj-folder' })
        return
      }
      toast.success('项目文件夹与卷宗已生成', { id: 'newproj-folder' })
    } catch (e) {
      toast.warning(errMessage(e, '项目文件夹已建，卷宗没生成，可在项目页重试'), { id: 'newproj-folder' })
    }
  }, [])

  const handleSubmit = useCallback(
    async (payload: NewProjectPayload) => {
      const lawyerId = payload.lawyerId ?? (await currentLawyerId())
      const subProjects = (payload.subProjects ?? []).map((s) => ({
        name: s.name,
        stage: s.stage,
        causeOfAction: s.cause,
        court: s.court,
        targetAmount: toAmount(s.targetAmount),
        lawyerIds: s.lawyerIds,
      }))
      // 已建档的传 clientId；未建档的带名称下去，由后端在立项事务里按名自动建档并挂上合同
      const parties = payload.parties.map((p) => {
        // 文书识别透传的主体信息：已建档与新建两条路都带（后端命中既有档案只补空字段）
        const extra = {
          ...(p.entityType ? { entityType: p.entityType } : {}),
          ...(p.idNumber ? { idNumber: p.idNumber } : {}),
          ...(p.address ? { address: p.address } : {}),
          ...(p.legalRepresentative ? { legalRepresentative: p.legalRepresentative } : {}),
        }
        return p.clientId != null
          ? { clientId: Number(p.clientId), role: p.role, ...extra }
          : { clientId: null, name: p.name, role: p.role, ...extra }
      })

      toast.loading('正在建项目…', { id: 'newproj' })
      const { contractId, caseId, failures } = await createProject({
        name: payload.name,
        caseType: payload.caseType,
        causeOfAction: payload.causeOfAction,
        feeMode: payload.feeMode,
        fixedAmount: payload.fixedAmount,
        riskRate: payload.riskRate,
        customTerms: payload.customTerms,
        startDate: payload.startDate ?? null,
        endDate: payload.endDate ?? null,
        specifiedDate: payload.specifiedDate ?? null,
        // 弹窗里手选的阶段优先；用户没动过那一排 chip 时就落默认集——空集时项目页推不出
        // 「下一步」，等于建了个死项目（案型 intl/special/advisor 没有可用阶段，两边都是空）
        representationStages: payload.representationStages ?? DEFAULT_STAGES_BY_CASE_TYPE[payload.caseType] ?? [],
        lawyerId,
        parties,
        // 子项目（= 案件）：只在诉讼类且律师真的开了多子项目时才有值
        ...(subProjects.length ? { subProjects } : {}),
        ...(payload.seriesCase ? { seriesCase: true } : {}),
      })
      if (contractId != null && payload.oa) {
        // 带 guid 回写：后端不再按案号重查，多命中也不会绑错卷
        try {
          const linked = await linkContractToOa(contractId, { guid: payload.oa.guid, caseNo: payload.oa.caseNo })
          toast.success(`已关联 OA 案号 ${linked.case_number || payload.oa.caseNo}`, {
            id: 'newproj-oa',
            duration: 5000,
          })
        } catch (e) {
          toast.warning(errMessage(e, '项目已建好，但 OA 案号没关联上；可在项目页「办理」里再导'), {
            id: 'newproj-oa',
          })
        }
      }
      await qc.invalidateQueries({ queryKey: ['workbench'] })
      // `?? []`：单测里 createProject 常被桩成只回 {contractId, caseId}，缺字段不该炸
      if ((failures ?? []).length > 0) {
        // 合同已建成、其余子项目也在：只报失败的那几条，别把整次创建说成失败
        toast.warning(
          `项目已创建，但 ${failures.length} 个子项目没建成：` +
            (failures ?? []).map((f) => `${f.name}（${f.message}）`).join('；') +
            '——可在项目页「＋ 新建」里补建',
          { id: 'newproj', duration: 8000 },
        )
      } else {
        toast.success('项目已创建', { id: 'newproj', duration: 4000 })
      }
      onOpenChange(false)
      if (contractId != null) {
        await autoCreateCaseFolder(contractId, caseId, payload.name)
        void navigate(projectDetail(contractId))
      }
    },
    [autoCreateCaseFolder, navigate, onOpenChange, qc],
  )

  /** 立场已由弹窗按 `conflictSideOfRole` 推好（委托人 / 受益人都算我方），这里只透传 */
  const handleCheckConflicts = useCallback(
    (names: string[], side: ConflictSide) => checkConflicts({ names, side }),
    [],
  )

  const handleSearchPartyClients = useCallback((keyword: string) => searchPartyClients(keyword), [])

  /**
   * 「从合同文件识别」：上传一份合同，回 LLM 解析出的草稿。
   *
   * 后端**不建任何业务表**（文件只落 `MEDIA_ROOT/tmp/contract_intake/`），回的只是草稿；
   * 回填由弹窗做，律师核对后再走同一条 `handleSubmit`。所以这条线不需要 toast、
   * 不需要错误兜底：失败原因由弹窗就地展示（就在项目名那一行下面）。
   * LLM 要跑几十秒，`analyzeContractIntake` 内部用的是 300s 上传超时，不要在这里包超时。
   */
  const handleAnalyzeContract = useCallback((file: File) => analyzeContractIntake(file), [])

  /** 多当事人文书（判决书图片 / 扫描 PDF）解析：只读不落库，结果进可编辑多方预览 */
  const handleAnalyzeParties = useCallback((file: File) => analyzePartiesIntake(file), [])

  /** 预览阶段批量查企业信息：只读不写库；失败由 hook 吞掉不阻塞预览 */
  const handleEnrichParties = useCallback((parties: Parameters<typeof enrichParties>[0]) => enrichParties(parties), [])

  /**
   * 「从 OA 案号带出」的两个只读端点。
   *
   * 弹窗自己做「查 → 拉详情 → 挑卷 → 回填」的时序（`useOaIntake`），这里只接线：
   * 两串调用都发请求、都不写库，失败原因由弹窗就地展示（与合同识别同口径）。
   * OA 是用**当前登录律师本人**的凭证查的，所以不需要传律师 id。
   */
  const handleLookupOa = useCallback((caseNo: string) => lookupOaGuids(caseNo), [])
  const handlePreviewOa = useCallback((guid: string) => previewOaProject(guid), [])

  const handleDraftFeeClause = useCallback(
    (input: FeeClauseDraftInput) => draftFeeClause(input),
    [],
  )

  const handleSearchCompany = useCallback(async (keyword: string) => searchCompanies(keyword), [])

  const handleCreateClient = useCallback(
    async (input: CreateClientInput) => {
      try {
        const created = await createClient({
          name: input.name,
          client_type: input.client_type,
          /**
           * 只能按当事人身份推，不能一律传 true：对方当事人的档案一旦标成「本所客户」，
           * 后端 `ContractParty.save()` 会按它反向校正 role，利冲从此把这名对方当老客户。
           */
          is_our_client: input.role !== 'OPPOSING',
          phone: input.phone,
          /**
           * 法代**必须原样透传**：后端 `ClientMutationService._validate_create_data`
           * 对 `client_type == legal` 且法代为空的载荷直接 400（`MISSING_LEGAL_REPRESENTATIVE`）。
           * 面板已经把「不填法代」拦在按钮上，这里再漏传就等于把手填的那一格扔掉。
           */
          ...(input.legal_representative ? { legal_representative: input.legal_representative } : {}),
          ...(input.legal_representative_id_number
            ? { legal_representative_id_number: input.legal_representative_id_number }
            : {}),
          ...(input.id_number ? { id_number: input.id_number } : {}),
          ...(input.address ? { address: input.address } : {}),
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

  const currentLawyerQuery = useQuery({
    queryKey: ['me', 'lawyer-id'], queryFn: currentLawyerId, enabled: open, staleTime: 300_000,
  })

  return (
    <NewProjectDialog
      lawyers={listLawyers}
      defaultLawyerId={currentLawyerQuery.data ?? null}
      open={open}
      onOpenChange={onOpenChange}
      onSubmit={handleSubmit}
      onCheckConflicts={handleCheckConflicts}
      onDraftFeeClause={handleDraftFeeClause}
      onSearchCompany={handleSearchCompany}
      onCreateClient={handleCreateClient}
      onSearchPartyClients={handleSearchPartyClients}
      onAnalyzeContract={handleAnalyzeContract}
      onAnalyzeParties={handleAnalyzeParties}
      onEnrichParties={handleEnrichParties}
      onLookupOa={handleLookupOa}
      onPreviewOa={handlePreviewOa}
      prefill={prefill}
    />
  )
}
