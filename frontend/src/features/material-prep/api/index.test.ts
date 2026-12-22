/**
 * material-prep api 层单测（node 环境）。
 *
 * mock 只打 HTTP 客户端工厂（@/lib/api 的 createApiClient）：四个不同 prefix 的
 * 客户端（inbox / client / pdf-splitting / 默认 core）各自可寻址，断言聚焦
 * 「请求参数构造」与「信封 / 缓存语义」（setPackStatusRemote 的草稿回写合并、
 * fetchAttachmentBytes 的同 key 复用与失败重试），不测 ky 本身。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { clients, uploadTimeout } = vi.hoisted(() => ({
  clients: [] as Array<{
    prefix: string
    get: ReturnType<typeof vi.fn>
    post: ReturnType<typeof vi.fn>
    put: ReturnType<typeof vi.fn>
    patch: ReturnType<typeof vi.fn>
    delete: ReturnType<typeof vi.fn>
  }>,
  uploadTimeout: 300_000,
}))

vi.mock('@/lib/api', () => ({
  UPLOAD_TIMEOUT_MS: uploadTimeout,
  createApiClient: (opts?: { prefix?: string }) => {
    const client = {
      prefix: opts?.prefix ?? '/api/v1',
      get: vi.fn(),
      post: vi.fn(),
      put: vi.fn(),
      patch: vi.fn(),
      delete: vi.fn(),
    }
    clients.push(client)
    return client
  },
}))

import {
  appendPackFiles,
  buildShareUrl,
  clearBytesCache,
  createPdfSplitJob,
  createUploadLink,
  deletePack,
  fetchAttachmentBytes,
  getPackDetail,
  getPdfSplitJob,
  listMaterialPacks,
  listPackCounts,
  listUploadLinks,
  ocrImage,
  renamePack,
  revokeUploadLink,
  rotateUploadLink,
  saveDraft,
  searchCases,
  searchClients,
  searchContracts,
  setPackStatusRemote,
  uploadPack,
} from './index'

/** 按前缀取 mock 客户端（模块加载时四个客户端已按 prefix 建好） */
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

/** fetchAttachmentBytes 的响应桩：可链 .arrayBuffer() */
function bytesResponse(buf: ArrayBuffer) {
  return Promise.resolve({ arrayBuffer: () => Promise.resolve(buf) })
}

beforeEach(() => {
  vi.clearAllMocks()
  clearBytesCache()
})

