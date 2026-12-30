// @vitest-environment jsdom
/**
 * 「新建项目」接口层：两条容易错、且错了不报错的规则。
 *
 * ① 当前身份只认 organization/me。请求失败不能把项目指派给目录首位。
 * ② **当事人字段名与建档口径**：已匹配到本地 Client 的传 `client_id`；未建档的传
 *    `client_name`，后端按名自动建档（只落名称）再挂到合同，不再把当事人整条略过。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DEFAULT_CASE_STAGE, DEFAULT_CASE_TYPE, DEFAULT_FIXED_FEE_AMOUNT } from '../constants'

const h = vi.hoisted(() => {
  interface Call {
    api: string
    method: string
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  const responses: Record<string, unknown> = {}
  const failures: Record<string, unknown> = {}

  function make(name: string) {
    const rec = (method: string) => (path: string, opts?: Record<string, unknown>) => {
      calls.push({ api: name, method, path, opts })
      return {
        json: async () => {
          const key = `${name}:${path}`
          if (key in failures) throw failures[key]
          return responses[key] ?? {}
        },
      }
    }
    return { get: rec('get'), post: rec('post'), put: rec('put'), delete: rec('delete') }
  }

  return {
    calls,
    responses,
    failures,
    casesApi: make('cases'),
    clientApi: make('client'),
    contractsApi: make('contracts'),
    inboxApi: make('inbox'),
    organizationApi: make('organization'),
    createFromTemplate: vi.fn(
      async (
        _template: { sample: { label: string } },
        _opts: Record<string, unknown>,
      ) => ({ contractId: 900, caseId: 901, caseName: '某甲公司与某乙公司合同纠纷·案件' }),
    ),
    fetchSampleFile: vi.fn(async (_template: { sample: { label: string } }) =>
      new File(['x'], '示例判决书.pdf', { type: 'application/pdf' }),
    ),
    linkContractToOa: vi.fn(async () => ({ matched: 1 })),
  }
})

vi.mock('./client', () => ({
  casesApi: h.casesApi,
  clientApi: h.clientApi,
  contractsApi: h.contractsApi,
  inboxApi: h.inboxApi,
  organizationApi: h.organizationApi,
}))
vi.mock('../templates', () => ({
  createFromTemplate: h.createFromTemplate,
  fetchSampleFile: h.fetchSampleFile,
}))
vi.mock('./oa-link', () => ({ linkContractToOa: h.linkContractToOa }))
vi.mock('@/lib/api', () => ({ UPLOAD_TIMEOUT_MS: 600_000 }))

import {
  createBlankProject,
  createProject,
  createProjectFromDraft,
  createProjectFromOa,
  createProjectFromTemplate,
  currentLawyerId,
  uploadSampleMaterial,
} from './project'

const lastCall = () => h.calls[h.calls.length - 1]!
/** 按 api + path 取最近一次调用：断言不该依赖「这是第几个调用」 */
const callTo = (api: string, path: string) => [...h.calls].reverse().find((c) => c.api === api && c.path === path)!

beforeEach(() => {
  h.calls.length = 0
  delete h.failures['organization:me']
  delete h.responses['organization:me']
  delete h.responses['organization:lawyers']
})
const template = { sample: { label: '示例判决书' } } as unknown as Parameters<typeof uploadSampleMaterial>[0]

describe('currentLawyerId：只认当前登录身份', () => {
  it('返回当前律师 ID', async () => {
    h.responses['organization:me'] = { id: 7 }
    await expect(currentLawyerId()).resolves.toBe(7)
  })

  it('me 不可用时不得把项目指派给列表首位', async () => {
    h.failures['organization:me'] = new Error('服务不可用')
    h.responses['organization:lawyers'] = [{ id: 9 }]
    await expect(currentLawyerId()).rejects.toThrow('服务不可用')
    expect(h.calls.map((c) => c.path)).toEqual(['me'])
  })

  it.each([{}, { id: 0 }, { id: -1 }])('身份不完整时拒绝提交 %o', async (me) => {
    h.responses['organization:me'] = me
    await expect(currentLawyerId()).rejects.toThrow('无法确定当前律师')
  })
})

