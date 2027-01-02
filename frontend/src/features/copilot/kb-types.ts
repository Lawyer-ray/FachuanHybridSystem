/**
 * Agent 知识库类型（私有文档知识库 + 外部法律/商业数据库 MCP 源）。
 */

export const KB_TYPES = ['documents', 'mcp_source'] as const
export type KbType = (typeof KB_TYPES)[number]

export const KB_TYPE_LABEL: Record<KbType, string> = {
  documents: '私有文档库',
  mcp_source: '外部数据库 / MCP',
}

export const KB_SCOPES = ['lawyer', 'law_firm'] as const
export type KbScope = (typeof KB_SCOPES)[number]

export interface KnowledgeBaseOut {
  kb_id: string
  name: string
  description: string
  kb_type: KbType
  scope: 'lawyer' | 'law_firm' | 'builtin'
  tool_patterns: string[]
  mcp_server_id: string | null
  mcp_server_title: string
  provider_hint: string
  source_instructions: string
  is_builtin: boolean
  builtin_key: string
  owner_id: number | null
  document_count: number
  chunk_count: number
  created_at: string
  updated_at: string
}

export interface KnowledgeBaseIn {
  name: string
  description?: string
  kb_type: KbType
  scope?: KbScope
  tool_patterns?: string[]
  mcp_server_id?: string | null
  provider_hint?: string
  source_instructions?: string
}

export interface KnowledgeDocumentOut {
  doc_id: string
  kb_id: string
  title: string
  source_filename: string
  char_count: number
  chunk_count: number
  created_at: string
  updated_at: string
}

export interface KnowledgeSnippetOut {
  kb_id: string
  kb_name: string
  doc_id: string
  doc_title: string
  chunk_index: number
  content: string
  score: number
}

export interface ExternalMcpServerSummary {
  id: string
  name: string
  title: string
  description: string
  enabled: boolean
}
