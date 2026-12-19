/**
 * 归案链路单测（node 环境）。
 *
 * mock 只打 HTTP 客户端工厂（@/lib/api 的 createApiClient）：按 prefix 建出的
 * 客户端（/api/v1 核心、/api/v1/cases、/api/v1/client、/api/v1/contracts、
 * /api/v1/inbox、/api/v1/organization、/api/v1/pdf-splitting）各自可寻址，
 * 断言聚焦「每一步请求了什么路径 / body」，以及链路的容错语义（合同失败不阻断
 * 归案、单份绑定失败不中断其余分段、取不到律师直接抛错、切页失败降级整包上传）。
 * 端点形状取自后端 OpenAPI，不是猜的。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { clients, toastMock } = vi.hoisted(() => ({
  clients: [] as Array<{
    prefix: string
    get: ReturnType<typeof vi.fn>
    post: ReturnType<typeof vi.fn>
    delete: ReturnType<typeof vi.fn>
  }>,
  /** 切分降级提示走 toast.warning：归案本身照常成功，只是要说清有几份没切开 */
  toastMock: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn() }),
}))

vi.mock('sonner', () => ({ toast: toastMock }))

/**
 * 每个 prefix 只建一次桩实例：cases.ts 里 `createApiClient(...)` 写在函数体内
 * （currentLawyerId / ensureClient / uploadSegment），若每次都新建实例，
 * 用例在固定实例上挂的桩就打不中新实例，断言也无处取调用记录。
 * 按 prefix 复用既符合真实语义（ky 客户端本就该复用），也让断言稳定。
 */
vi.mock('@/lib/api', () => ({
  // 切页走 pdf-split 的客户端，会用这个超时常量；mock 里缺导出会被 vitest 直接拦下
  UPLOAD_TIMEOUT_MS: 300_000,
  createApiClient: (opts?: { prefix?: string }) => {
    const prefix = opts?.prefix ?? '/api/v1'
    const existing = clients.find((x) => x.prefix === prefix)
    if (existing) return existing
    const client = { prefix, get: vi.fn(), post: vi.fn(), delete: vi.fn() }
    clients.push(client)
    return client
  },
}))

import { assignPack, currentLawyerId, searchCases } from './cases'
import { bindProvenance } from './assign-provenance'

/** 按 prefix 取第一个客户端桩（模块加载即建好的那几个用它断言） */
function client(prefix: string) {
  const c = clients.find((x) => x.prefix === prefix)
  if (!c) throw new Error(`客户端 ${prefix} 未创建`)
  return c
}

/** ky ResponsePromise 形状桩：同步可链 .json()，await 得 body */
function respond(body: unknown) {
  const p = Promise.resolve(body)
  return Object.assign(p, { json: () => p })
}

/** 失败桩：与 ky 一致，await 与 .json() 都抛 */
function fail(error: Error) {
  const p = Promise.reject(error)
  p.catch(() => {}) // 用例里必然 await / catch，这里只防未处理 rejection 噪音
  return Object.assign(p, { json: () => p })
}

/** 附件字节桩：区分「原始整包」与「后端切出来的小 PDF」，便于断言传上去的是哪一份 */
function blobBody(text: string) {
  return respond({ blob: () => Promise.resolve(new Blob([text])) })
}

const ORIGINAL_PDF = 'original-164-pages'

/** 读 multipart body 里的文件内容（body 是 FormData，files 字段是 File） */
async function uploadedFileText(call: unknown[]): Promise<string> {
  const body = (call[1] as { body: FormData }).body
  const file = body.get('files') as File
  return await file.text()
}

/**
 * 确保某前缀的客户端桩已存在：/api/v1/organization 只有在 currentLawyerId 里才会
 * `createApiClient` 现建，用例若在调用前就挂桩，必须先把它“提出来”（按 prefix
 * 复用实例，见文件头 mock 说明）。
 */
function ensurePrefix(prefix: string) {
  if (!clients.some((c) => c.prefix === prefix)) {
    clients.push({ prefix, get: vi.fn(), post: vi.fn(), delete: vi.fn() })
  }
}

