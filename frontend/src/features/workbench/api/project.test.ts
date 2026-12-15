// @vitest-environment jsdom
/**
 * 「新建项目」接口层：两条容易错、且错了不报错的规则。
 *
 * ① **当前律师的兜底**：老登录态没有 `organization/me`，退回律师列表首位；两者都空才算失败。
 *    兜底写反（先列表后 me，或拿不到就返回 0）会让主办律师指派成别人/0 号。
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
})
const template = { sample: { label: '示例判决书' } } as unknown as Parameters<typeof uploadSampleMaterial>[0]

describe('currentLawyerId：先 me，失败退回律师列表首位', () => {
  it('me 端点可用就用它', async () => {
    h.responses['organization:me'] = { id: 7 }
    await expect(currentLawyerId()).resolves.toBe(7)
  })

  it('me 不可用时退回律师列表（裸数组与 {items} 两种形状都认）', async () => {
    h.failures['organization:me'] = new Error('404')
    h.responses['organization:lawyers'] = [{ id: 9 }]
    await expect(currentLawyerId()).resolves.toBe(9)

    h.responses['organization:lawyers'] = { items: [{ id: 11 }] }
    await expect(currentLawyerId()).resolves.toBe(11)
  })

  it('两条路都拿不到才算失败（不能返回 0 冒充）', async () => {
    h.responses['organization:lawyers'] = []
    await expect(currentLawyerId()).rejects.toThrow('无法确定当前律师')
    h.responses['organization:lawyers'] = { items: [] }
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
    ).resolves.toEqual({ contractId: 900, caseId: 901 })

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

describe('createProject：回查初始案件 id（建完自动生成卷宗要用）', () => {
  it('按 ?contract_id= 窄过滤查出刚建的案件；查不到也只是 caseId: null，不让建项目失败', async () => {
    h.responses['contracts:contracts/full'] = { id: 900 }
    h.responses['cases:cases'] = [{ id: 902, contract_id: 900 }]
    await expect(
      createProject({ name: '某案', caseType: 'civil', feeMode: 'FIXED', lawyerId: 7 }),
    ).resolves.toEqual({ contractId: 900, caseId: 902 })

    // 必须窄过滤：不过滤时后端只回前 200 条，客户一多刚建的案件就落在窗口外
    expect(callTo('cases', 'cases').opts).toEqual({ searchParams: { contract_id: '900', limit: '5' } })

    // 回查抛错：合同已经建好了，不能因为查不到案件就报「建项目失败」
    h.failures['cases:cases'] = new Error('网关超时')
    await expect(
      createProject({ name: '某案', caseType: 'civil', feeMode: 'FIXED', lawyerId: 7 }),
    ).resolves.toEqual({ contractId: 900, caseId: null })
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