describe('收件箱资源封装', () => {
  it('listMaterialPacks：固定来源（手动+客户链接）+ has_attachments + pack_status + limit=50，signal 透传', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.get.mockReturnValueOnce(respond([]))
    const ac = new AbortController()
    await listMaterialPacks({ status: 'todo' }, ac.signal)
    expect(inbox.get).toHaveBeenCalledWith('messages', {
      searchParams: {
        source_type: 'manual_upload,client_upload',
        has_attachments: 'true',
        pack_status: 'todo',
        limit: '50',
      },
      signal: ac.signal,
    })
  })

  it('listMaterialPacks：有 cursor 才带上 cursor，limit 可覆盖', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.get.mockReturnValue(respond([]))
    const ac = new AbortController()
    await listMaterialPacks({ status: 'done', cursor: '2026-10-01 10:00:00|7', limit: 20 }, ac.signal)
    expect(inbox.get).toHaveBeenCalledWith('messages', {
      searchParams: {
        source_type: 'manual_upload,client_upload',
        has_attachments: 'true',
        pack_status: 'done',
        limit: '20',
        cursor: '2026-10-01 10:00:00|7',
      },
      signal: ac.signal,
    })
    // 无 cursor 时不发这个键（否则后端收到空游标可能拒绝/从头开始）
    await listMaterialPacks({ status: 'filed' })
    const [, opts] = inbox.get.mock.calls[1]! as [string, { searchParams: Record<string, string> }]
    expect(opts.searchParams).not.toHaveProperty('cursor')
  })

  it('listPackCounts：GET pack-counts，signal 透传', async () => {
    const inbox = client('/api/v1/inbox')
    const counts = { total: 5, todo: 2, done: 2, filed: 1 }
    inbox.get.mockReturnValueOnce(respond(counts))
    const ac = new AbortController()
    await expect(listPackCounts(ac.signal)).resolves.toEqual(counts)
    expect(inbox.get).toHaveBeenCalledWith('pack-counts', { signal: ac.signal })
  })

  it('getPackDetail 走 GET、deletePack 走 DELETE，同拼 messages/:id 路径', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.get.mockReturnValueOnce(respond({ id: 3 }))
    inbox.delete.mockReturnValueOnce(respond({ ok: true }))
    await getPackDetail(3)
    await deletePack(3)
    expect(inbox.get).toHaveBeenCalledWith('messages/3')
    expect(inbox.delete).toHaveBeenCalledWith('messages/3')
  })

  it('renamePack：PUT messages/:id，subject 进 json body', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.put.mockReturnValueOnce(respond({ ok: true }))
    await renamePack(3, '起诉状材料')
    expect(inbox.put).toHaveBeenCalledWith('messages/3', { json: { subject: '起诉状材料' } })
  })

  it('uploadPack：FormData 携带全部文件，subject 可选，超时走上传档位', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.post.mockReturnValue(respond({}))
    const f1 = new File(['a'], 'a.pdf', { type: 'application/pdf' })
    const f2 = new File(['b'], 'b.jpg', { type: 'image/jpeg' })

    await uploadPack([f1, f2], '新包标题')
    const withSubject = inbox.post.mock.calls[0]!
    expect(withSubject[0]).toBe('messages/upload')
    expect(withSubject[1].body).toBeInstanceOf(FormData)
    // FormData 取出的 File 是新包装对象（非同引用），按名与内容比对
    const filesOf = (fd: FormData) => fd.getAll('files').map((x) => (x as File).name)
    expect(filesOf(withSubject[1].body)).toEqual(['a.pdf', 'b.jpg'])
    expect(withSubject[1].body.get('subject')).toBe('新包标题')
    expect(withSubject[1].timeout).toBe(uploadTimeout)

    // 不带 subject：FormData 里不出现 subject 键
    await uploadPack([f1])
    const withoutSubject = inbox.post.mock.calls[1]!
    expect(withoutSubject[1].body.has('subject')).toBe(false)
    expect(filesOf(withoutSubject[1].body)).toEqual(['a.pdf'])
  })

  it('appendPackFiles：POST messages/:id/attachments，文件进 FormData', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.post.mockReturnValueOnce(respond({}))
    const f = new File(['x'], 'x.pdf')
    await appendPackFiles(7, [f])
    expect(inbox.post).toHaveBeenCalledWith('messages/7/attachments', expect.objectContaining({ timeout: uploadTimeout }))
    const [, opts] = inbox.post.mock.calls[0]! as [string, { body: FormData }]
    expect(opts.body.getAll('files')).toEqual([f])
    expect(opts.body.has('subject')).toBe(false)
  })

  it('saveDraft：PUT messages/:id/draft，整份草稿作为 draft 字段回写', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.put.mockReturnValueOnce(respond({}))
    const draft = { mats: [], segs: [], infos: [] }
    await saveDraft(7, draft)
    expect(inbox.put).toHaveBeenCalledWith('messages/7/draft', { json: { draft } })
  })
})