/** 某一前缀所有实例收到的请求（跨「函数体内现建」的多个实例汇总） */
function callsOf(prefix: string, method: 'get' | 'post' | 'delete'): unknown[][] {
  return clients
    .filter((c) => c.prefix === prefix)
    .flatMap((c) => c[method].mock.calls as unknown[][])
}

/**
 * 给某前缀**所有现存实例**挂桩。
 *
 * ⚠️ `currentLawyerId` / `ensureClient` 里的 `createApiClient(...)` 写在函数体内，
 * 每次调用都新建实例 —— 只对第一个实例 `mockReturnValue` 只能影响其中一次调用。
 * 所以统一用 mockImplementation 批量挂，并在 beforeEach 里批量挂一次；
 * 断言一律走 callsOf（台账），不绑定具体实例。
 */
function stubAll(prefix: string, handlers: { get?: (path: string, opts?: RequestOptions) => unknown; post?: (path: string, opts?: RequestOptions) => unknown; delete?: (path: string, opts?: RequestOptions) => unknown }) {
  ensurePrefix(prefix)
  for (const c of clients.filter((x) => x.prefix === prefix)) {
    if (handlers.get) c.get.mockImplementation((path: string, opts?: RequestOptions) => handlers.get!(path, opts))
    if (handlers.post) c.post.mockImplementation((path: string, opts?: RequestOptions) => handlers.post!(path, opts))
    if (handlers.delete) c.delete.mockImplementation((path: string, opts?: RequestOptions) => handlers.delete!(path, opts))
  }
}

type RequestOptions = { searchParams?: Record<string, string>; json?: unknown }

const SEGMENT = { name: '起诉状', partIndex: 0, pageStart: 1, pageEnd: 3, segmentRef: 'seg-a' }