describe('createBlankProject：建合同 + 回查案件 id', () => {
  it('请求体带默认案由/阶段/费用，并按 contract_id 回查刚建的案件', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [
      { id: 1, contract_id: 111 },
      { id: 901, contract_id: 900 },
    ]

    await expect(createBlankProject('某市百货有限公司诉乙某买卖合同纠纷', 7)).resolves.toEqual({
      caseId: 901,
      contractId: 900,
    })

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body).toMatchObject({
      name: '某市百货有限公司诉乙某买卖合同纠纷',
      case_type: DEFAULT_CASE_TYPE,
      status: 'active',
      lawyer_ids: [7],
      fee_mode: 'FIXED',
      fixed_amount: DEFAULT_FIXED_FEE_AMOUNT,
    })
    const cases = body.cases as Record<string, unknown>[]
    expect(cases[0]).toMatchObject({
      name: '某市百货有限公司诉乙某买卖合同纠纷·案件',
      current_stage: DEFAULT_CASE_STAGE,
      cause_of_action: '',
    })
    expect(callTo('cases', 'cases')).toMatchObject({ method: 'get' })
  })

  it('建完却回查不到案件 → 明确抛错（不能返回 0 让跳转去错页）', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [{ id: 5, contract_id: 999 }]
    await expect(createBlankProject('某项目', 7)).rejects.toThrow('建完案件后查不到')
  })
})

describe('createProject：当事人字段名与自动建档口径', () => {
  // 这条是补漏：曾经这里直接把 `{ clientId, role }` 发出去，后端 `ContractPartyIn.client_id`
  // 必填 → 名字一旦匹配到客户库就 422「数据校验失败」。演示走到第 2 步点「创建项目」
  // 才踩到，而当时没有任何用例覆盖这条路径。
  it('已匹配的发 client_id；未建档的发 client_name（后端按名自动建档），空名字略过', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [{ id: 901, contract_id: 900 }]

    await expect(
      createProject({
        name: '某市百货有限公司诉乙某买卖合同纠纷',
        caseType: 'civil',
        feeMode: 'SEMI_RISK',
        fixedAmount: 18000,
        riskRate: 10,
        lawyerId: 7,
        parties: [
          { clientId: 31, role: 'PRINCIPAL' },
          { clientId: 32, role: 'OPPOSING' },
          { clientId: null, name: '乙某', role: 'OPPOSING' },
          { clientId: null, name: '   ', role: 'PRINCIPAL' },
        ],
      }),
    ).resolves.toEqual({ contractId: 900, caseId: 901, caseIds: [901], failures: [] })

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    // 关键断言：发出去的是 snake_case 的 client_id / client_name，不是 clientId
    expect(body.parties).toEqual([
      { client_id: 31, role: 'PRINCIPAL' },
      { client_id: 32, role: 'OPPOSING' },
      { client_name: '乙某', role: 'OPPOSING' },
    ])
    expect(JSON.stringify(body)).not.toContain('clientId')
  })
})

describe('createProject：当事人识别透传字段', () => {
  it('entityType/idNumber/address/legalRepresentative 转成 client_type/id_number/address/legal_representative，两条路都带', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [{ id: 901, contract_id: 900 }]
    await createProject({
      name: '某甲诉某乙纠纷',
      caseType: 'civil',
      feeMode: 'FIXED',
      lawyerId: 7,
      parties: [
        {
          clientId: 31,
          role: 'PRINCIPAL',
          entityType: 'legal',
          idNumber: 'TESTCODE0001',
          address: '测试地址',
          legalRepresentative: '测试代表人',
        },
        {
          clientId: null,
          name: '某乙公司',
          role: 'OPPOSING',
          entityType: 'legal',
          idNumber: 'TESTCODE0002',
        },
      ],
    })

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body.parties).toEqual([
      {
        client_id: 31,
        role: 'PRINCIPAL',
        client_type: 'legal',
        id_number: 'TESTCODE0001',
        address: '测试地址',
        legal_representative: '测试代表人',
      },
      { client_name: '某乙公司', role: 'OPPOSING', client_type: 'legal', id_number: 'TESTCODE0002' },
    ])
  })
})

