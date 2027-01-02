"""Agent 知识库服务层 —— 知识库/文档 CRUD、检索与每栏上下文装配。

四层架构约束：全部 ORM 与权限校验收敛在本模块；API 层零 ``Model.objects``。
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from asgiref.sync import sync_to_async
from django.db import transaction
from django.db.models import Count, Q, QuerySet

from apps.core.exceptions import ConflictError, NotFoundError, PermissionDenied, ValidationException

from ...backends.toolface import tool_prefix
from ...models import AgentKnowledgeBase, AgentKnowledgeChunk, AgentKnowledgeDocument, AgentMcpServer
from .chunker import RankedSnippet, chunk_text, extract_text_from_bytes, normalize_text, score_chunk, tokenize
from .presets import BUILTIN_KB_PRESETS

logger = logging.getLogger(__name__)

#: 单栏注入知识库上下文的最大字符数，防止挤爆模型注意力预算
MAX_KB_CONTEXT_CHARS = 4500
#: 单栏检索默认召回切片数
DEFAULT_TOP_K = 5


@dataclass(frozen=True)
class LaneKbContext:
    """某一栏在运行时解析出的知识库效果（工具面收窄 + 检索与数据源提示块）。"""

    kb_ids: tuple[str, ...]
    kb_names: tuple[str, ...]
    #: 绑定的 ``mcp_source`` 知识库展开后的完整工具模式（含 ``mcp__fachuan__`` / ``mcp__ext_<name>__``）
    tool_patterns: tuple[str, ...]
    #: 注入该栏系统提示的数据源约束 + 私有知识库检索片段
    prompt_block: str
    has_mcp_source: bool
    has_documents: bool


def _user_id(user: Any) -> int | None:
    pk: Any = getattr(user, "pk", None)
    return int(pk) if pk is not None else None


def _is_superuser(user: Any) -> bool:
    return bool(getattr(user, "is_superuser", False))


def _visible_kb_query(user_id: int | None) -> QuerySet[AgentKnowledgeBase]:
    if user_id is None:
        return AgentKnowledgeBase.objects.filter(Q(is_builtin=True) | Q(scope=AgentKnowledgeBase.Scope.LAW_FIRM))
    return AgentKnowledgeBase.objects.filter(
        Q(is_builtin=True) | Q(scope=AgentKnowledgeBase.Scope.LAW_FIRM) | Q(owner_id=user_id)
    )


def ensure_builtin_kbs_sync() -> None:
    """幂等补齐内置法律/商业数据库预设（威科先行、聚法、企查查、天眼查等）。"""
    existing = set(
        AgentKnowledgeBase.objects.filter(is_builtin=True).exclude(builtin_key="").values_list("builtin_key", flat=True)
    )
    to_create = [
        AgentKnowledgeBase(
            name=preset.name,
            description=preset.description,
            kb_type=AgentKnowledgeBase.KbType.MCP_SOURCE,
            scope=AgentKnowledgeBase.Scope.BUILTIN,
            tool_patterns=list(preset.tool_patterns),
            provider_hint=preset.provider_hint,
            source_instructions=preset.source_instructions,
            is_builtin=True,
            builtin_key=preset.builtin_key,
            owner=None,
        )
        for preset in BUILTIN_KB_PRESETS
        if preset.builtin_key not in existing
    ]
    if to_create:
        AgentKnowledgeBase.objects.bulk_create(to_create)


def parse_kb_id(kb_id: str | None) -> uuid.UUID:
    raw = (kb_id or "").strip()
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError):
        raise NotFoundError(message="知识库不存在", errors={"kb_id": str(kb_id)}) from None


def _annotate_kbs_sync(kbs: list[AgentKnowledgeBase]) -> list[AgentKnowledgeBase]:
    if not kbs:
        return kbs
    ids = [kb.kb_id for kb in kbs]
    doc_counts = dict(
        AgentKnowledgeDocument.objects.filter(kb_id__in=ids)
        .values_list("kb_id")
        .annotate(c=Count("doc_id"))
        .values_list("kb_id", "c")
    )
    chunk_counts = dict(
        AgentKnowledgeChunk.objects.filter(kb_id__in=ids)
        .values_list("kb_id")
        .annotate(c=Count("id"))
        .values_list("kb_id", "c")
    )
    server_ids = {kb.mcp_server_id for kb in kbs if kb.mcp_server_id is not None}
    server_titles: dict[uuid.UUID, str] = {}
    if server_ids:
        server_titles = dict(AgentMcpServer.objects.filter(id__in=server_ids).values_list("id", "title"))
    for kb in kbs:
        kb.document_count = int(doc_counts.get(kb.kb_id, 0))
        kb.chunk_count = int(chunk_counts.get(kb.kb_id, 0))
        kb.mcp_server_title = server_titles.get(kb.mcp_server_id, "") if kb.mcp_server_id else ""
    return kbs


def _validate_tool_patterns(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValidationException(message="工具白名单必须是字符串数组", errors={"tool_patterns": str(raw)})
    return [item.strip() for item in raw if item.strip()]


def _validate_mcp_server_id(raw: Any, *, user_id: int | None) -> uuid.UUID | None:
    if raw in (None, ""):
        return None
    try:
        server_uuid = uuid.UUID(str(raw).strip())
    except (TypeError, ValueError):
        raise ValidationException(message="无效的外部 MCP 服务标识", errors={"mcp_server_id": str(raw)}) from None
    exists = AgentMcpServer.objects.filter(id=server_uuid).exists()
    if not exists:
        raise ValidationException(message="关联的外部 MCP 服务不存在", errors={"mcp_server_id": str(raw)})
    return server_uuid


def _list_kbs_sync(user: Any) -> list[AgentKnowledgeBase]:
    ensure_builtin_kbs_sync()
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied(message="未登录，无法读取知识库清单")
    kbs = list(_visible_kb_query(uid).order_by("-is_builtin", "-updated_at"))
    return _annotate_kbs_sync(kbs)


async def list_kbs(*, user: Any) -> list[AgentKnowledgeBase]:
    return await sync_to_async(_list_kbs_sync, thread_sensitive=True)(user)


def _create_kb_sync(data: dict[str, Any], user: Any) -> AgentKnowledgeBase:
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied(message="未登录，无法创建知识库")
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValidationException(message="知识库名称不能为空", errors={"name": ""})
    kb_type = str(data.get("kb_type") or AgentKnowledgeBase.KbType.DOCUMENTS).strip()
    if kb_type not in AgentKnowledgeBase.KbType.values:
        raise ValidationException(message=f"未知知识库类型：{kb_type}", errors={"kb_type": kb_type})
    scope = str(data.get("scope") or AgentKnowledgeBase.Scope.LAWYER).strip()
    if scope not in (AgentKnowledgeBase.Scope.LAWYER, AgentKnowledgeBase.Scope.LAW_FIRM):
        raise ValidationException(message="可见范围仅支持个人私有或所内共享", errors={"scope": scope})

    tool_patterns = _validate_tool_patterns(data.get("tool_patterns"))
    mcp_server_id = _validate_mcp_server_id(data.get("mcp_server_id"), user_id=uid)
    provider_hint = str(data.get("provider_hint") or "").strip()[:80]
    source_instructions = str(data.get("source_instructions") or "").strip()
    description = str(data.get("description") or "").strip()[:400]

    if kb_type == AgentKnowledgeBase.KbType.MCP_SOURCE and not tool_patterns and mcp_server_id is None:
        raise ValidationException(
            message="外部数据库 / MCP 源知识库必须配置工具白名单或关联一个外部 MCP 服务",
            errors={"tool_patterns": "required"},
        )

    dup = AgentKnowledgeBase.objects.filter(owner_id=uid, name=name).exists()
    if dup:
        raise ConflictError(message=f"已存在同名知识库：{name}", errors={"name": name})

    kb = AgentKnowledgeBase.objects.create(
        name=name,
        description=description,
        kb_type=kb_type,
        scope=scope,
        tool_patterns=tool_patterns,
        mcp_server_id=mcp_server_id,
        provider_hint=provider_hint,
        source_instructions=source_instructions,
        is_builtin=False,
        owner_id=uid,
    )
    return _annotate_kbs_sync([kb])[0]


async def create_kb(data: dict[str, Any], *, user: Any) -> AgentKnowledgeBase:
    return await sync_to_async(_create_kb_sync, thread_sensitive=True)(data, user)


def _ensure_kb_writable_sync(kb_id: str, user: Any) -> AgentKnowledgeBase:
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied(message="未登录")
    pk = parse_kb_id(kb_id)
    kb = _visible_kb_query(uid).filter(pk=pk).first()
    if kb is None:
        raise NotFoundError(message="知识库不存在", errors={"kb_id": kb_id})
    if kb.is_builtin:
        raise PermissionDenied(message="内置法律数据库预设不可修改或删除")
    if kb.owner_id != uid and not _is_superuser(user):
        raise PermissionDenied(message="只有创建人或管理员可以修改该知识库")
    return kb


def _update_kb_sync(kb_id: str, data: dict[str, Any], user: Any) -> AgentKnowledgeBase:
    kb = _ensure_kb_writable_sync(kb_id, user)
    uid = _user_id(user)
    update_fields: list[str] = []
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()
        if not name:
            raise ValidationException(message="知识库名称不能为空", errors={"name": ""})
        kb.name = name
        update_fields.append("name")
    if "description" in data and data["description"] is not None:
        kb.description = str(data["description"]).strip()[:400]
        update_fields.append("description")
    if "scope" in data and data["scope"] is not None:
        scope = str(data["scope"]).strip()
        if scope not in (AgentKnowledgeBase.Scope.LAWYER, AgentKnowledgeBase.Scope.LAW_FIRM):
            raise ValidationException(message="可见范围仅支持个人私有或所内共享", errors={"scope": scope})
        kb.scope = scope
        update_fields.append("scope")
    if "tool_patterns" in data and data["tool_patterns"] is not None:
        kb.tool_patterns = _validate_tool_patterns(data["tool_patterns"])
        update_fields.append("tool_patterns")
    if "mcp_server_id" in data:
        kb.mcp_server_id = _validate_mcp_server_id(data["mcp_server_id"], user_id=uid)
        update_fields.append("mcp_server_id")
    if "provider_hint" in data and data["provider_hint"] is not None:
        kb.provider_hint = str(data["provider_hint"]).strip()[:80]
        update_fields.append("provider_hint")
    if "source_instructions" in data and data["source_instructions"] is not None:
        kb.source_instructions = str(data["source_instructions"]).strip()
        update_fields.append("source_instructions")
    if update_fields:
        update_fields.append("updated_at")
        kb.save(update_fields=update_fields)
    return _annotate_kbs_sync([kb])[0]


async def update_kb(kb_id: str, data: dict[str, Any], *, user: Any) -> AgentKnowledgeBase:
    return await sync_to_async(_update_kb_sync, thread_sensitive=True)(kb_id, data, user)


def _delete_kb_sync(kb_id: str, user: Any) -> None:
    kb = _ensure_kb_writable_sync(kb_id, user)
    kb.delete()


async def delete_kb(kb_id: str, *, user: Any) -> None:
    await sync_to_async(_delete_kb_sync, thread_sensitive=True)(kb_id, user)


def _list_documents_sync(kb_id: str, user: Any) -> list[AgentKnowledgeDocument]:
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied(message="未登录")
    pk = parse_kb_id(kb_id)
    kb = _visible_kb_query(uid).filter(pk=pk).first()
    if kb is None:
        raise NotFoundError(message="知识库不存在", errors={"kb_id": kb_id})
    return list(AgentKnowledgeDocument.objects.filter(kb=kb).order_by("-created_at"))


async def list_documents(kb_id: str, *, user: Any) -> list[AgentKnowledgeDocument]:
    return await sync_to_async(_list_documents_sync, thread_sensitive=True)(kb_id, user)


def _add_document_sync(
    kb_id: str,
    *,
    title: str,
    content: str,
    source_filename: str = "",
    user: Any,
) -> AgentKnowledgeDocument:
    kb = _ensure_kb_writable_sync(kb_id, user)
    if kb.kb_type != AgentKnowledgeBase.KbType.DOCUMENTS:
        raise ValidationException(message="外部数据库 / MCP 源知识库不能直接上传文档", errors={"kb_type": kb.kb_type})
    cleaned_title = (title or "").strip()[:160]
    cleaned_content = normalize_text(content)
    if not cleaned_title:
        raise ValidationException(message="文档标题不能为空", errors={"title": ""})
    if not cleaned_content:
        raise ValidationException(message="文档正文不能为空", errors={"content": ""})

    pieces = chunk_text(cleaned_content)
    uid = _user_id(user)
    with transaction.atomic():
        doc = AgentKnowledgeDocument.objects.create(
            kb=kb,
            title=cleaned_title,
            source_filename=(source_filename or "").strip()[:200],
            content=cleaned_content,
            char_count=len(cleaned_content),
            chunk_count=len(pieces),
            uploaded_by_id=uid,
        )
        AgentKnowledgeChunk.objects.bulk_create(
            [
                AgentKnowledgeChunk(
                    kb=kb,
                    document=doc,
                    chunk_index=idx,
                    content=piece,
                    char_count=len(piece),
                )
                for idx, piece in enumerate(pieces, start=1)
            ]
        )
    return doc


async def add_text_document(
    kb_id: str,
    *,
    title: str,
    content: str,
    user: Any,
) -> AgentKnowledgeDocument:
    return await sync_to_async(_add_document_sync, thread_sensitive=True)(
        kb_id,
        title=title,
        content=content,
        user=user,
    )


async def add_uploaded_document(
    kb_id: str,
    *,
    filename: str,
    payload: bytes,
    title: str = "",
    user: Any,
) -> AgentKnowledgeDocument:
    try:
        extracted = await sync_to_async(extract_text_from_bytes)(filename, payload)
    except ValueError as exc:
        raise ValidationException(message=str(exc), errors={"file": filename}) from None
    resolved_title = (title or "").strip() or (filename or "未命名文档").rsplit(".", 1)[0]
    return await sync_to_async(_add_document_sync, thread_sensitive=True)(
        kb_id,
        title=resolved_title,
        content=extracted,
        source_filename=filename,
        user=user,
    )


def _delete_document_sync(kb_id: str, doc_id: str, user: Any) -> None:
    kb = _ensure_kb_writable_sync(kb_id, user)
    try:
        doc_uuid = uuid.UUID((doc_id or "").strip())
    except (TypeError, ValueError):
        raise NotFoundError(message="文档不存在", errors={"doc_id": doc_id}) from None
    deleted, _ = AgentKnowledgeDocument.objects.filter(kb=kb, doc_id=doc_uuid).delete()
    if not deleted:
        raise NotFoundError(message="文档不存在", errors={"doc_id": doc_id})


async def delete_document(kb_id: str, doc_id: str, *, user: Any) -> None:
    await sync_to_async(_delete_document_sync, thread_sensitive=True)(kb_id, doc_id, user)


def _parse_kb_id_list(kb_ids: Sequence[str] | None) -> list[uuid.UUID]:
    result: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for raw in kb_ids or []:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            parsed = uuid.UUID(text)
        except (TypeError, ValueError):
            continue
        if parsed not in seen:
            seen.add(parsed)
            result.append(parsed)
    return result


def search_knowledge_bases_sync(
    *,
    kb_ids: Sequence[str],
    query: str,
    user_id: int | None,
    top_k: int = DEFAULT_TOP_K,
) -> list[RankedSnippet]:
    """在指定知识库集合内检索最相关的切片（按相关度降序 + 确定性次序）。"""
    parsed_ids = _parse_kb_id_list(kb_ids)
    if not parsed_ids or not (query or "").strip():
        return []
    visible_doc_kbs = list(
        _visible_kb_query(user_id).filter(
            kb_id__in=parsed_ids,
            kb_type=AgentKnowledgeBase.KbType.DOCUMENTS,
        )
    )
    if not visible_doc_kbs:
        return []
    kb_name_by_id = {kb.kb_id: kb.name for kb in visible_doc_kbs}
    q_tokens = tokenize(query)
    if not q_tokens:
        return []

    chunks = (
        AgentKnowledgeChunk.objects.select_related("document")
        .filter(kb_id__in=list(kb_name_by_id))
        .order_by("document_id", "chunk_index")
    )
    scored: list[RankedSnippet] = []
    for chunk in chunks.iterator(chunk_size=200):
        score = score_chunk(q_tokens, title=chunk.document.title, content=chunk.content)
        if score <= 0:
            continue
        scored.append(
            RankedSnippet(
                kb_id=str(chunk.kb_id),
                kb_name=kb_name_by_id.get(chunk.kb_id, ""),
                doc_id=str(chunk.document_id),
                doc_title=chunk.document.title,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                score=score,
            )
        )
    scored.sort(key=lambda item: (-item.score, item.kb_name, item.doc_title, item.chunk_index))
    return scored[: max(1, min(top_k, 20))]


async def search_knowledge_bases(
    *,
    kb_ids: Sequence[str],
    query: str,
    user: Any,
    top_k: int = DEFAULT_TOP_K,
) -> list[RankedSnippet]:
    return await sync_to_async(search_knowledge_bases_sync, thread_sensitive=True)(
        kb_ids=kb_ids,
        query=query,
        user_id=_user_id(user),
        top_k=top_k,
    )


def _expand_tool_pattern(pattern: str) -> str:
    cleaned = (pattern or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("mcp__"):
        return cleaned
    return f"{tool_prefix()}{cleaned}"


def resolve_lane_kb_context_sync(
    *,
    kb_ids: Sequence[str] | None,
    query: str,
    user_id: int | None,
    top_k: int = DEFAULT_TOP_K,
) -> LaneKbContext:
    """把一栏绑定的知识库解析成运行时工具白名单 + 上下文提示块。"""
    parsed_ids = _parse_kb_id_list(kb_ids)
    if not parsed_ids:
        return LaneKbContext(
            kb_ids=(),
            kb_names=(),
            tool_patterns=(),
            prompt_block="",
            has_mcp_source=False,
            has_documents=False,
        )

    ensure_builtin_kbs_sync()
    kbs_by_id = {kb.kb_id: kb for kb in _visible_kb_query(user_id).filter(kb_id__in=parsed_ids)}
    ordered_kbs = [kbs_by_id[kid] for kid in parsed_ids if kid in kbs_by_id]
    if not ordered_kbs:
        return LaneKbContext(
            kb_ids=(),
            kb_names=(),
            tool_patterns=(),
            prompt_block="",
            has_mcp_source=False,
            has_documents=False,
        )

    server_ids = {kb.mcp_server_id for kb in ordered_kbs if kb.mcp_server_id is not None}
    servers_by_id = {srv.id: srv for srv in AgentMcpServer.objects.filter(id__in=server_ids)} if server_ids else {}

    tool_patterns: list[str] = []
    seen_patterns: set[str] = set()
    directives: list[str] = []
    has_mcp = False
    has_docs = False

    for kb in ordered_kbs:
        if kb.kb_type == AgentKnowledgeBase.KbType.MCP_SOURCE:
            has_mcp = True
            for raw_pat in kb.tool_patterns or []:
                expanded = _expand_tool_pattern(str(raw_pat))
                if expanded and expanded not in seen_patterns:
                    seen_patterns.add(expanded)
                    tool_patterns.append(expanded)
            if kb.mcp_server_id and kb.mcp_server_id in servers_by_id:
                srv = servers_by_id[kb.mcp_server_id]
                ext_pat = f"mcp__{srv.runtime_server_key}__*"
                if ext_pat not in seen_patterns:
                    seen_patterns.add(ext_pat)
                    tool_patterns.append(ext_pat)
                directives.append(
                    f"- 外部 MCP 知识源「{kb.name}」（服务：{srv.title}，工具前缀 {ext_pat}）："
                    f"{kb.source_instructions or '优先调用该外部 MCP 服务检索并标明出处。'}"
                )
            elif kb.source_instructions:
                directives.append(f"- {kb.source_instructions}")
            elif kb.provider_hint:
                directives.append(f"- 【绑定数据源：{kb.name}】优先使用数据源 {kb.provider_hint} 并标明来源。")
        else:
            has_docs = True

    sections: list[str] = []
    if directives:
        sections.append("## 本栏专属数据源与检索纪律\n" + "\n".join(directives))

    if has_docs and (query or "").strip():
        doc_kb_ids = [str(kb.kb_id) for kb in ordered_kbs if kb.kb_type == AgentKnowledgeBase.KbType.DOCUMENTS]
        snippets = search_knowledge_bases_sync(
            kb_ids=doc_kb_ids,
            query=query,
            user_id=user_id,
            top_k=top_k,
        )
        if snippets:
            lines: list[str] = ["## 本栏专属私有知识库参考资料（回答时必须标注 `[知识库名 · 文档名 #片段N]`）"]
            used_chars = len(lines[0])
            for item in snippets:
                block = f"### [{item.kb_name} · {item.doc_title} #片段{item.chunk_index}]\n{item.content}"
                if used_chars + len(block) > MAX_KB_CONTEXT_CHARS and len(lines) > 1:
                    break
                lines.append(block)
                used_chars += len(block)
            sections.append("\n\n".join(lines))

    return LaneKbContext(
        kb_ids=tuple(str(kb.kb_id) for kb in ordered_kbs),
        kb_names=tuple(kb.name for kb in ordered_kbs),
        tool_patterns=tuple(tool_patterns),
        prompt_block="\n\n".join(sections),
        has_mcp_source=has_mcp,
        has_documents=has_docs,
    )


async def resolve_lane_kb_context(
    *,
    kb_ids: Sequence[str] | None,
    query: str,
    user_id: int | None,
    top_k: int = DEFAULT_TOP_K,
) -> LaneKbContext:
    return await sync_to_async(resolve_lane_kb_context_sync, thread_sensitive=True)(
        kb_ids=kb_ids,
        query=query,
        user_id=user_id,
        top_k=top_k,
    )


def validate_kb_ids_exist_sync(kb_ids: Sequence[str] | None, user_id: int | None) -> list[str]:
    """校验传入的 kb_ids 均对当前用户可见，返回去重保序的 UUID 字符串列表。"""
    if not kb_ids:
        return []
    ensure_builtin_kbs_sync()
    parsed = _parse_kb_id_list(kb_ids)
    if len(parsed) != len([x for x in kb_ids if str(x or "").strip()]):
        raise ValidationException(message="知识库标识格式无效", errors={"knowledge_base_ids": list(kb_ids)})
    visible = set(_visible_kb_query(user_id).filter(kb_id__in=parsed).values_list("kb_id", flat=True))
    missing = [str(kid) for kid in parsed if kid not in visible]
    if missing:
        raise ValidationException(
            message=f"部分知识库不存在或无权访问：{', '.join(missing[:3])}",
            errors={"knowledge_base_ids": missing},
        )
    return [str(kid) for kid in parsed]