/** 归案默认桩：律师 42 / 客户 5 / 合同 88 / 案件 3001 / 附件 101 / 绑定成功 */
function stubHappyPath() {
  stubAll('/api/v1/organization', { get: () => respond({ id: 42 }) })
  // 客户库默认查空：ensureClient 先检索客户库，查空才建（见「归案不重复建客户」）
  stubAll('/api/v1/client', { get: () => respond([]), post: () => respond({ id: 5 }) })
  stubAll('/api/v1/contracts', { post: () => respond({ id: 88 }) })
  stubAll('/api/v1/inbox', { get: () => blobBody(ORIGINAL_PDF) })
  stubAll('/api/v1/pdf-splitting', { post: () => respond({ blob: () => Promise.resolve(new Blob(['[2,3]'])) }) })
  stubAll('/api/v1/cases', {
    get: () => respond({ name: '既有案件' }),
    post: (path: string) => {
      if (path === 'cases/full') return respond({ id: 3001, name: '谭某某借款纠纷' })
      if (path.endsWith('/materials/upload')) return respond({ attachment_ids: [101] })
      return respond({})
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  stubHappyPath()
})

/** 取归案里某次切页请求的 body（FormData：file / page_start / page_end） */
function extractCalls(): FormData[] {
  return callsOf('/api/v1/pdf-splitting', 'post').map(
    (c) => (c[1] as { body: FormData }).body,
  )
}

describe('searchCases', () => {
  it('空白关键字短路返回 []，不发请求', async () => {
    await expect(searchCases('   ')).resolves.toEqual([])
    expect(callsOf('/api/v1', 'get')).toEqual([])
  })

  it('非空关键字带 q 与 limit=10，signal 透传支持取消', async () => {
    const core = client('/api/v1')
    core.get.mockReturnValue(respond([{ id: 1 }]))
    const ac = new AbortController()
    await expect(searchCases('谭某某', ac.signal)).resolves.toEqual([{ id: 1 }])
    expect(core.get).toHaveBeenCalledWith('cases/cases/search', {
      searchParams: { q: '谭某某', limit: '10' },
      signal: ac.signal,
    })
  })
})

describe('currentLawyerId', () => {
  it('优先取 /organization/me 的 id，命中即不再查律师列表', async () => {
    await expect(currentLawyerId()).resolves.toBe(42)
    expect(callsOf('/api/v1/organization', 'get')).toEqual([['me']])
  })

  it('me 返回 200 却没有 id 时抛错，绝不回落律师列表第一条', async () => {
    stubAll('/api/v1/organization', {
      get: (path) => (path === 'me' ? respond({}) : respond([{ id: 9 }])),
    })
    await expect(currentLawyerId()).rejects.toThrow('无法确定当前律师，请重新登录')
    // 回落律师列表第一条会把无关律师写成主办/签约律师：连列表都不许查
    expect(callsOf('/api/v1/organization', 'get').map((c) => c[0])).toEqual(['me'])
  })

  it('me 响应体为 null 时同样抛错，不猜律师 id', async () => {
    stubAll('/api/v1/organization', {
      get: (path) => (path === 'me' ? respond(null) : respond({ items: [{ id: 11 }] })),
    })
    await expect(currentLawyerId()).rejects.toThrow('无法确定当前律师，请重新登录')
  })

  it('me 请求失败时抛错提示重新登录', async () => {
    stubAll('/api/v1/organization', {
      get: (path) => (path === 'me' ? fail(new Error('401')) : respond([])),
    })
    await expect(currentLawyerId()).rejects.toThrow('无法确定当前律师，请重新登录')
  })
})

describe('assignPack：target=new', () => {
  it('建案失败时删掉刚建的委托合同：孤儿合同不留库，重试不会再堆一份', async () => {
    stubAll('/api/v1/contracts', {
      post: () => respond({ id: 9001 }),
      delete: () => respond({ success: true }),
    })
    stubAll('/api/v1/cases', { post: () => fail(new Error('500')) })
    const opts = {
      messageId: 9,
      target: 'new' as const,
      caseName: '重试归案借款纠纷',
      parties: { our: '某某银行', their: '谭某某' },
      segments: [],
    }

    await expect(assignPack(opts)).rejects.toThrow('500')
    await expect(assignPack(opts)).rejects.toThrow('500')
    // 建案没成：刚建的合同挂不上案件就是孤儿，不删掉重试一次就又多一份同名合同
    expect(callsOf('/api/v1/contracts', 'delete').map((c) => c[0])).toEqual(['contracts/9001', 'contracts/9001'])
  })

  it('建客户 → 建合同 → 建案 → 逐段绑定，返回归案摘要', async () => {
    const res = await assignPack({
      messageId: 9,
      target: 'new',
      caseName: '谭某某借款纠纷',
      court: '某某人民法院',
      cause: '金融借款合同纠纷',
      targetAmount: '100000',
      parties: { our: '某某银行', their: '谭某某、梁某某' },
      segments: [SEGMENT],
    })

    expect(res).toEqual({
      caseId: 3001,
      caseName: '谭某某借款纠纷',
      contractId: 88,
      boundCount: 1,
      unsplitCount: 0,
    })

    // 我方 + 两个对方各建一次客户；含「银行」字样的按机构主体建档
    // （不是 legal：这条链路拿不到法定代表人，见 party-org.ts 的口径说明）
    const clientBodies = callsOf('/api/v1/client', 'post').map(
      (c) => (c[1] as { json: { name: string; is_our_client: boolean; client_type: string } }).json,
    )
    expect(clientBodies.map((j) => j.name)).toEqual(['某某银行', '谭某某', '梁某某'])
    expect(clientBodies.map((j) => j.is_our_client)).toEqual([true, false, false])
    expect(clientBodies.map((j) => j.client_type)).toEqual(['non_legal_org', 'natural', 'natural'])

    // 合同必须带代理阶段（不给的话详情页与左栏程序节点条画不出来）
    const [contractPath, contractReq] = callsOf('/api/v1/contracts', 'post')[0]!
    expect(contractPath).toBe('contracts/full')
    expect((contractReq as { json: { representation_stages: string[] } }).json.representation_stages).toEqual([
      'first_trial',
      'second_trial',
      'enforcement',
    ])

    // 案件一次建齐：当事人 / 主办律师 / 管辖法院
    const caseCalls = callsOf('/api/v1/cases', 'post')
    const caseBody = (
      caseCalls.find((c) => c[0] === 'cases/full')![1] as {
        json: {
          parties: Array<{ legal_status: string }>
          assignments: Array<{ lawyer_id: number }>
          supervising_authorities: Array<{ name: string; authority_type: string }>
          case: { cause_of_action: string; target_amount: string | null }
        }
      }
    ).json
    expect(caseBody.parties.map((p) => p.legal_status)).toEqual(['plaintiff', 'defendant', 'defendant'])
    expect(caseBody.assignments).toEqual([{ lawyer_id: 42 }])
    expect(caseBody.supervising_authorities).toEqual([{ name: '某某人民法院', authority_type: 'trial' }])
    expect(caseBody.case).toMatchObject({ cause_of_action: '金融借款合同纠纷', target_amount: '100000' })

    // 绑定打到新建案件 id 上
    expect(caseCalls.map((c) => c[0]).filter((p) => String(p).includes('materials'))).toEqual([
      '3001/materials/upload',
      '3001/materials/bind',
    ])
  })

  it('机构当事人按机构建档且不写占位法定代表人：非白名单机构名不判成自然人，也不塞「某某」', async () => {
    await assignPack({
      messageId: 9,
      target: 'new',
      parties: { our: '某某商行', their: '甲某' },
      segments: [],
    })

    const bodies = callsOf('/api/v1/client', 'post').map(
      (c) => (c[1] as { json: { name: string; client_type: string; legal_representative?: string } }).json,
    )
    expect(bodies.map((j) => j.name)).toEqual(['某某商行', '甲某'])
    expect(bodies.map((j) => j.client_type)).toEqual(['non_legal_org', 'natural'])
    // 这条链路拿不到法定代表人：留空让律师补录，绝不写占位串——「某某」会随
    // 授权委托书、法定代表人身份证明书、立案报文进对外文书。
    expect(bodies.map((j) => j.legal_representative ?? '')).toEqual(['', ''])
  })

  it('合同建不出来不阻断归案，contractId 回落为 null', async () => {
    stubAll('/api/v1/contracts', { post: () => fail(new Error('500')) })
    const res = await assignPack({
      messageId: 9,
      target: 'new',
      parties: { our: '', their: '' },
      segments: [],
    })
    expect(res.contractId).toBeNull()
    expect(res.caseId).toBe(3001)
    expect(res.boundCount).toBe(0)
  })

  it('合同建不出来时要警告律师：案件已建但无委托合同，OA 立案需补建', async () => {
    stubAll('/api/v1/contracts', { post: () => fail(new Error('500')) })
    const res = await assignPack({
      messageId: 9,
      target: 'new',
      caseName: '谭某某借款纠纷',
      parties: { our: '', their: '' },
      segments: [],
    })
    expect(res.contractId).toBeNull()
    expect(toastMock.warning).toHaveBeenCalledWith(expect.stringContaining('委托合同'), {
      id: 'assign-contract',
    })
  })

  it('当事人为空时既不建客户，也不在案件里塞当事人与管辖法院', async () => {
    await assignPack({ messageId: 9, target: 'new', parties: { our: '', their: '' }, segments: [] })
    expect(callsOf('/api/v1/client', 'post')).toEqual([])
    const caseBody = (
      callsOf('/api/v1/cases', 'post').find((c) => c[0] === 'cases/full')![1] as {
        json: { parties: unknown[]; supervising_authorities: unknown[] }
      }
    ).json
    expect(caseBody.parties).toEqual([])
    expect(caseBody.supervising_authorities).toEqual([])
  })

  it('附件取不到时跳过该段，其余段照常绑定', async () => {
    // 第一个分段取不到字节，第二个正常
    let nth = 0
    stubAll('/api/v1/inbox', {
      get: () => {
        nth += 1
        return nth === 1 ? fail(new Error('410')) : blobBody(ORIGINAL_PDF)
      },
    })

    const res = await assignPack({
      messageId: 9,
      target: 'new',
      parties: { our: '', their: '' },
      segments: [SEGMENT, { ...SEGMENT, name: '证据', partIndex: 1 }],
    })
    expect(res.boundCount).toBe(1)
    expect(callsOf('/api/v1/cases', 'post').filter((c) => String(c[0]).endsWith('/materials/bind'))).toHaveLength(1)
  })

  it('上传未返回附件 id 时该段不建材料', async () => {
    stubAll('/api/v1/cases', {
      post: (path) => {
        if (path === 'cases/full') return respond({ id: 3001, name: '案件' })
        if (path.endsWith('/materials/upload')) return respond({ attachment_ids: [] })
        return respond({})
      },
    })

    const res = await assignPack({
      messageId: 9,
      target: 'new',
      parties: { our: '', their: '' },
      segments: [SEGMENT],
    })
    expect(res.boundCount).toBe(0)
    expect(callsOf('/api/v1/cases', 'post').some((c) => String(c[0]).endsWith('/materials/bind'))).toBe(false)
  })

  it('单段绑定失败不中断后续分段', async () => {
    let bindCalls = 0
    stubAll('/api/v1/cases', {
      post: (path) => {
        if (path === 'cases/full') return respond({ id: 3001, name: '案件' })
        if (path.endsWith('/materials/upload')) return respond({ attachment_ids: [101] })
        bindCalls += 1
        return bindCalls === 1 ? fail(new Error('409')) : respond({})
      },
    })

    const res = await assignPack({
      messageId: 9,
      target: 'new',
      parties: { our: '', their: '' },
      segments: [SEGMENT, { ...SEGMENT, name: '证据' }],
    })
    expect(bindCalls).toBe(2)
    expect(res.boundCount).toBe(1)
  })

  it('后端未返回案件 id 时抛出建案失败', async () => {
    stubAll('/api/v1/cases', { post: () => respond({}) })
    await expect(
      assignPack({ messageId: 9, target: 'new', parties: { our: '', their: '' }, segments: [] }),
    ).rejects.toThrow('建案失败：后端未返回案件 id')
  })

  /** cases/full 请求里的当事人列表 */
  function caseParties(): unknown[] {
    const call = callsOf('/api/v1/cases', 'post').find((c) => c[0] === 'cases/full')!
    return (call[1] as { json: { parties: unknown[] } }).json.parties
  }

  it('建客户全部失败时案件照常建成，但收尾点名缺失当事人（parties 为空）', async () => {
    stubAll('/api/v1/client', { post: () => fail(new Error('500')) })
    const res = await assignPack({ messageId: 9, target: 'new', parties: { our: '甲公司', their: '乙某、丙某' }, segments: [] })
    expect(res.caseId).toBe(3001)
    expect(caseParties()).toEqual([])
    expect(toastMock.warning).toHaveBeenCalledWith(
      expect.stringContaining('3 位当事人未能建进客户库（甲公司、乙某、丙某）'),
      { id: 'assign-party' },
    )
  })

  it('仅一位对方建客户失败时其余当事人照建，提示只点名失败的那位', async () => {
    let nth = 0
    stubAll('/api/v1/client', { post: () => (++nth === 2 ? fail(new Error('400')) : respond({ id: 5 })) })
    await assignPack({
      messageId: 9,
      target: 'new',
      parties: { our: '甲公司', their: '乙某、丙某' },
      segments: [],
    })
    expect(caseParties()).toHaveLength(2)
    expect(toastMock.warning).toHaveBeenCalledWith(
      expect.stringContaining('1 位当事人未能建进客户库（乙某）'),
      { id: 'assign-party' },
    )
  })

  it('未指定 caseName 时用「新材料」兜底命名合同与案件', async () => {
    await assignPack({ messageId: 9, target: 'new', parties: { our: '', their: '' }, segments: [] })
    expect((callsOf('/api/v1/contracts', 'post')[0]![1] as { json: { name: string } }).json.name).toBe(
      '新材料·委托合同',
    )
    expect(
      (callsOf('/api/v1/cases', 'post').find((c) => c[0] === 'cases/full')![1] as {
        json: { case: { name: string } }
      }).json.case.name,
    ).toBe('新材料归案案件')
  })
})

/** 客户库去重：同一当事人再次归案不能再建一条同名客户（主体被拆成多条 client id 后，关联历史再合不回来） */
describe('assignPack：归案不重复建客户', () => {
  /** 状态化客户库桩：POST clients 落库并发 id，parties/search 按关键字回库里真实命中 */
  function stubClientLibrary() {
    const rows: { id: number; name: string }[] = []
    stubAll('/api/v1/client', {
      get: (_p, o) => respond(rows.filter((r) => r.name.includes(o?.searchParams?.keyword ?? ''))),
      post: (_p, o) => {
        const row = { id: 7001 + rows.length, name: (o?.json as { name: string }).name }
        rows.push(row)
        return respond({ id: row.id })
      },
    })
    return rows
  }
  it('相同当事人第二次归案复用既有客户 id，客户库不再多出同名记录', async () => {
    const rows = stubClientLibrary()
    const parties = { our: '某某银行', their: '谭某某、梁某某' }
    await assignPack({ messageId: 9, target: 'new', caseName: '首案', parties, segments: [] })
    await assignPack({ messageId: 10, target: 'new', caseName: '再案', parties, segments: [] })
    // 三个人各建一次客户；第二次归案三条都命中客户库，POST 次数不再增长
    expect(rows.map((r) => r.name)).toEqual(['某某银行', '谭某某', '梁某某'])
    expect(callsOf('/api/v1/client', 'post')).toHaveLength(3)
    const partyIds = callsOf('/api/v1/cases', 'post').filter((c) => c[0] === 'cases/full')
      .map((c) => (c[1] as { json: { parties: { client_id: number }[] } }).json.parties.map((p) => p.client_id))
    expect(partyIds).toEqual([[7001, 7002, 7003], [7001, 7002, 7003]])
  })
})

describe('assignPack：按分段切页', () => {
  const SOURCE = { partIndex: 0, n: '卷宗.pdf', k: 'pdf' as const, pages: 10 }
  const casesPostPaths = () => callsOf('/api/v1/cases', 'post').map((c) => String(c[0]))

  it('分段覆盖整份素材（1..pages）时不切，直接整包上传', async () => {
    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [{ name: '整卷', partIndex: 0, pageStart: 1, pageEnd: 10, segmentRef: 'seg-whole' }],
      sources: [SOURCE],
    })

    expect(res.unsplitCount).toBe(0)
    expect(callsOf('/api/v1/pdf-splitting', 'post')).toEqual([])
    const upload = callsOf('/api/v1/cases', 'post').find((c) => String(c[0]).endsWith('/materials/upload'))!
    await expect(uploadedFileText(upload)).resolves.toBe(ORIGINAL_PDF)
  })

  it('部分覆盖时先调切页端点，再上传切好的 PDF', async () => {
    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [{ name: '起诉状', partIndex: 0, pageStart: 2, pageEnd: 3, segmentRef: 'seg-a' }],
      sources: [SOURCE],
    })

    expect(res).toMatchObject({ boundCount: 1, unsplitCount: 0 })

    const [body] = extractCalls()
    expect(body!.get('page_start')).toBe('2')
    expect(body!.get('page_end')).toBe('3')
    expect(body!.get('file')).toBeInstanceOf(File)

    // 上传的是切出来的那份，不是整包
    const upload = callsOf('/api/v1/cases', 'post').find((c) => String(c[0]).endsWith('/materials/upload'))!
    await expect(uploadedFileText(upload)).resolves.toBe('[2,3]')
    expect(casesPostPaths()).toEqual(['55/materials/upload', '55/materials/bind'])
  })

  it('每段按自己的页范围切，多次分段各切一次', async () => {
    await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [
        { name: '起诉状', partIndex: 0, pageStart: 1, pageEnd: 2, segmentRef: 'seg-a' },
        { name: '证据', partIndex: 0, pageStart: 3, pageEnd: 10, segmentRef: 'seg-b' },
      ],
      sources: [SOURCE],
    })

    expect(extractCalls().map((b) => [b.get('page_start'), b.get('page_end')])).toEqual([
      ['1', '2'],
      ['3', '10'],
    ])
    // 同一份素材只下载一次（切页输入按 partIndex 缓存）
    expect(callsOf('/api/v1/inbox', 'get')).toHaveLength(1)
    expect(casesPostPaths().filter((p) => p.endsWith('/materials/bind'))).toHaveLength(2)
  })

  it('切页失败降级为整包上传：归案不挂，并提示未能切分', async () => {
    stubAll('/api/v1/pdf-splitting', { post: () => fail(new Error('500')) })

    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [
        { name: '起诉状', partIndex: 0, pageStart: 2, pageEnd: 3, segmentRef: 'seg-a' },
        { name: '证据', partIndex: 0, pageStart: 4, pageEnd: 5, segmentRef: 'seg-b' },
      ],
      sources: [SOURCE],
    })

    expect(res).toMatchObject({ boundCount: 2, unsplitCount: 2 })
    const uploads = callsOf('/api/v1/cases', 'post').filter((c) => String(c[0]).endsWith('/materials/upload'))
    expect(uploads).toHaveLength(2)
    for (const upload of uploads) {
      await expect(uploadedFileText(upload)).resolves.toBe(ORIGINAL_PDF)
    }
    expect(toastMock.warning).toHaveBeenCalledWith(expect.stringContaining('部分材料未能切分'), {
      id: 'assign',
    })
  })

  it('素材页数未知（图片/Office 转出）时按整包上传，不猜页范围', async () => {
    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [{ name: '照片证据', partIndex: 0, pageStart: 1, pageEnd: 1, segmentRef: 'seg-photo' }],
      sources: [{ partIndex: 0, n: '照片证据.jpg', k: 'photo', pages: 0 }],
    })

    expect(callsOf('/api/v1/pdf-splitting', 'post')).toEqual([])
    expect(res).toMatchObject({ boundCount: 1, unsplitCount: 0 })
  })

  it('页数未知（pagesUnknown）的源带旋转时仍整包上传，不拿猜的页号切页', async () => {
    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [
        { name: '整卷', partIndex: 0, pageStart: 1, pageEnd: 1, segmentRef: 'seg-a', rotations: '1:90' },
      ],
      // pages=1 是页数读不出来时的兜底值，段的 1..1 是猜的页范围
      sources: [{ partIndex: 0, n: '卷宗.pdf', k: 'pdf', pages: 1, pagesUnknown: true }],
    })

    // 拿猜的 1..1 去切页会把整卷静默截成第 1 页，所以一次切页请求都不该发
    expect(callsOf('/api/v1/pdf-splitting', 'post')).toEqual([])
    const upload = callsOf('/api/v1/cases', 'post').find((c) => String(c[0]).endsWith('/materials/upload'))!
    await expect(uploadedFileText(upload)).resolves.toBe(ORIGINAL_PDF)
    expect(res.unsplitCount).toBe(0)
    // 角度没落地必须让律师知道：整包上传等于原始方向
    expect(toastMock.warning).toHaveBeenCalledWith(expect.stringContaining('旋转未能生效'), {
      id: 'assign-rotation',
    })
  })

  it('全部切分成功时不提示降级', async () => {
    await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [{ name: '起诉状', partIndex: 0, pageStart: 2, pageEnd: 3, segmentRef: 'seg-a' }],
      sources: [SOURCE],
    })

    expect(toastMock.warning).not.toHaveBeenCalled()
  })
})

