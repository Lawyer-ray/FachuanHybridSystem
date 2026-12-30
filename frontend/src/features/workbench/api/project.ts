/**
 * 「新建项目」链路的接口层：当前律师 / 空白项目 / 模板项目 / 示例材料上传。
 *
 * **为什么从 `NewProjectDialog` 搬出来**：对话框原先在点击时现建 4 个 ky 实例
 * （cases / contracts / client / inbox）外加 organization，端点路径和默认字段值
 * 直接写在 JSX 旁边——`contracts/full`、`messages/upload`、`me` 这些路径在本域
 * 其它地方一律落在 `api/*.ts` 且有单测，唯独新建项目这条链绕过了接口层。
 * 搬进来以后端点路径、请求体、超时都只在这里出现一份。
 *
 * 建出来的都是**普通项目**（没有任何演示/模板标记）：模板只是把表单字段预先
 * 填好，示例材料走的也是真实上传入口（进收件箱 → 待处理）。
 */

import { UPLOAD_TIMEOUT_MS } from '@/lib/api'
import { isLitigationType } from '@/lib/case-type'
import { todayKey } from '@/lib/date'
import { errMessage } from '@/lib/errors'

import { createCaseUnderContract } from './case-create'

import { DEFAULT_CASE_TYPE, DEFAULT_FIXED_FEE_AMOUNT } from '../constants'
import { DEFAULT_STAGES_BY_CASE_TYPE } from '../contract-enums'
import { createFromTemplate, fetchSampleFile, type ProjectTemplate } from '../templates'
import { casesApi, clientApi, contractsApi, inboxApi, organizationApi } from './client'

/** 当前身份只能由 /me 确认。目录按 ID 倒序，首位不是当前登录人。 */
export async function currentLawyerId(): Promise<number> {
  const me = await organizationApi.get('me').json<{ id?: number }>()
  if (typeof me?.id === 'number' && Number.isSafeInteger(me.id) && me.id > 0) return me.id
  throw new Error('无法确定当前律师，请重新登录后重试')
}

/**
 * 初始案件的 `current_stage` 必须按案型推，**不能写死 `first_trial`**：
 * 后端 `business_config.is_stage_valid_for_case_type` 会拒掉不适用的阶段，
 * 而劳动仲裁 / 涉外商事 / 专项服务 / 常年顾问根本没有 `first_trial` ——
 * 写死会让这四类「建项目」直接 400 并整笔回滚（合同也建不出来）。
 * 有代理阶段集合时优先取其中第一个合法阶段；整型无可用阶段时**不下发该字段**，
 * 交给后端默认值，而不是送一个必被拒的值。
 */
function caseStageField(caseType: string, representationStages?: readonly string[]): { current_stage?: string } {
  const allowed = DEFAULT_STAGES_BY_CASE_TYPE[caseType] ?? []
  const picked = (representationStages ?? []).find((stage) => allowed.includes(stage))
  const stage = picked ?? allowed[0]
  return stage ? { current_stage: stage } : {}
}

/**
 * 建空白项目：一份合同 + 一个初始案件，其余字段律师自己填。
 *
 * 返回两个 id：合同 id 与案件 id 是两套独立自增的主键，跳转时要按视角用对
 * （`/projects/:id` 要合同 id，办案工作台要案件 id），所以在这里显式取回，
 * 不在跳转处猜。
 */
export async function createBlankProject(
  name: string,
  lawyerId: number,
): Promise<{ caseId: number; contractId: number | null }> {
  const contract = await contractsApi
    .post('contracts/full', {
      json: {
        name,
        case_type: DEFAULT_CASE_TYPE,
        status: 'active',
        start_date: todayKey(),
        lawyer_ids: [lawyerId],
        fee_mode: 'FIXED',
        fixed_amount: DEFAULT_FIXED_FEE_AMOUNT,
        cases: [
          {
            name: `${name}·案件`,
            case_type: DEFAULT_CASE_TYPE,
            status: 'active',
            ...caseStageField(DEFAULT_CASE_TYPE),
            cause_of_action: '',
          },
        ],
      },
    })
    .json<{ id?: number }>()
  const contractId = contract?.id != null ? Number(contract.id) : null
  // contracts/full 不回案件 id，按合同 id 回查刚建的那个案件
  const list = await casesApi
    .get('cases', { searchParams: { slim: 'true' } })
    .json<{ id?: number; name?: string; contract_id?: number }[]>()
  const hit = list.find((c) => c.contract_id === contract?.id)
  if (hit?.id == null) throw new Error('建项目失败：建完案件后查不到')
  return { caseId: Number(hit.id), contractId }
}

