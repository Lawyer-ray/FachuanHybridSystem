/**
 * evidence api 层的路径 / body / 超时锁定（node 环境）。
 *
 * 这层每个函数都只是「拼路径 + 塞 body」，看着没什么可测——但这里出错**全是静默的**：
 * 路径少一段会 404，上传的 FormData 走错字段会发出空请求，沿用默认 10s 超时会把
 * 50MB 的证据文件在慢网上掐断，而 tsc / eslint 一个字都不会说。
 *
 * 四条主线：
 * 1. 客户端用**默认 prefix**（`/api/v1`），所以路径一律以 `evidence/` 开头；写成
 *    `prefix: '/evidence'` 会把 `/api/v1` 整段覆盖掉（prefix 是覆盖不是拼接）；
 * 2. GET 的 `signal` 必须透传（react-query 靠它作废过期请求）；
 * 3. 写操作的 body 走 `json:`，上传走 `body: FormData` + 上传档超时；
 * 4. 错误直接抛给调用方，api 层不许吞。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { get, post, patch, del, createApiClient } = vi.hoisted(() => {
  const get = vi.fn()
  const post = vi.fn()
  const patch = vi.fn()
  const del = vi.fn()
  const client = { get, post, patch, delete: del }
  const createApiClient = vi.fn(() => client)
  return { get, post, patch, del, createApiClient }
})

vi.mock('@/lib/api', () => ({
  UPLOAD_TIMEOUT_MS: 300_000,
  createApiClient: () => createApiClient(),
}))

import * as api from './api'

/** 模块加载时建实例的入参：beforeEach 的 clearAllMocks 会抹掉痕迹，先记下来 */
const clientInitArgs = createApiClient.mock.calls[0]

const json = <T,>(value: T) => ({ json: () => Promise.resolve(value) })

beforeEach(() => {
  vi.clearAllMocks()
})

describe('evidence api：客户端与路径', () => {
  it('用默认 prefix 建客户端（路径自带 evidence/，别把 /api/v1 覆盖掉）', () => {
    expect(clientInitArgs).toEqual([])
  })

  it('listCaseEvidenceLists：GET evidence/cases/{caseId}/lists，并透传 signal', async () => {
    const controller = new AbortController()
    get.mockReturnValue(json({ case_id: 7, case_name: '甲诉乙', lists: [] }))

    const res = await api.listCaseEvidenceLists(7, controller.signal)

    expect(res.case_id).toBe(7)
    expect(get).toHaveBeenCalledWith('evidence/cases/7/lists', { signal: controller.signal })
  })

  it('getEvidenceList：GET evidence/lists/{listId}', async () => {
    get.mockReturnValue(json({ case_id: 7, case_name: '甲诉乙', list: { id: 3 }, items: [] }))
    await api.getEvidenceList(3)
    expect(get).toHaveBeenCalledWith('evidence/lists/3', { signal: undefined })
  })

  it('auditEvidenceList：GET evidence/lists/{listId}/audit', async () => {
    get.mockReturnValue(json({ list_id: 3, red: 1, yellow: 0, findings: [] }))
    await expect(api.auditEvidenceList(3)).resolves.toMatchObject({ list_id: 3, red: 1 })
    expect(get).toHaveBeenCalledWith('evidence/lists/3/audit', { signal: undefined })
  })
})

describe('evidence api：写入', () => {
  it('createEvidenceItem：POST 到清单的 items，body 走 json', async () => {
    const body = { name: '借条', purpose: '证明借款合意', direction: 'our' as const }
    post.mockReturnValue(json({ id: 11, name: '借条' }))

    await expect(api.createEvidenceItem(3, body)).resolves.toMatchObject({ id: 11 })
    expect(post).toHaveBeenCalledWith('evidence/lists/3/items', { json: body })
  })

  it('updateEvidenceItem：PATCH 单条明细，补丁原样进 json', async () => {
    const body = { original_location: '卷宗第 4 盒', three_properties: { authenticity: { opinion: '认可', reason: '' } } }
    patch.mockReturnValue(json({ id: 11 }))

    await api.updateEvidenceItem(11, body)
    expect(patch).toHaveBeenCalledWith('evidence/items/11', { json: body })
  })

  it('deleteEvidenceItem：DELETE 单条明细，不带 body', async () => {
    del.mockReturnValue(Promise.resolve({}))

    await expect(api.deleteEvidenceItem(11)).resolves.toBeUndefined()
    expect(del).toHaveBeenCalledWith('evidence/items/11')
  })

  it('uploadEvidenceItemFile：FormData 走 body（不是 json），并用上传档超时', async () => {
    const file = new File(['x'], '借条.pdf', { type: 'application/pdf' })
    post.mockReturnValue(json({ id: 11, has_file: true }))

    await api.uploadEvidenceItemFile(11, file)

    const [path, opts] = post.mock.calls[0] as [string, { body: FormData; timeout: number; json?: unknown }]
    expect(path).toBe('evidence/items/11/file')
    expect(opts.json).toBeUndefined()
    expect(opts.timeout).toBe(300_000)
    expect(opts.body).toBeInstanceOf(FormData)
    expect((opts.body.get('file') as File).name).toBe('借条.pdf')
  })
})

describe('evidence api：错误不吞', () => {
  it('HTTP 层 reject 原样抛给调用方', async () => {
    // 真实 ky 的返回值是「thenable + .json()」：HTTP 错误在 await/.json() 时抛
    get.mockReturnValue({ json: () => Promise.reject(new Error('Request failed with status code 500')) })
    await expect(api.getEvidenceList(3)).rejects.toThrow('500')
  })

  it('响应体不是 JSON 也直接抛（不返回半截默认值）', async () => {
    get.mockReturnValue({ json: () => Promise.reject(new Error('Unexpected token < in JSON')) })
    await expect(api.auditEvidenceList(3)).rejects.toThrow('Unexpected token')
  })

  it('写操作失败同样抛：调用方 mutateAsync 的 catch 才有 toast 可弹', async () => {
    post.mockReturnValue({ json: () => Promise.reject(new Error('Request failed with status code 403')) })
    await expect(api.createEvidenceItem(3, { name: '借条', purpose: '证明借款合意' })).rejects.toThrow('403')
  })
})