describe('createProject：日期字段', () => {
  it('服务期起止与签约日原样下发；没给签约日才落今天', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [{ id: 901, contract_id: 900 }]
    await createProject({
      name: '某公司常法顾问项目',
      caseType: 'advisor',
      feeMode: 'FIXED',
      lawyerId: 7,
      startDate: '2026-01-01',
      endDate: '2027-12-31',
      specifiedDate: '2026-12-22',
    })
    let body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body.start_date).toBe('2026-01-01')
    expect(body.end_date).toBe('2027-12-31')
    expect(body.specified_date).toBe('2026-12-22')

    h.calls.length = 0
    await createProject({ name: '某案', caseType: 'civil', feeMode: 'FIXED', lawyerId: 7 })
    body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body).not.toHaveProperty('end_date')
    expect(body.specified_date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })
})

describe('createProject：回查初始案件 id（建完自动生成卷宗要用）', () => {
  it('按 ?contract_id= 窄过滤查出刚建的案件；查不到也只是 caseId: null，不让建项目失败', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [{ id: 902, contract_id: 900 }]
    await expect(
      createProject({ name: '某案', caseType: 'civil', feeMode: 'FIXED', lawyerId: 7 }),
    ).resolves.toEqual({ contractId: 900, caseId: 902, caseIds: [902], failures: [] })

    // 必须窄过滤：不过滤时后端只回前 200 条，客户一多刚建的案件就落在窗口外
    expect(callTo('cases', 'cases').opts).toEqual({
      searchParams: { contract_id: '900', limit: '5', slim: 'true' },
    })

    // 回查抛错：合同已经建好了，不能因为查不到案件就报「建项目失败」
    h.failures['cases:cases'] = new Error('网关超时')
    await expect(
      createProject({ name: '某案', caseType: 'civil', feeMode: 'FIXED', lawyerId: 7 }),
    ).resolves.toEqual({ contractId: 900, caseId: null, caseIds: [], failures: [] })
  })
})

describe('模板链路', () => {
  it('createProjectFromTemplate 只负责注入本域的三个客户端', async () => {
    await expect(
      createProjectFromTemplate(template, { projectName: '甲项目', lawyerId: 7 }),
    ).resolves.toMatchObject({ caseId: 901 })

    const call = h.createFromTemplate.mock.calls[0]!
    expect(call[0]).toBe(template)
    const opts = call[1] as Record<string, unknown>
    expect(opts).toMatchObject({ projectName: '甲项目', lawyerId: 7 })
    expect(opts.caseApi).toBe(h.casesApi)
    expect(opts.contractApi).toBe(h.contractsApi)
    expect(opts.clientApi).toBe(h.clientApi)
  })

  it('uploadSampleMaterial 走收件箱真实上传入口，带 subject 与上传超时', async () => {
    await expect(uploadSampleMaterial(template)).resolves.toBeUndefined()

    const call = lastCall()
    expect(call).toMatchObject({ api: 'inbox', method: 'post', path: 'messages/upload' })
    const body = (call.opts as { body: FormData }).body
    expect(body.get('subject')).toBe('示例判决书')
    expect((body.get('files') as File).name).toBe('示例判决书.pdf')
    expect((call.opts as { timeout: number }).timeout).toBe(600_000)
  })
})

