"""Agent 知识库 API（``/agent/knowledge-bases``）。

四层架构约束：零 ORM、零 ``try/except``，业务异常统一由全局异常处理器翻译。
"""

from __future__ import annotations

from typing import Any

from ninja import File, Form, Router, UploadedFile

from apps.core.security.auth import JWTOrSessionAuth

from ..models import AgentKnowledgeBase, AgentKnowledgeDocument
from ..schemas.kb_schemas import (
    KnowledgeBaseIn,
    KnowledgeBaseOut,
    KnowledgeBasePatchIn,
    KnowledgeDeleteOut,
    KnowledgeDocumentIn,
    KnowledgeDocumentOut,
    KnowledgeSearchIn,
    KnowledgeSnippetOut,
)
from ..services import kb as kb_service
from ._helpers import _current_user

router = Router(tags=["Agent 知识库"], auth=JWTOrSessionAuth())


def _to_kb_out(kb: AgentKnowledgeBase) -> KnowledgeBaseOut:
    return KnowledgeBaseOut(
        kb_id=str(kb.kb_id),
        name=kb.name,
        description=kb.description,
        kb_type=kb.kb_type,
        scope=kb.scope,
        tool_patterns=list(kb.tool_patterns or []),
        mcp_server_id=str(kb.mcp_server_id) if kb.mcp_server_id else None,
        mcp_server_title=kb.mcp_server_title,
        provider_hint=kb.provider_hint,
        source_instructions=kb.source_instructions,
        is_builtin=kb.is_builtin,
        builtin_key=kb.builtin_key,
        owner_id=kb.owner_id,
        document_count=kb.document_count,
        chunk_count=kb.chunk_count,
        created_at=kb.created_at.isoformat(),
        updated_at=kb.updated_at.isoformat(),
    )


def _to_doc_out(doc: AgentKnowledgeDocument) -> KnowledgeDocumentOut:
    return KnowledgeDocumentOut(
        doc_id=str(doc.doc_id),
        kb_id=str(doc.kb_id),
        title=doc.title,
        source_filename=doc.source_filename,
        char_count=doc.char_count,
        chunk_count=doc.chunk_count,
        created_at=doc.created_at.isoformat(),
        updated_at=doc.updated_at.isoformat(),
    )


@router.get("/knowledge-bases", response=list[KnowledgeBaseOut])
async def list_knowledge_bases(request: Any) -> list[KnowledgeBaseOut]:
    kbs = await kb_service.list_kbs(user=_current_user(request))
    return [_to_kb_out(item) for item in kbs]


@router.post("/knowledge-bases", response=KnowledgeBaseOut)
async def create_knowledge_base(request: Any, payload: KnowledgeBaseIn) -> KnowledgeBaseOut:
    kb = await kb_service.create_kb(payload.model_dump(), user=_current_user(request))
    return _to_kb_out(kb)


@router.patch("/knowledge-bases/{kb_id}", response=KnowledgeBaseOut)
async def patch_knowledge_base(request: Any, kb_id: str, payload: KnowledgeBasePatchIn) -> KnowledgeBaseOut:
    kb = await kb_service.update_kb(kb_id, payload.model_dump(exclude_unset=True), user=_current_user(request))
    return _to_kb_out(kb)


@router.delete("/knowledge-bases/{kb_id}", response=KnowledgeDeleteOut)
async def delete_knowledge_base(request: Any, kb_id: str) -> KnowledgeDeleteOut:
    await kb_service.delete_kb(kb_id, user=_current_user(request))
    return KnowledgeDeleteOut(ok=True)


@router.get("/knowledge-bases/{kb_id}/documents", response=list[KnowledgeDocumentOut])
async def list_knowledge_documents(request: Any, kb_id: str) -> list[KnowledgeDocumentOut]:
    docs = await kb_service.list_documents(kb_id, user=_current_user(request))
    return [_to_doc_out(doc) for doc in docs]


@router.post("/knowledge-bases/{kb_id}/documents", response=KnowledgeDocumentOut)
async def add_knowledge_document(request: Any, kb_id: str, payload: KnowledgeDocumentIn) -> KnowledgeDocumentOut:
    doc = await kb_service.add_text_document(
        kb_id,
        title=payload.title,
        content=payload.content,
        user=_current_user(request),
    )
    return _to_doc_out(doc)


@router.post("/knowledge-bases/{kb_id}/documents/upload", response=KnowledgeDocumentOut)
async def upload_knowledge_document(
    request: Any,
    kb_id: str,
    file: UploadedFile = File(...),
    title: str = Form(""),
) -> KnowledgeDocumentOut:
    doc = await kb_service.add_uploaded_document(
        kb_id,
        filename=file.name or "document.txt",
        payload=file.read(),
        title=title,
        user=_current_user(request),
    )
    return _to_doc_out(doc)


@router.delete("/knowledge-bases/{kb_id}/documents/{doc_id}", response=KnowledgeDeleteOut)
async def delete_knowledge_document(request: Any, kb_id: str, doc_id: str) -> KnowledgeDeleteOut:
    await kb_service.delete_document(kb_id, doc_id, user=_current_user(request))
    return KnowledgeDeleteOut(ok=True)


@router.post("/knowledge-bases/search", response=list[KnowledgeSnippetOut])
async def search_knowledge(request: Any, payload: KnowledgeSearchIn) -> list[KnowledgeSnippetOut]:
    hits = await kb_service.search_knowledge_bases(
        kb_ids=payload.kb_ids,
        query=payload.query,
        user=_current_user(request),
        top_k=payload.top_k,
    )
    return [
        KnowledgeSnippetOut(
            kb_id=item.kb_id,
            kb_name=item.kb_name,
            doc_id=item.doc_id,
            doc_title=item.doc_title,
            chunk_index=item.chunk_index,
            content=item.content,
            score=item.score,
        )
        for item in hits
    ]