describe('setPackStatusRemote 只打标（服务端合并 draft_state）', () => {
  it('只发一条 status-only PATCH：不取整份草稿、不整份回写', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.patch.mockReturnValueOnce(respond({ ok: true }))
    await setPackStatusRemote(1, 'done')
    expect(inbox.patch).toHaveBeenCalledWith('messages/1/draft', { json: { status: 'done' } })
    // 关键：一旦先 GET 详情拿到 draft_state 再整份 PUT 回写，GET 与 PUT 之间落地的
    // 阅读器草稿保存就会被这份旧快照整份覆盖（打标报成功，拆分结果静默丢失）
    expect(inbox.get).not.toHaveBeenCalled()
    expect(inbox.put).not.toHaveBeenCalled()
  })

  it('打标与并发的草稿保存互不覆盖：整份草稿只由阅读器那条 PUT 写', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.patch.mockReturnValueOnce(respond({ ok: true }))
    inbox.put.mockReturnValue(respond({}))

    const judge = setPackStatusRemote(2, 'filed', { target: 'existing', caseId: 9 })
    // 打标在飞期间，阅读器（或另一 tab）落了一份新草稿
    const latest = { mats: [], segs: [], infos: [], status: 'todo' as const }
    await saveDraft(2, latest)
    await judge

    expect(
      inbox.put.mock.calls.map(([path, opts]) => [path, (opts as { json: unknown }).json]),
    ).toEqual([['messages/2/draft', { draft: latest }]])
    expect(inbox.patch).toHaveBeenCalledWith('messages/2/draft', {
      json: { status: 'filed', assign: { target: 'existing', caseId: 9 } },
    })
  })
})

describe('OCR 与检索', () => {
  it('ocrImage：POST ocr，Blob 以 page.png 文件名进 FormData', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.post.mockReturnValueOnce(respond({ width: 100, height: 50, blocks: [] }))
    const blob = new Blob(['png-bytes'], { type: 'image/png' })
    await ocrImage(blob)
    const [path, opts] = inbox.post.mock.calls[0]! as [string, { body: FormData }]
    expect(path).toBe('ocr')
    const file = opts.body.get('file')
    expect(file).toBeInstanceOf(File)
    expect((file as File).name).toBe('page.png')
  })

  it('searchCases：空白词短路返回 []（零请求）；非空带 q 与 limit=10 走 core 客户端', async () => {
    const core = client('/api/v1')
    await expect(searchCases('   ')).resolves.toEqual([])
    expect(core.get).not.toHaveBeenCalled()

    const rows = [{ id: 1, name: '案件A' }]
    core.get.mockReturnValueOnce(respond(rows))
    await expect(searchCases('王五')).resolves.toBe(rows)
    expect(core.get).toHaveBeenCalledWith('cases/cases/search', {
      searchParams: { q: '王五', limit: '10' },
      signal: undefined,
    })
  })

  it('searchClients：isOurClient 转字符串查询参数，signal 透传支持取消', async () => {
    const clientApi = client('/api/v1/client')
    clientApi.get.mockReturnValue(respond([]))
    const ac = new AbortController()
    await searchClients('李四', true, ac.signal)
    expect(clientApi.get).toHaveBeenCalledWith('parties/search', {
      searchParams: { keyword: '李四', is_our_client: 'true' },
      signal: ac.signal,
    })
    await searchClients('李四', false)
    expect(clientApi.get).toHaveBeenLastCalledWith('parties/search', {
      searchParams: { keyword: '李四', is_our_client: 'false' },
      signal: undefined,
    })
  })
})

describe('fetchAttachmentBytes 字节缓存', () => {
  it('同 messageId:partIndex 复用同一份 Promise（多次取字节只打一次接口）', async () => {
    const inbox = client('/api/v1/inbox')
    const buf = new ArrayBuffer(8)
    inbox.get.mockReturnValueOnce(bytesResponse(buf))
    const p1 = fetchAttachmentBytes(5, 0)
    const p2 = fetchAttachmentBytes(5, 0)
    expect(p1).toBe(p2)
    await expect(p1).resolves.toBe(buf)
    expect(inbox.get).toHaveBeenCalledTimes(1)
    expect(inbox.get).toHaveBeenCalledWith('messages/5/attachments/0/preview')
    // 不同附件不共享缓存
    inbox.get.mockReturnValueOnce(bytesResponse(buf))
    await fetchAttachmentBytes(5, 1)
    expect(inbox.get).toHaveBeenCalledTimes(2)
  })

  it('失败后清掉缓存条目：下次同 key 重新发请求（不把 rejection 缓存住）', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.get.mockReturnValueOnce(Promise.reject(new Error('网络中断')))
    await expect(fetchAttachmentBytes(9, 0)).rejects.toThrow('网络中断')
    const buf = new ArrayBuffer(4)
    inbox.get.mockReturnValueOnce(bytesResponse(buf))
    await expect(fetchAttachmentBytes(9, 0)).resolves.toBe(buf)
    expect(inbox.get).toHaveBeenCalledTimes(2)
  })
})

