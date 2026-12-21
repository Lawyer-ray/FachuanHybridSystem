import { beforeEach, describe, expect, it, vi } from 'vitest'

const clients = vi.hoisted(() => [] as Array<{
  prefix: string
  get: ReturnType<typeof vi.fn>
  post: ReturnType<typeof vi.fn>
  put: ReturnType<typeof vi.fn>
  delete: ReturnType<typeof vi.fn>
}>)

vi.mock('@/lib/api', () => ({
  UPLOAD_TIMEOUT_MS: 300_000,
  createApiClient: (opts?: { prefix?: string }) => {
    const client = {
      prefix: opts?.prefix ?? '/api/v1',
      get: vi.fn(),
      post: vi.fn(),
      put: vi.fn(),
      delete: vi.fn(),
    }
    clients.push(client)
    return client
  },
}))

import {
  bindCaseTemplate,
  checkCaseConflict,
  completeCaseReminder,
  createCaseNumber,
  createCaseParty,
  deleteCaseAssignment,
  deleteCaseLog,
  deleteCaseNumber,
  deleteCaseParty,
  deleteCaseReminder,
  generateCaseTemplateDoc,
  getCaseMaterialStatus,
  getCaseReadiness,
  listAvailableCaseTemplates,
  listCaseNumbers,
  listCaseParties,
  listCaseTemplateBindings,
  unbindCaseTemplate,
  updateCase,
  updateCaseLog,
  updateCaseParty,
} from './case-detail'

function client(prefix: string) {
  const c = clients.find((x) => x.prefix === prefix)
  if (!c) throw new Error(`客户端 ${prefix} 未创建`)
  return c
}