describe('assignPack：target=existing', () => {
  it('只取案件名，不建客户与合同，然后逐段绑定到该案件', async () => {
    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '某某银行', their: '谭某某' },
      segments: [SEGMENT],
    })

    expect(res).toEqual({
      caseId: 55,
      caseName: '既有案件',
      contractId: null,
      boundCount: 1,
      unsplitCount: 0,
    })
    expect(callsOf('/api/v1/cases', 'get')).toEqual([['cases/55']])
    expect(callsOf('/api/v1/client', 'post')).toEqual([])
    expect(callsOf('/api/v1/contracts', 'post')).toEqual([])
    expect(callsOf('/api/v1/cases', 'post').map((c) => c[0])).toEqual([
      '55/materials/upload',
      '55/materials/bind',
    ])
  })

  it('案件详情取不到名字时 caseName 回落空串（不因取名失败而中止归案）', async () => {
    stubAll('/api/v1/cases', { get: () => respond({}), post: () => respond({}) })
    const res = await assignPack({
      messageId: 9,
      target: 'existing',
      caseId: 55,
      parties: { our: '', their: '' },
      segments: [],
    })
    expect(res.caseName).toBe('')
  })
})

/**
 * P0-1 归案溯源：前端必须把「材料包消息 id + 段 id」带进 bind items，
 * 否则后端段级匹配永远不生效（起草 RAG 只能退回重新抽纯文本）。
 * 后端只在 source_message_id 非 null 时刷新溯源，所以拿不到有效值时**一个键都不传**。
 */
