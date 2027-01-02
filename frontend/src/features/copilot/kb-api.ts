/**
 * Agent 知识库与外部 MCP 数据源 API 客户端（`/api/v1/agent/knowledge-bases`）。
 */

import { api } from '@/lib/api'

import type {
  ExternalMcpServerSummary,
  KnowledgeBaseIn,
  KnowledgeBaseOut,
  KnowledgeDocumentOut,
  KnowledgeSnippetOut,
} from './kb-types'
import type { ScopeOptionOut } from './bot-types'

export const KBS_QUERY_KEY = ['agent', 'knowledge-bases'] as const

export function fetchScopeOptions(origin: 'case' | 'contract', q = ''): Promise<ScopeOptionOut[]> {
  return api.get('agent/bots/scope-options', { searchParams: { origin, q } }).json<ScopeOptionOut[]>()
}

export function fetchKnowledgeBases(): Promise<KnowledgeBaseOut[]> {
  return api.get('agent/knowledge-bases').json<KnowledgeBaseOut[]>()
}

export function createKnowledgeBase(input: KnowledgeBaseIn): Promise<KnowledgeBaseOut> {
  return api.post('agent/knowledge-bases', { json: input }).json<KnowledgeBaseOut>()
}

export function updateKnowledgeBase(kbId: string, patch: Partial<KnowledgeBaseIn>): Promise<KnowledgeBaseOut> {
  return api.patch(`agent/knowledge-bases/${kbId}`, { json: patch }).json<KnowledgeBaseOut>()
}

export function deleteKnowledgeBase(kbId: string): Promise<{ ok: boolean }> {
  return api.delete(`agent/knowledge-bases/${kbId}`).json<{ ok: boolean }>()
}

export function fetchKnowledgeDocuments(kbId: string): Promise<KnowledgeDocumentOut[]> {
  return api.get(`agent/knowledge-bases/${kbId}/documents`).json<KnowledgeDocumentOut[]>()
}

export function addKnowledgeTextDocument(
  kbId: string,
  input: { title: string; content: string },
): Promise<KnowledgeDocumentOut> {
  return api.post(`agent/knowledge-bases/${kbId}/documents`, { json: input }).json<KnowledgeDocumentOut>()
}

export function uploadKnowledgeDocument(
  kbId: string,
  file: File,
  title = '',
): Promise<KnowledgeDocumentOut> {
  const form = new FormData()
  form.append('file', file)
  if (title.trim()) form.append('title', title.trim())
  return api.post(`agent/knowledge-bases/${kbId}/documents/upload`, { body: form }).json<KnowledgeDocumentOut>()
}

export function deleteKnowledgeDocument(kbId: string, docId: string): Promise<{ ok: boolean }> {
  return api.delete(`agent/knowledge-bases/${kbId}/documents/${docId}`).json<{ ok: boolean }>()
}

export function searchKnowledgeBases(input: {
  kb_ids: string[]
  query: string
  top_k?: number
}): Promise<KnowledgeSnippetOut[]> {
  return api.post('agent/knowledge-bases/search', { json: input }).json<KnowledgeSnippetOut[]>()
}

export async function fetchExternalMcpServers(): Promise<ExternalMcpServerSummary[]> {
  const data = await api
    .get('agent/mcp-servers')
    .json<{ external?: ExternalMcpServerSummary[] }>()
  return data.external ?? []
}