/**
 * 建项目（**只建项目，不建子项目**）。
 *
 * ═══ 为什么和 createBlankProject 并存 ═══
 * `createBlankProject` 会顺带塞一个「{name}·案件」进 `cases[]`——而 `cases` 在
 * `ContractWithCasesIn` 里是 `additionalProperties: true` 的**弱类型**，不校验
 * 阶段也不校验案由，建出来的是：名字带「·案件」噪声、案由为空、代理阶段没勾，
 * 项目页因此推不出「下一步」。
 *
 * 现在改成两层：项目层只建合同（本函数），子项目在项目页用
 * `POST /cases/cases/full`（强类型 `CaseIn`，会校验 contract_id 与代理阶段）单独建。
 *
 * 三处刻意为之：
 * - `representation_stages` 必传默认集（见 `DEFAULT_STAGES_BY_CASE_TYPE`），
 *   否则项目页永远没有「新建下一程序案件」的入口；
 * - `fixed_amount` **不写死**（旧实现默认 5000，是假数据，会污染收费统计）；
 * - 当事人为空也允许提交（律师可以先立项、后补客户档案）。
 */
export interface CreateProjectInput {
  name: string
  caseType: string
  feeMode: 'FIXED' | 'SEMI_RISK' | 'FULL_RISK' | 'CUSTOM'
  fixedAmount?: number | null
  riskRate?: number | null
  customTerms?: string
  representationStages?: readonly string[]
  lawyerId: number
  /**
   * 当事人：已建档传 `clientId`；未建档传 `name`，后端按名自动建档（只落名称）并挂到合同。
   */
  parties?: {
    clientId?: number | null
    name?: string
    role: 'PRINCIPAL' | 'OPPOSING' | 'BENEFICIARY'
    entityType?: 'natural' | 'legal' | 'non_legal_org'
    idNumber?: string
    address?: string
    legalRepresentative?: string
  }[]
  /** 从项目名认出的案由，落到初始案件的 `cause_of_action` */
  causeOfAction?: string
  /** 子项目（= 后端案件）：只对诉讼类有意义。非诉类的「子项目」是合同文件夹里的目录，不建案件。 */
  subProjects?: SubProjectInput[]
  /** 多个子项目归为同一系列案（同一个 `group_key`，详情页画成一条泳道） */
  seriesCase?: boolean
  /**
   * 服务期开始（ISO）。不给就交给后端默认（`start_date` 为空）。
   *
   * 从 OA 立项时必须用 OA 的**收案日期**：那是立案时间，不是律师补录这一天；
   * 合同识别时用合同正文写的服务期起始日。
   */
  startDate?: string | null
  /** 服务期结束（ISO）；合同识别的草稿会回填 */
  endDate?: string | null
  /** 项目/指定日期（ISO）；合同识别时的签约日，不填就落今天 */
  specifiedDate?: string | null
}

export interface SubProjectInput {
  /** 子项目名（必填）：建案时的 `Case.name` */
  name: string
  /** 阶段代码；**没阶段就不传**（intl / 常法 / 专项没有可用阶段） */
  stage?: string
  /** 子项目自己的案由；空则继承项目级解出的案由 */
  causeOfAction?: string
  /** 主管机关（法院/仲裁委）：走 `supervising_authorities` 子表，只有 `cases/full` 能带 */
  court?: string
  /** 标的额 */
  targetAmount?: number | null
  /** 指派律师；空则沿用项目主办律师（不能空着——案件建出来就没有主办人） */
  lawyerIds?: number[]
}

/** 建项目的结果：子项目逐个建，所以可能部分成功 */
export interface CreateProjectResult {
  contractId: number | null
  /** 第一个子项目的 case id（建卷宗文件夹用它）；非诉类为 null */
  caseId: number | null
  /** 实际建成的子项目（= 案件）id，按输入顺序 */
  caseIds: number[]
  /** 建失败的子项目；空数组 = 全成 */
  failures: { index: number; name: string; message: string }[]
}