describe('assignPack：归案溯源字段', () => {
  /** 每次 materials/bind 的 items[0] */
  function bindItems(): Record<string, unknown>[] {
    return callsOf('/api/v1/cases', 'post')
      .filter((c) => String(c[0]).endsWith('/materials/bind'))
      .map((c) => (c[1] as { json: { items: Record<string, unknown>[] } }).json.items[0]!)
  }

  const base = { target: 'existing' as const, caseId: 55, parties: { our: '', their: '' } }

  it('bind items 带 source_message_id + source_segment_ref（逐段各自的段 id）', async () => {
    await assignPack({
      ...base,
      messageId: 9,
      segments: [SEGMENT, { ...SEGMENT, name: '证据', segmentRef: 'seg-b' }],
    })
    expect(bindItems()).toEqual([
      { attachment_id: 101, category: 'party', type_name: '起诉状', side: 'our', source_message_id: 9, source_segment_ref: 'seg-a' },
      { attachment_id: 101, category: 'party', type_name: '证据', side: 'our', source_message_id: 9, source_segment_ref: 'seg-b' },
    ])
  })

  it('messageId 非法（0 / 负数 / 小数 / NaN / undefined）时不传任何溯源键，而不是塞脏值', async () => {
    for (const bad of [0, -1, 1.5, Number.NaN, undefined as unknown as number]) {
      vi.clearAllMocks()
      stubHappyPath()
      await assignPack({ ...base, messageId: bad, segments: [SEGMENT] })
      const items = bindItems()
      expect(items).toHaveLength(1)
      expect(items[0]).not.toHaveProperty('source_message_id')
      expect(items[0]).not.toHaveProperty('source_segment_ref')
      // 归案本身照常完成（溯源是附加信息，不该拦住绑材料）
      expect(items[0]).toMatchObject({ attachment_id: 101, type_name: '起诉状' })
    }
  })

  it('段 id 空白时仍传 message_id（包级哈希匹配可独立生效），但不传空串段 ref', async () => {
    await assignPack({ ...base, messageId: 9, segments: [{ ...SEGMENT, segmentRef: '   ' }] })
    expect(bindItems()[0]).toEqual({
      attachment_id: 101, category: 'party', type_name: '起诉状', side: 'our', source_message_id: 9,
    })
  })

  it('不传 source_file_hash（后端自算，前端传了就是越权伪造）', async () => {
    await assignPack({ ...base, messageId: 9, segments: [SEGMENT] })
    expect(bindItems()[0]).not.toHaveProperty('source_file_hash')
  })
})

describe('bindProvenance：溯源字段收窄口径', () => {
  it('有效 message id + 段 id → 两个键都给，段 id 去首尾空白', () => {
    expect(bindProvenance(9, 'seg-a')).toEqual({ source_message_id: 9, source_segment_ref: 'seg-a' })
    expect(bindProvenance(9, '  seg-a  ')).toEqual({ source_message_id: 9, source_segment_ref: 'seg-a' })
  })

  it('段 id 缺失/空白 → 只给 message_id（不给空串）', () => {
    expect(bindProvenance(9, '')).toEqual({ source_message_id: 9 })
    expect(bindProvenance(9, undefined)).toEqual({ source_message_id: 9 })
  })

  it('message id 不是正整数 → 一个键都不给', () => {
    expect(bindProvenance(0, 'seg-a')).toEqual({})
    expect(bindProvenance(-3, 'seg-a')).toEqual({})
    expect(bindProvenance(2.5, 'seg-a')).toEqual({})
    expect(bindProvenance(Number.NaN, 'seg-a')).toEqual({})
    expect(bindProvenance(Number.POSITIVE_INFINITY, 'seg-a')).toEqual({})
    expect(bindProvenance(undefined as unknown as number, 'seg-a')).toEqual({})
  })
})