describe('createProjectFromOa：立项 + 回写 OA 字段', () => {
  const payload = {
    name: '某甲公司与某乙公司合同纠纷',
    case_type: '民事',
    start_date: '2026-11-01',
    fee_mode: 'HOURLY',
    fixed_amount: 5000,
    custom_terms: '分期',
    representation_stages: ['FIRST_INSTANCE'],
    clients: [{ client_id: 31, name: '甲公司' }, { client_id: null, name: '未匹配客户' }],
    opponents: [{ client_id: 32, name: '乙公司' }],
  } as unknown as Parameters<typeof createProjectFromOa>[0]

  it('已匹配的当事人才带上，角色按阵营；OA 字段在建完后回写', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    await expect(createProjectFromOa(payload, 7, '（20XX）粤01民初某某号')).resolves.toEqual({ contractId: 900 })

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body.parties).toEqual([
      { client_id: 31, role: 'PRINCIPAL' },
      { client_id: 32, role: 'OPPOSING' },
    ])
    expect(body).toMatchObject({ start_date: '2026-11-01', fee_mode: 'HOURLY', fixed_amount: 5000 })
    await vi.waitFor(() =>
      expect(h.linkContractToOa).toHaveBeenCalledWith(900, { caseNo: '（20XX）粤01民初某某号' }),
    )
  })

  it('没有案号就不回写；回写失败也不阻断立项', async () => {
    h.linkContractToOa.mockClear()
    h.calls.length = 0
    h.responses['contracts:contracts/full'] = { id: 901 }
    await expect(createProjectFromOa(payload, 7, '   ')).resolves.toEqual({ contractId: 901 })
    expect(h.linkContractToOa).not.toHaveBeenCalled()

    h.responses['contracts:contracts/full'] = { id: 902 }
    h.linkContractToOa.mockRejectedValueOnce(new Error('OA 里没有这个案号'))
    await expect(createProjectFromOa(payload, 7, 'OA-1')).resolves.toEqual({ contractId: 902 })
  })

  it('payload 缺字段时落默认值（案由/收费/开始日期/阶段/条款）', async () => {
    h.calls.length = 0
    h.responses['contracts:contracts/full'] = { id: 903 }
    const bare = { clients: [], opponents: [] } as unknown as Parameters<typeof createProjectFromOa>[0]
    await createProjectFromOa(bare, 7, 'OA-2')

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body).toMatchObject({
      name: 'OA-2',
      case_type: DEFAULT_CASE_TYPE,
      fee_mode: 'FIXED',
      fixed_amount: DEFAULT_FIXED_FEE_AMOUNT,
      custom_terms: '',
      representation_stages: [],
    })
    expect(body.start_date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(body.parties).toBeUndefined()
  })
})

describe('createProjectFromDraft：AI 草稿建项目', () => {
  const draft = {
    raw_title: '合同草稿',
    fields: { name: '某市百货有限公司诉乙某买卖合同纠纷', specified_date: '2026-11-02' },
    parties: [
      { client_id: 31, suggested_role: 'PRINCIPAL' },
      { client_id: null, suggested_role: 'OPPOSING' },
    ],
    lawyers: [{ lawyer_id: 12 }, { lawyer_id: null }],
  } as unknown as Parameters<typeof createProjectFromDraft>[0]

  it('承办律师优先用草稿匹配到的，当事人只带已匹配的', async () => {
    h.calls.length = 0
    h.responses['contracts:contracts/full'] = { id: 910 }
    await expect(createProjectFromDraft(draft, 7)).resolves.toEqual({ contractId: 910 })

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body).toMatchObject({ lawyer_ids: [12], start_date: '2026-11-02' })
    expect(body.parties).toEqual([{ client_id: 31, role: 'PRINCIPAL' }])
  })

  it('草稿没匹配到律师就退回当前登录律师；连项目名都没有时用 raw_title', async () => {
    h.calls.length = 0
    h.responses['contracts:contracts/full'] = { id: 911 }
    const noName = {
      raw_title: '某份合同.pdf',
      fields: {},
      parties: [],
      lawyers: [],
    } as unknown as Parameters<typeof createProjectFromDraft>[0]
    await createProjectFromDraft(noName, 7)

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body).toMatchObject({ name: '某份合同.pdf', lawyer_ids: [7], case_type: DEFAULT_CASE_TYPE })
    expect(body.parties).toBeUndefined()
  })

  it('合同接口没回 id 时 contractId 为 null（调用方按「建了但拿不到 id」处理）', async () => {
    h.calls.length = 0
    h.responses['contracts:contracts/full'] = {}
    await expect(createProjectFromDraft(draft, 7)).resolves.toEqual({ contractId: null })
  })
})

