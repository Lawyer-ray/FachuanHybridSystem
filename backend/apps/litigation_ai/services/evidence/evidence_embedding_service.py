"""Business logic services."""

from typing import Any

from apps.core.interfaces import ServiceLocator


class EvidenceEmbeddingService:  # pragma: no cover
    def __init__(self, llm_service: Any | None = None) -> None:  # pragma: no cover
        self._llm_service = llm_service

    @property
    def llm_service(self) -> Any:  # pragma: no cover
        if self._llm_service is None:
            self._llm_service = ServiceLocator.get_llm_service()
        return self._llm_service

    def embed_texts(self, texts: list[str]) -> list[list[float]]:  # pragma: no cover
        """在线向量化；失败直接抛出 LLM 异常，不再静默回退本地哈希向量。

        本地 md5 哈希向量与在线嵌入的维度/语义空间均不同：一旦落库，在线查询向量
        与它 cosine 恒 0.0，检索会按主键序返回 top_k 条假结果，且 embedding 非空后
        不会重嵌（B218-28）。失败由调用方 EvidenceRAGService 显式降级。
        """
        if not texts:
            return []
        return self.llm_service.embed_texts(texts=texts, backend="openai_compatible", fallback=False)  # type: ignore[no-any-return]
