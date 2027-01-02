"""Agent 知识库与文档的请求/响应契约。"""

from __future__ import annotations

from ninja import Schema


class KnowledgeBaseIn(Schema):
    name: str
    description: str = ""
    #: ``documents``（私有文档库）或 ``mcp_source``（外部法律/商业数据库 MCP 源）
    kb_type: str = "documents"
    #: ``lawyer``（个人私有）或 ``law_firm``（所内共享）
    scope: str = "lawyer"
    tool_patterns: list[str] = []
    mcp_server_id: str | None = None
    provider_hint: str = ""
    source_instructions: str = ""


class KnowledgeBasePatchIn(Schema):
    name: str | None = None
    description: str | None = None
    scope: str | None = None
    tool_patterns: list[str] | None = None
    mcp_server_id: str | None = None
    provider_hint: str | None = None
    source_instructions: str | None = None


class KnowledgeBaseOut(Schema):
    kb_id: str
    name: str
    description: str = ""
    kb_type: str
    scope: str
    tool_patterns: list[str] = []
    mcp_server_id: str | None = None
    mcp_server_title: str = ""
    provider_hint: str = ""
    source_instructions: str = ""
    is_builtin: bool
    builtin_key: str = ""
    owner_id: int | None = None
    document_count: int = 0
    chunk_count: int = 0
    created_at: str
    updated_at: str


class KnowledgeDocumentIn(Schema):
    title: str
    content: str


class KnowledgeDocumentOut(Schema):
    doc_id: str
    kb_id: str
    title: str
    source_filename: str = ""
    char_count: int
    chunk_count: int
    created_at: str
    updated_at: str


class KnowledgeDeleteOut(Schema):
    ok: bool = True


class KnowledgeSearchIn(Schema):
    kb_ids: list[str]
    query: str
    top_k: int = 5


class KnowledgeSnippetOut(Schema):
    kb_id: str
    kb_name: str
    doc_id: str
    doc_title: str
    chunk_index: int
    content: str
    score: float