describe('createProject：子项目（= 后端案件）', () => {
  // 非诉类没有案件：给非诉建案件 = 非诉工作台永远不显示、只在案件列表里多一行幽灵数据。
  it('非诉类（advisor）只建合同，请求体不带 cases，也不去回查案件', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    await expect(
      createProject({ name: '某公司常法顾问项目', caseType: 'advisor', feeMode: 'FIXED', lawyerId: 7 }),
    ).resolves.toEqual({ contractId: 900, caseId: null, caseIds: [], failures: [] })

    const body = (callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json
    expect(body).not.toHaveProperty('cases')
    expect(h.calls.filter((c) => c.api === 'cases')).toHaveLength(0)
  })

  it('专项服务（special）同样不建案件', async () => {
    h.responses['contracts:contracts/full'] = { id: 901 }
    await expect(
      createProject({ name: '某专项法律服务', caseType: 'special', feeMode: 'FIXED', lawyerId: 7 }),
    ).resolves.toEqual({ contractId: 901, caseId: null, caseIds: [], failures: [] })
    expect(h.calls.filter((c) => c.api === 'cases')).toHaveLength(0)
  })

  it('诉讼类填了子项目：合同不带 cases，逐个走 cases/full（能带法院），系列案写同一 group_key', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases/full'] = { id: 901 }

    const result = await createProject({
      name: '某市百货系列案',
      caseType: 'civil',
      feeMode: 'FIXED',
      lawyerId: 7,
      representationStages: ['first_trial', 'second_trial'],
      seriesCase: true,
      subProjects: [
        { name: '诉甲公司', causeOfAction: '买卖合同纠纷', court: '广州市天河区人民法院' },
        { name: '诉乙公司', court: '广州市越秀区人民法院', lawyerIds: [7, 8] },
      ],
    })

    expect((callTo('contracts', 'contracts/full').opts as { json: Record<string, unknown> }).json).not.toHaveProperty(
      'cases',
    )

    const caseCalls = h.calls.filter((c) => c.api === 'cases' && c.path === 'cases/full')
    expect(caseCalls).toHaveLength(2)
    const first = (caseCalls[0]!.opts as { json: Record<string, unknown> }).json
    expect(first).toMatchObject({
      case: {
        name: '诉甲公司',
        contract_id: 900,
        status: 'active',
        case_type: 'civil',
        current_stage: 'first_trial', // 没选阶段时跟随合同代理阶段里第一个合法的
        cause_of_action: '买卖合同纠纷',
        group_key: 'contract-900',
        group_name: '某市百货系列案',
      },
      supervising_authorities: [{ name: '广州市天河区人民法院' }],
    })
    // 第二行没给案由 → 继承项目级；项目级也空就**不传这个键**（不编一个空串上去）
    const secondCase = ((caseCalls[1]!.opts as { json: Record<string, unknown> }).json.case ?? {}) as Record<
      string,
      unknown
    >
    expect(secondCase.name).toBe('诉乙公司')
    expect(secondCase.cause_of_action ?? '').toBe('')

    // 指派律师：没指定就落项目主办律师（不传 assignments 案件建出来没有主办人）；指定了就用指定的
    expect((first as { assignments?: unknown }).assignments).toEqual([{ lawyer_id: 7 }])
    expect((caseCalls[1]!.opts as { json: Record<string, unknown> }).json.assignments).toEqual([
      { lawyer_id: 7 },
      { lawyer_id: 8 },
    ])

    expect(result.contractId).toBe(900)
    expect(result.caseIds).toEqual([901, 901])
    expect(result.caseId).toBe(901)
    expect(result.failures).toEqual([])
  })

  it('某个子项目建失败：其余照建，失败项进 failures', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases/full'] = { id: 901 }
    h.failures['cases:cases/full'] = new Error('当前阶段必须属于代理阶段集合')

    const result = await createProject({
      name: '某案',
      caseType: 'civil',
      feeMode: 'FIXED',
      lawyerId: 7,
      subProjects: [{ name: '诉甲', stage: 'enforcement' }],
    })

    expect(result.contractId).toBe(900)
    expect(result.caseIds).toEqual([])
    expect(result.failures).toHaveLength(1)
    expect(result.failures[0]!).toMatchObject({ index: 0, name: '诉甲' })
    expect(result.failures[0]!.message).toContain('当前阶段必须属于代理阶段集合')
  })

  it('intl 没有可用阶段：不发 current_stage（编一个必 400）', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases/full'] = { id: 901 }
    await createProject({
      name: '某涉外仲裁案',
      caseType: 'intl',
      feeMode: 'FIXED',
      lawyerId: 7,
      representationStages: [],
      subProjects: [{ name: '主案' }],
    })
    const body = (callTo('cases', 'cases/full').opts as { json: Record<string, unknown> }).json
    expect((body.case as Record<string, unknown>)).not.toHaveProperty('current_stage')
  })
})