function respond(body: unknown) {
  const p = Promise.resolve(body)
  return Object.assign(p, { json: () => p })
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('updateCase：PUT cases/{id} 裸 CaseUpdate', () => {
  it('只发脏字段（不传的键不动）', async () => {
    const api = client('/api/v1/cases')
    api.put.mockReturnValueOnce(respond({ id: 11 }))
    await updateCase(11, { name: '新名称', status: 'closed' })
    expect(api.put).toHaveBeenCalledWith('cases/11', { json: { name: '新名称', status: 'closed' } })
  })
})

describe('就绪度 / 材料齐备度 / 利冲预检', () => {
  it('GET {id}/readiness', async () => {
    const api = client('/api/v1/cases')
    const data = { case_id: 11, stage: '一审', mode: 'filing', checks: [], passed: 0, total: 0, ready: true }
    api.get.mockReturnValueOnce(respond(data))
    await expect(getCaseReadiness(11)).resolves.toBe(data)
    expect(api.get).toHaveBeenCalledWith('11/readiness')
  })

  it('GET {id}/material-status', async () => {
    const api = client('/api/v1/cases')
    const data = { case_id: 11, slots: [], ok_count: 0, need_count: 0, missing_count: 0, stale_count: 0, ready: true }
    api.get.mockReturnValueOnce(respond(data))
    await expect(getCaseMaterialStatus(11)).resolves.toBe(data)
    expect(api.get).toHaveBeenCalledWith('11/material-status')
  })

  it('POST {id}/conflict-check', async () => {
    const api = client('/api/v1/cases')
    const data = { case_id: 11, checked_parties: 2, hits: [], blocked: false }
    api.post.mockReturnValueOnce(respond(data))
    await expect(checkCaseConflict(11)).resolves.toBe(data)
    expect(api.post).toHaveBeenCalledWith('11/conflict-check')
  })
})

describe('案号 CRUD', () => {
  it('listCaseNumbers 按 case_id 查', async () => {
    const api = client('/api/v1/cases')
    api.get.mockReturnValueOnce(respond([]))
    await listCaseNumbers(11)
    expect(api.get).toHaveBeenCalledWith('case-numbers', { searchParams: { case_id: '11' } })
  })

  it('createCaseNumber / deleteCaseNumber', async () => {
    const api = client('/api/v1/cases')
    api.post.mockReturnValueOnce(respond({ id: 1, number: 'A号' }))
    await createCaseNumber(11, 'A号', '备注')
    expect(api.post).toHaveBeenCalledWith('case-numbers', { json: { case_id: 11, number: 'A号', remarks: '备注' } })
    api.delete.mockReturnValueOnce(respond({}))
    await deleteCaseNumber(1)
    expect(api.delete).toHaveBeenCalledWith('case-numbers/1')
  })
})

describe('案件当事人 CRUD', () => {
  it('listCaseParties 按 case_id 查', async () => {
    const api = client('/api/v1/cases')
    api.get.mockReturnValueOnce(respond([]))
    await listCaseParties(11)
    expect(api.get).toHaveBeenCalledWith('parties', { searchParams: { case_id: '11' } })
  })

  it('createCaseParty 空地位发 null；updateCaseParty 只发 legal_status；deleteCaseParty', async () => {
    const api = client('/api/v1/cases')
    api.post.mockReturnValueOnce(respond({ id: 1 }))
    await createCaseParty(11, 5, '')
    expect(api.post).toHaveBeenCalledWith('parties', { json: { case_id: 11, client_id: 5, legal_status: null } })
    api.put.mockReturnValueOnce(respond({ id: 1 }))
    await updateCaseParty(3, 'plaintiff')
    expect(api.put).toHaveBeenCalledWith('parties/3', { json: { legal_status: 'plaintiff' } })
    api.delete.mockReturnValueOnce(respond({}))
    await deleteCaseParty(3)
    expect(api.delete).toHaveBeenCalledWith('parties/3')
  })

  it('deleteCaseAssignment 走 assignments/{id}', async () => {
    const api = client('/api/v1/cases')
    api.delete.mockReturnValueOnce(respond({}))
    await deleteCaseAssignment(9)
    expect(api.delete).toHaveBeenCalledWith('assignments/9')
  })
})

describe('模板绑定与生成', () => {
  it('list / available / bind / unbind 路径正确', async () => {
    const api = client('/api/v1/cases')
    api.get.mockReturnValueOnce(respond({ categories: [], total_count: 0 })).mockReturnValueOnce(respond([]))
    await listCaseTemplateBindings(11)
    await listAvailableCaseTemplates(11)
    expect(api.get).toHaveBeenNthCalledWith(1, '11/template-bindings')
    expect(api.get).toHaveBeenNthCalledWith(2, '11/available-templates')

    api.post.mockReturnValueOnce(respond({ template_id: 3, name: 'T', binding_source: 'manual_bound', binding_source_display: '手动绑定' }))
    await bindCaseTemplate(11, 3)
    expect(api.post).toHaveBeenCalledWith('11/template-bindings', { json: { template_id: 3 } })

    api.delete.mockReturnValueOnce(respond({ success: true }))
    await unbindCaseTemplate(11, 7)
    expect(api.delete).toHaveBeenCalledWith('11/template-bindings/7')
  })

  it('generateCaseTemplateDoc 传 clientId/clientIds/mode 并落盘', async () => {
    const api = client('/api/v1/cases')
    const blob = new Blob(['x'])
    const res = {
      blob: () => Promise.resolve(blob),
      headers: new Headers({ 'content-disposition': "attachment; filename*=UTF-8''%E6%89%80%E5%87%BD.docx" }),
    }
    api.post.mockReturnValueOnce(Object.assign(Promise.resolve(res), { json: () => Promise.resolve(res) }))
    // saveBlob 要 document + createObjectURL：node 环境没有，stub 掉两个全局
    vi.stubGlobal('document', {
      createElement: () => ({ click: vi.fn(), remove: vi.fn() }),
      body: { appendChild: vi.fn() },
    })
    vi.stubGlobal('window', { setTimeout: (fn: () => void) => fn() })
    URL.createObjectURL = vi.fn(() => 'blob:x') as never
    URL.revokeObjectURL = vi.fn() as never
    await generateCaseTemplateDoc(11, { templateId: 3, clientIds: [1, 2], mode: 'combined' })
    expect(api.post).toHaveBeenCalledWith('11/generate-template', {
      json: { template_id: 3, client_ids: [1, 2], mode: 'combined' },
      timeout: 120_000,
    })
  })
})

describe('日志改删与提醒完成', () => {
  it('updateCaseLog / deleteCaseLog', async () => {
    const api = client('/api/v1/cases')
    api.put.mockReturnValueOnce(respond({}))
    await updateCaseLog(5, '改后的内容')
    expect(api.put).toHaveBeenCalledWith('logs/5', { json: { content: '改后的内容' } })
    api.delete.mockReturnValueOnce(respond({}))
    await deleteCaseLog(5)
    expect(api.delete).toHaveBeenCalledWith('logs/5')
  })

  it('completeCaseReminder / deleteCaseReminder 走 reminders 前缀', async () => {
    const reminders = client('/api/v1/reminders')
    reminders.post.mockReturnValueOnce(respond({ updated: 1 })).mockReturnValueOnce(respond({ deleted: 1 }))
    await expect(completeCaseReminder(4)).resolves.toBe(1)
    expect(reminders.post).toHaveBeenNthCalledWith(1, 'complete', {
      json: { reminder_ids: [4], is_completed: true },
    })
    await expect(deleteCaseReminder(4)).resolves.toBe(1)
    expect(reminders.post).toHaveBeenNthCalledWith(2, 'delete', { json: { reminder_ids: [4] } })
  })
})