describe('PDF 拆分任务', () => {
  it('createPdfSplitJob：文件 + 模板三参数进 FormData，解析 job_id；getPdfSplitJob 按 id 查询', async () => {
    const pdfSplit = client('/api/v1/pdf-splitting')
    pdfSplit.post.mockReturnValueOnce(respond({ job_id: 'job-1' }))
    const f = new File(['pdf'], '材料.pdf')
    await expect(createPdfSplitJob(f)).resolves.toBe('job-1')
    const [path, opts] = pdfSplit.post.mock.calls[0]! as [string, { body: FormData }]
    expect(path).toBe('jobs')
    expect(opts.body.get('file')).toBeInstanceOf(File)
    expect((opts.body.get('file') as File).name).toBe('材料.pdf')
    expect(opts.body.get('template_key')).toBe('filing_materials_v1')
    expect(opts.body.get('split_mode')).toBe('content_analysis')
    expect(opts.body.get('ocr_profile')).toBe('accurate')

    const payload = { job_id: 'job-1', status: 'processing', progress: 10, segments: [], error_message: '' }
    pdfSplit.get.mockReturnValueOnce(respond(payload))
    await expect(getPdfSplitJob('job-1')).resolves.toBe(payload)
    expect(pdfSplit.get).toHaveBeenCalledWith('jobs/job-1')
  })
})

describe('客户上传链接封装', () => {
  it('createUploadLink 走 POST upload-links，载荷透传', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.post.mockReturnValueOnce(respond({ id: 1, token: 'tok' }))
    const payload = { title: '张三材料', note: '说明', client_name: '张三', contract_id: 9, expires_days: 30 }
    await createUploadLink(payload)
    expect(inbox.post).toHaveBeenCalledWith('upload-links', { json: payload })
  })

  it('listUploadLinks / revoke / rotate 拼对路径与方法', async () => {
    const inbox = client('/api/v1/inbox')
    inbox.get.mockReturnValueOnce(respond([]))
    await listUploadLinks()
    expect(inbox.get).toHaveBeenCalledWith('upload-links')
    inbox.post.mockReturnValueOnce(respond({ id: 1 }))
    await revokeUploadLink(3)
    expect(inbox.post).toHaveBeenCalledWith('upload-links/3/revoke')
    inbox.post.mockReturnValueOnce(respond({ id: 1, token: 'new' }))
    await rotateUploadLink(3)
    expect(inbox.post).toHaveBeenCalledWith('upload-links/3/rotate')
  })

  it('searchContracts：空关键字不打请求；有关键字带 slim + 关 facets 的最小载荷', async () => {
    const contracts = client('/api/v1/contracts')
    await expect(searchContracts('   ')).resolves.toEqual([])
    expect(contracts.get).not.toHaveBeenCalled()
    contracts.get.mockReturnValueOnce(respond({ items: [{ id: 9, name: '合同', filing_number: null }] }))
    await expect(searchContracts('合同')).resolves.toHaveLength(1)
    expect(contracts.get).toHaveBeenCalledWith('contracts', {
      searchParams: { search: '合同', slim: 'true', include_facets: 'false', page: '1', page_size: '10' },
      signal: undefined,
    })
  })

  it('buildShareUrl 用当前 origin 拼 /u/:token', () => {
    vi.stubGlobal('window', { location: { origin: 'https://app.example' } })
    expect(buildShareUrl('abc123')).toBe('https://app.example/u/abc123')
    vi.unstubAllGlobals()
  })
})