export async function createProject(input: CreateProjectInput): Promise<CreateProjectResult> {
  const today = todayKey()
  /**
   * 当事人要**换成后端的字段名**再发：已建档的传 `client_id`，未建档的传 `client_name`
   * （后端 `ContractPartyCreateIn` 会按名自动建档）；识别抽到的主体类型/证照/住所/法代
   * 一并透传（后端命中既有档案时只补空字段）。调用方用 camelCase、线上一律 snake_case。
   */
  const parties: Array<{
    client_id?: number; client_name?: string; role: string
    client_type?: string; id_number?: string; address?: string; legal_representative?: string
  }> = []
  for (const p of input.parties ?? []) {
    const base = {
      role: p.role,
      ...(p.entityType ? { client_type: p.entityType } : {}),
      ...(p.idNumber ? { id_number: p.idNumber } : {}),
      ...(p.address ? { address: p.address } : {}),
      ...(p.legalRepresentative ? { legal_representative: p.legalRepresentative } : {}),
    }
    if (p.clientId != null) parties.push({ client_id: Number(p.clientId), ...base })
    else if (p.name?.trim()) parties.push({ client_name: p.name.trim(), ...base })
  }

  const litigation = isLitigationType(input.caseType)
  const subProjects = input.subProjects ?? []
  // 只有「诉讼类 + 真的填了子项目」才走多案链路；其余两条各自保持原行为：
  //   非诉类 → 只建合同（案件对它是错数据）；
  //   诉讼类没填子项目 → 仍由 contracts/full 原子建一个 `{项目名}·案件`（零回归）。
  const createSubProjects = litigation && subProjects.length > 0

  const contract = await contractsApi
    .post('contracts/full', {
      json: {
        name: input.name.trim(),
        case_type: input.caseType,
        status: 'active',
        // 合同写的签约日优先；没有才用今天（以前写死 today，合同识别出的签约日被静默丢掉）
        specified_date: input.specifiedDate || today,
        ...(input.startDate ? { start_date: input.startDate } : {}),
        ...(input.endDate ? { end_date: input.endDate } : {}),
        fee_mode: input.feeMode,
        ...(input.fixedAmount != null ? { fixed_amount: input.fixedAmount } : {}),
        ...(input.riskRate != null ? { risk_rate: input.riskRate } : {}),
        custom_terms: input.customTerms ?? '',
        ...(input.representationStages?.length
          ? { representation_stages: [...input.representationStages] }
          : {}),
        lawyer_ids: [input.lawyerId],
        ...(parties.length ? { parties } : {}),
        /**
         * 只有「诉讼类且没填子项目」才在这一请求里原子地建初始案件（少了它项目页推不出
         * 「下一步」）。非诉类不传——案件对它是幽灵数据；填了子项目也不传——`cases[]` 是后端
         * 七键白名单，法院/标的额/归组都带不进去，改走 `cases/full` 逐个建。
         */
        ...(litigation && !createSubProjects
          ? {
              cases: [
                {
                  name: `${input.name.trim()}·案件`,
                  case_type: input.caseType,
                  status: 'active',
                  ...caseStageField(input.caseType, input.representationStages),
                  cause_of_action: input.causeOfAction ?? '',
                },
              ],
            }
          : {}),
      },
    })
    .json<{ id?: number }>()

  const contractId = contract?.id != null ? Number(contract.id) : null
  if (contractId == null) return { contractId: null, caseId: null, caseIds: [], failures: [] }

  // 非诉类到此为止：合同就是项目，没有案件（也就没有「第一个案件 id」）。
  if (!litigation) return { contractId, caseId: null, caseIds: [], failures: [] }

  // 填了子项目：逐个走 `cases/full`（唯一能带法院与案件级字段、且真做阶段校验的通道）。
  // 代价：跨两个域、不再单事务。合同已建成，某条失败就进 `failures` 让调用方提示，
  // 其余照建——补建入口本来就在项目页。
  if (createSubProjects) {
    const groupKey = input.seriesCase ? `contract-${contractId}` : undefined
    const caseIds: number[] = []
    const failures: CreateProjectResult['failures'] = []
    for (const [index, sub] of subProjects.entries()) {
      // 子项目没选阶段时跟随项目：取合同勾选阶段里第一个对该案型合法的。
      // 空（intl / 常法 / 专项）就不传——后端 `current_stage` 收的是代码，编一个必 400。
      const stage = sub.stage || caseStageField(input.caseType, input.representationStages).current_stage
      try {
        const created = await createCaseUnderContract({
          contractId,
          name: sub.name,
          ...(stage ? { stage } : {}),
          caseType: input.caseType,
          cause: sub.causeOfAction || input.causeOfAction || '',
          targetAmount: sub.targetAmount ?? null,
          lawyerIds: sub.lawyerIds?.length ? sub.lawyerIds : [input.lawyerId],
          ...(sub.court ? { court: sub.court } : {}),
          ...(groupKey ? { groupKey, groupName: input.name.trim() } : {}),
        })
        caseIds.push(Number(created.id))
      } catch (e) {
        failures.push({ index, name: sub.name, message: errMessage(e, '建子项目失败') })
      }
    }
    return { contractId, caseId: caseIds[0] ?? null, caseIds, failures }
  }

  /**
   * 回查刚建的**初始案件** id：
   * - `contracts/full` 只回合同 id，而「建完项目自动生成卷宗文件夹」要调
   *   `POST /cases/{id}/generate-folder`（案件口径）；
   * - 必须用 `?contract_id=` **窄过滤**去查（`GET /cases/cases` 支持）：不过滤时后端默认
   *   只回前 200 条，客户一多刚建的案件就落在窗口外，回查恒为 null。
   *
   * 回查失败**不算建项目失败**：合同已经建好了，返回 `caseId: null`，自动建文件夹
   * 那一步会跳过并 toast（律师可在项目页再生成一次）。
   */
  try {
    const cases = await casesApi
      .get('cases', { searchParams: { contract_id: String(contractId), limit: '5', slim: 'true' } })
      .json<{ id?: number }[]>()
    const caseId = cases[0]?.id != null ? Number(cases[0].id) : null
    return { contractId, caseId, caseIds: caseId == null ? [] : [caseId], failures: [] }
  } catch {
    return { contractId, caseId: null, caseIds: [], failures: [] }
  }
}

