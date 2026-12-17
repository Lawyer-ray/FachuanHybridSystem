"""Business logic services."""

import hashlib
import logging

from asgiref.sync import sync_to_async
from django.db import connection, transaction

from apps.core.llm.exceptions import LLMError
from apps.litigation_ai.models import EvidenceChunk

from .evidence_draft_md_service import EvidenceDraftMdService, chunks_from_draft_segments
from .evidence_embedding_service import EvidenceEmbeddingService
from .evidence_text_extraction_service import EvidenceTextExtractionService
from .evidence_vector_store_service import EvidenceVectorStoreService

logger = logging.getLogger("apps.litigation_ai")

# 负缓存标记的 extraction_method 值：解析出 0 chunk 的文件也落一行空标记，
# 让下方的 exists() 命中——否则纯图片/空 PDF 每次检索都会重新跑 pymupdf+OCR
EMPTY_EXTRACTION_METHOD = "no_text"


def _acquire_ingest_lock(evidence_item_id: int) -> None:
    """串行化同一证据的并发 ingest（事务级咨询锁，须在 transaction.atomic 内调用）。

    唯一约束 (evidence_item, page_start) 覆盖不到 page_start=NULL 的 md 续块与
    负缓存标记行（PG NULLS DISTINCT），且 exists() 与 bulk_create 之间有窗口，
    不加锁会双写重复 chunk（B218-84）。
    """
    if connection.vendor != "postgresql":
        return
    digest = hashlib.sha256(f"evidence_rag_ingest:{evidence_item_id}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


class EvidenceRAGService:
    def ensure_ingested(self, evidence_item_ids: list[int], max_pages_per_item: int = 20) -> None:  # pragma: no cover
        from ..wiring import get_evidence_query_service

        extraction = EvidenceTextExtractionService()
        draft_md = EvidenceDraftMdService()
        items = get_evidence_query_service().list_evidence_item_ids_with_files_internal(evidence_item_ids)
        for item in items:
            if not item.file_path:
                continue
            if EvidenceChunk.objects.filter(evidence_item_id=item.id).exists():
                continue
            # 优先消费预处理 md（律师核对过、含版面/表格）：有则全量切 chunk，
            # 不受 max_pages_per_item 限制；无则回落 pymupdf 重抽（仍受页数上限）。
            segments = draft_md.find_draft_segments(item.id)
            if segments:
                chunks = chunks_from_draft_segments(segments)
            else:
                chunks = extraction.extract_chunks(item.file_path, max_pages=max_pages_per_item)
            self._bulk_ingest(item.id, chunks)

    async def aensure_ingested(
        self, evidence_item_ids: list[int], max_pages_per_item: int = 20
    ) -> None:  # pragma: no cover
        """异步版本 — 确保证据已入库.文件 I/O 通过 sync_to_async 卸载到线程池."""
        from ..wiring import get_evidence_query_service

        extraction = EvidenceTextExtractionService()
        draft_md = EvidenceDraftMdService()
        items = await sync_to_async(get_evidence_query_service().list_evidence_item_ids_with_files_internal)(
            evidence_item_ids
        )
        for item in items:
            if not item.file_path:
                continue
            if await EvidenceChunk.objects.filter(evidence_item_id=item.id).aexists():
                continue
            segments = await sync_to_async(draft_md.find_draft_segments)(item.id)
            if segments:
                chunks = chunks_from_draft_segments(segments)
            else:
                chunks = await sync_to_async(extraction.extract_chunks)(item.file_path, max_pages=max_pages_per_item)
            await sync_to_async(self._bulk_ingest)(item.id, chunks)

    def _bulk_ingest(self, evidence_item_id: int, chunks: list[dict]) -> None:
        """按行数差打点入库：并发下靠事务级咨询锁 + 锁内复查幂等，辅以唯一约束 + ignore_conflicts。

        bulk_create(ignore_conflicts=True) 不保证回填主键，创建数以入库前后行数差为准
        （并发方先落库时本方解析结果整批被跳过，created=0 属预期）。
        """
        to_create = [
            EvidenceChunk(
                evidence_item_id=evidence_item_id,
                page_start=c.get("page_start"),
                page_end=c.get("page_end"),
                text=c.get("text", ""),
                extraction_method=c.get("extraction_method"),
            )
            for c in chunks
        ]
        if not chunks:
            # 空 chunks 负缓存：page_start=None 与真实 chunk（恒 ≥1）不撞唯一约束
            to_create = [EvidenceChunk(evidence_item_id=evidence_item_id, extraction_method=EMPTY_EXTRACTION_METHOD)]
        with transaction.atomic():
            _acquire_ingest_lock(evidence_item_id)
            # 锁内复查：并发方已先落库时整批跳过，避免 NULL page_start 行双写
            if EvidenceChunk.objects.filter(evidence_item_id=evidence_item_id).exists():
                logger.info("证据 chunk 入库: item=%s 解析=%d 新建=0（并发方已入库）", evidence_item_id, len(chunks))
                return
            before = EvidenceChunk.objects.filter(evidence_item_id=evidence_item_id).count()
            EvidenceChunk.objects.bulk_create(to_create, ignore_conflicts=True)
            created = EvidenceChunk.objects.filter(evidence_item_id=evidence_item_id).count() - before
        logger.info(
            "证据 chunk 入库: item=%s 解析=%d 新建=%d（0=并发方已入库或冲突跳过）",
            evidence_item_id,
            len(chunks),
            created,
        )

    def _attach_scores(self, results: list[tuple[EvidenceChunk, float]]) -> list[EvidenceChunk]:
        """过滤无文本/无相似度的 chunk，并把检索相关性分回填到 ``chunk.score``。

        S23-16（2026-11-23 二轮审计）：原实现是
        ``[chunk for chunk, _score in results if ...]``——把 ``store.search`` 的分数直接丢在
        推导式里，调用方 ``EvidenceDigestService`` 读 ``getattr(chunk, "score", 0.0)``
        恒得 0.0（``EvidenceChunk`` 也没有 score 列）。现在把分挂到 chunk 实例上，
        只在本次检索结果内有效，不落库。

        B218-28：维度不一致（历史哈希向量）或空向量时 ``cosine_similarity`` 恒 0.0，
        这类 chunk 并非真命中，不能按主键序充当 top_k 结果。
        """
        chunks: list[EvidenceChunk] = []
        for chunk, score in results:
            if not (chunk.text or "").strip():
                continue
            if score <= 0.0:
                continue
            chunk.score = score
            chunks.append(chunk)
        return chunks

    def retrieve(self, query: str, evidence_item_ids: list[int], top_k: int = 5) -> list[EvidenceChunk]:
        embedding_service = EvidenceEmbeddingService()
        store = EvidenceVectorStoreService()

        try:
            query_emb = embedding_service.embed_texts([query])[0]
        except LLMError:
            logger.warning("查询向量化失败，跳过 RAG 检索", exc_info=True)
            return []

        # 只物化轻字段（id/text）：embedding 是数十 KB 级 JSONField，原写法整表物化仅为
        # 判空。embedding 列 NOT NULL 且取值只会是 [] 或非空向量（upsert_embeddings 是
        # 唯一写入方），DB 侧 embedding=[] 与 Python not c.embedding 语义等价。
        # 负缓存标记行（空解析占位）无文本可向量化，排除掉。
        missing_rows = list(
            EvidenceChunk.objects.filter(evidence_item_id__in=evidence_item_ids, embedding=[])
            .exclude(extraction_method=EMPTY_EXTRACTION_METHOD)
            .values_list("id", "text")
        )
        if missing_rows:
            missing_ids = [row[0] for row in missing_rows]
            try:
                embs = embedding_service.embed_texts([row[1] for row in missing_rows])
            except LLMError:
                logger.warning("证据向量化失败，跳过本批向量入库", exc_info=True)
            else:
                store.upsert_embeddings(missing_ids, embs)

        results = store.search(query_emb, evidence_item_ids=evidence_item_ids, top_k=top_k)
        return self._attach_scores(results)

    async def aretrieve(self, query: str, evidence_item_ids: list[int], top_k: int = 5) -> list[EvidenceChunk]:
        """异步版本 — 检索相关证据片段."""
        embedding_service = EvidenceEmbeddingService()
        store = EvidenceVectorStoreService()

        try:
            query_vec = (await sync_to_async(embedding_service.embed_texts)([query]))[0]
        except LLMError:
            logger.warning("查询向量化失败，跳过 RAG 检索", exc_info=True)
            return []

        # 同步版 retrieve：只物化轻字段（id/text），避免整表物化大 embedding JSONField。
        # 负缓存标记行（空解析占位）无文本可向量化，排除掉。
        missing_rows = [
            row
            async for row in EvidenceChunk.objects.filter(evidence_item_id__in=evidence_item_ids, embedding=[])
            .exclude(extraction_method=EMPTY_EXTRACTION_METHOD)
            .values_list("id", "text")
        ]
        if missing_rows:
            missing_ids = [row[0] for row in missing_rows]
            try:
                embs = await sync_to_async(embedding_service.embed_texts)([row[1] for row in missing_rows])
            except LLMError:
                logger.warning("证据向量化失败，跳过本批向量入库", exc_info=True)
            else:
                await sync_to_async(store.upsert_embeddings)(missing_ids, embs)

        results = await sync_to_async(store.search)(query_vec, evidence_item_ids=evidence_item_ids, top_k=top_k)
        return self._attach_scores(results)
