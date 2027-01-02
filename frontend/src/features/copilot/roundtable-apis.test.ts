import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  api: {
    get: mocks.get,
    post: mocks.post,
    patch: mocks.patch,
    delete: mocks.delete,
  },
}))

import { fetchCrossCritique, runCrossCritique } from './critique-api'
import {
  addKnowledgeTextDocument,
  createKnowledgeBase,
  deleteKnowledgeBase,
  deleteKnowledgeDocument,
  fetchExternalMcpServers,
  fetchKnowledgeBases,
  fetchKnowledgeDocuments,
  fetchScopeOptions,
  searchKnowledgeBases,
  updateKnowledgeBase,
  uploadKnowledgeDocument,
} from './kb-api'
import { createBotTeam, deleteBotTeam, fetchBotTeams, updateBotTeam } from './team-api'

const jsonOf = <T,>(value: T) => ({ json: async () => value })

afterEach(() => {
  vi.clearAllMocks()
})

describe('kb-api / team-api / critique-api 客户端覆盖', () => {
  it('覆盖知识库与外部 MCP 源全套 CRUD 与上传检索请求', async () => {
    mocks.get.mockReturnValueOnce(jsonOf([{ id: 1, title: '建工案' }]))
    expect(await fetchScopeOptions('case', '建工')).toEqual([{ id: 1, title: '建工案' }])

    mocks.get.mockReturnValueOnce(jsonOf([]))
    expect(await fetchKnowledgeBases()).toEqual([])

    mocks.post.mockReturnValueOnce(jsonOf({ kb_id: 'kb1' }))
    expect(await createKnowledgeBase({ name: '私有库', kb_type: 'documents' })).toEqual({ kb_id: 'kb1' })

    mocks.patch.mockReturnValueOnce(jsonOf({ kb_id: 'kb1', name: '改名' }))
    expect(await updateKnowledgeBase('kb1', { name: '改名' })).toEqual({ kb_id: 'kb1', name: '改名' })

    mocks.delete.mockReturnValueOnce(jsonOf({ ok: true }))
    expect(await deleteKnowledgeBase('kb1')).toEqual({ ok: true })

    mocks.get.mockReturnValueOnce(jsonOf([{ doc_id: 'd1' }]))
    expect(await fetchKnowledgeDocuments('kb1')).toEqual([{ doc_id: 'd1' }])

    mocks.post.mockReturnValueOnce(jsonOf({ doc_id: 'd2' }))
    expect(await addKnowledgeTextDocument('kb1', { title: '条文', content: '正文' })).toEqual({ doc_id: 'd2' })

    mocks.post.mockReturnValueOnce(jsonOf({ doc_id: 'd3' }))
    const file = new File(['hello'], 'law.txt', { type: 'text/plain' })
    expect(await uploadKnowledgeDocument('kb1', file, '自定义标题')).toEqual({ doc_id: 'd3' })
    expect(mocks.post).toHaveBeenLastCalledWith(
      'agent/knowledge-bases/kb1/documents/upload',
      expect.objectContaining({ body: expect.any(FormData) }),
    )

    mocks.post.mockReturnValueOnce(jsonOf({ doc_id: 'd4' }))
    expect(await uploadKnowledgeDocument('kb1', file)).toEqual({ doc_id: 'd4' })

    mocks.delete.mockReturnValueOnce(jsonOf({ ok: true }))
    expect(await deleteKnowledgeDocument('kb1', 'd1')).toEqual({ ok: true })

    mocks.post.mockReturnValueOnce(jsonOf([{ doc_id: 'd1', score: 0.9 }]))
    expect(await searchKnowledgeBases({ kb_ids: ['kb1'], query: '违约金', top_k: 4 })).toEqual([
      { doc_id: 'd1', score: 0.9 },
    ])

    mocks.get.mockReturnValueOnce(jsonOf({ external: [{ id: 's1', name: 'pkulaw', title: '北大法宝' }] }))
    expect(await fetchExternalMcpServers()).toEqual([{ id: 's1', name: 'pkulaw', title: '北大法宝' }])

    mocks.get.mockReturnValueOnce(jsonOf({}))
    expect(await fetchExternalMcpServers()).toEqual([])
  })

  it('覆盖 BotTeam 协作编组 CRUD 请求', async () => {
    mocks.get.mockReturnValueOnce(jsonOf([{ team_id: 't1' }]))
    expect(await fetchBotTeams()).toEqual([{ team_id: 't1' }])

    mocks.post.mockReturnValueOnce(jsonOf({ team_id: 't2' }))
    expect(await createBotTeam({ name: '前店后厂组', producer_bot_ids: ['b1'] })).toEqual({ team_id: 't2' })

    mocks.patch.mockReturnValueOnce(jsonOf({ team_id: 't2', name: '改名组' }))
    expect(await updateBotTeam('t2', { name: '改名组' })).toEqual({ team_id: 't2', name: '改名组' })

    mocks.delete.mockReturnValueOnce(jsonOf({ ok: true }))
    expect(await deleteBotTeam('t2')).toEqual({ ok: true })
  })

  it('覆盖受控 1 轮交叉质证 API 请求', async () => {
    mocks.get.mockReturnValueOnce(jsonOf(null))
    expect(await fetchCrossCritique('sess-1', 2)).toBeNull()

    mocks.post.mockReturnValueOnce(jsonOf({ critique_id: 'c1' }))
    expect(await runCrossCritique('sess-1', { turn: 2, agents: ['a', 'b'], round_focus: '违约金' })).toEqual({
      critique_id: 'c1',
    })
  })
})