/**
 * 用模板建项目（合同 + 案件 + 当事人 + 管辖法院）。
 *
 * 请求体由 `templates.createFromTemplate` 组装（模板是产品数据，落在这里会
 * 把 200 行的模板表拖进 api 层）；本函数只负责注入本域共用的 ky 实例，
 * 免得调用方自己 new 三个客户端。
 */
export function createProjectFromTemplate(
  template: ProjectTemplate,
  opts: { projectName: string; lawyerId: number },
): Promise<{ contractId: number | null; caseId: number; caseName: string }> {
  return createFromTemplate(template, {
    projectName: opts.projectName,
    lawyerId: opts.lawyerId,
    caseApi: casesApi,
    contractApi: contractsApi,
    clientApi,
  })
}

/**
 * 把模板附带的示例材料放进收件箱（出现在「材料预处理 · 待处理」）。
 *
 * 与真实上传同一条路径、同一个上传超时（大 PDF 走 OCR 前置，慢于普通请求）。
 */
export async function uploadSampleMaterial(template: ProjectTemplate): Promise<void> {
  const file = await fetchSampleFile(template)
  const fd = new FormData()
  fd.append('files', file)
  fd.append('subject', template.sample.label)
  await inboxApi.post('messages/upload', { body: fd, timeout: UPLOAD_TIMEOUT_MS })
}

/* ============ 从 OA 案号直接立项 ============ */

/**
 * 用 OA 案件详情（`previewOaProject` 的回填数据）直接建一个项目。
 *
 * ═══ 为什么先建项目、再「同步 OA 案号」，而不是一次带上 OA 字段 ═══
 * 建项目走的是 `POST /contracts/full`（合同 + 初始案件，已验证的链路）。OA 三个字段
 * （案号 / 详情链接 / 律所ID）由 `POST /{id}/oa/link` 写回——那条链路顺带做了
 * GUID 校验与「多命中不猜」，比在创建载荷里塞三个裸字段更稳。
 * 写回失败**不阻断立项**：项目已经建好了，律师可以在「办理」抽屉里再导一次。
 *
 * 当事人只带**已解析到本地 Client** 的（`client_id` 非空）；对方当事人标 OPPOSING。
 * 没有 `client_id` 的条目先跳过，避免整单 400（可以在项目页补）。
 */
export async function createProjectFromOa(
  payload: import('./oa-link').OaPreviewPayload,
  lawyerId: number,
  caseNo: string,
): Promise<{ contractId: number | null }> {
  const today = todayKey()
  const name = (payload.name || caseNo).trim()
  const caseType = payload.case_type || DEFAULT_CASE_TYPE
  const parties = [
    ...payload.clients.map((c) => ({ client_id: c.client_id, role: 'PRINCIPAL' })),
    ...payload.opponents.map((c) => ({ client_id: c.client_id, role: 'OPPOSING' })),
  ].filter((p): p is { client_id: number; role: string } => p.client_id != null)

  const contract = await contractsApi
    .post('contracts/full', {
      json: {
        name,
        case_type: caseType,
        status: 'active',
        start_date: payload.start_date || today,
        fee_mode: payload.fee_mode || 'FIXED',
        fixed_amount: payload.fixed_amount ?? DEFAULT_FIXED_FEE_AMOUNT,
        custom_terms: payload.custom_terms || '',
        representation_stages: payload.representation_stages ?? [],
        lawyer_ids: [lawyerId],
        ...(parties.length ? { parties } : {}),
        cases: [
          {
            name: `${name}·案件`,
            case_type: caseType,
            status: 'active',
            ...caseStageField(caseType, payload.representation_stages),
            cause_of_action: '',
          },
        ],
      },
    })
    .json<{ id?: number }>()

  const contractId = contract?.id != null ? Number(contract.id) : null
  if (contractId != null && caseNo.trim()) {
    const { linkContractToOa } = await import('./oa-link')
    try {
      await linkContractToOa(contractId, { caseNo: caseNo.trim() })
    } catch {
      /* 项目已建成；OA 字段补写失败不阻断，抽屉里可再导 */
    }
  }
  return { contractId }
}

/**
 * 用 AI 解析出的草稿建项目。
 *
 * 只带**已匹配到本地 Client** 的当事人（`client_id` 非空），其余留空——把没匹配上的
 * 名字硬塞进 `parties` 会让整单 400，而律师更想要的是先把项目建起来、再去补客户档案。
 * 承办律师优先用草稿里匹配到的，匹配不到就用当前登录律师。
 */
export async function createProjectFromDraft(
  draft: import('./intake').IntakeDraft,
  lawyerId: number,
): Promise<{ contractId: number | null }> {
  const f = draft.fields
  const today = todayKey()
  const name = (f.name || draft.raw_title || '未命名项目').trim()
  const caseType = f.case_type || DEFAULT_CASE_TYPE
  const parties = draft.parties
    .filter((p) => p.client_id != null)
    .map((p) => ({ client_id: p.client_id as number, role: p.suggested_role || 'PRINCIPAL' }))
  const matchedLawyers = draft.lawyers.map((l) => l.lawyer_id).filter((id): id is number => id != null)

  const contract = await contractsApi
    .post('contracts/full', {
      json: {
        name,
        case_type: caseType,
        status: 'active',
        start_date: f.specified_date || today,
        fee_mode: f.fee_mode || 'FIXED',
        fixed_amount: f.fixed_amount ?? DEFAULT_FIXED_FEE_AMOUNT,
        custom_terms: f.custom_terms || '',
        representation_stages: f.representation_stages ?? [],
        lawyer_ids: matchedLawyers.length ? matchedLawyers : [lawyerId],
        ...(parties.length ? { parties } : {}),
        cases: [
          {
            name: `${name}·案件`,
            case_type: caseType,
            status: 'active',
            ...caseStageField(caseType, f.representation_stages),
            cause_of_action: '',
          },
        ],
      },
    })
    .json<{ id?: number }>()

  return { contractId: contract?.id != null ? Number(contract.id) : null }
}
