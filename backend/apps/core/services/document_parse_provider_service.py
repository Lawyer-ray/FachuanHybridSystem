"""文档解析平台（供应商）配置服务。

从 DocumentParseProvider 模型读取启用的解析平台配置，带进程内 TTL 缓存与跨进程代次校验。
参考 LLMProviderService 的实现模式，供解析后端与 ParserFactory 使用。
"""

from __future__ import annotations

import logging
import time
from typing import ClassVar

from apps.core.models import DocumentParseProvider

logger = logging.getLogger("apps.core.services.document_parse_provider")


def _config_generation() -> int:
    """跨进程配置代次（缓存不可用时返回 0 = 只靠 TTL）。"""
    try:
        from apps.core.llm.key_health import config_generation

        return config_generation()
    except (ImportError, AttributeError, OSError):  # pragma: no cover
        return 0


class ParseProviderService:
    """解析平台配置服务（进程内 TTL 缓存 + 跨进程代次校验）。"""

    _CACHE_TTL_SECONDS: ClassVar[float] = 300.0
    _cache: ClassVar[tuple[list[DocumentParseProvider], float, int] | None] = None

    @classmethod
    def invalidate_cache(cls) -> None:
        """清空平台配置缓存，并递增跨进程代次让其它 worker / qcluster / MCP 进程重载。"""
        cls._cache = None
        try:
            from apps.core.llm.key_health import bump_config_generation

            bump_config_generation()
        except (ImportError, AttributeError, OSError):  # pragma: no cover - 缓存不可用时只清本进程
            logger.debug("递增配置代次失败，仅本进程缓存生效", exc_info=True)

    @classmethod
    def get_providers(cls) -> list[DocumentParseProvider]:
        """同步读取启用的解析平台列表（带缓存，按优先级排序）。"""
        generation = _config_generation()
        cached = cls._cache
        if cached is not None:
            value, cached_at, cached_generation = cached
            fresh = time.monotonic() - cached_at <= cls._CACHE_TTL_SECONDS
            same_generation = generation == 0 or cached_generation == generation
            if fresh and same_generation:
                return value

        try:
            providers = cls._load_from_db()
        except Exception:
            logger.warning("[ParseProviderService] 读取解析平台配置失败", exc_info=True)
            # 读库失败不写缓存：一次 DB/解密抖动不能把「没有启用平台」固化一整个 TTL
            return cached[0] if cached is not None else []
        # 查询期间若有 Admin 失效（代次已前进），不把旧结果写回缓存
        if _config_generation() == generation:
            cls._cache = (providers, time.monotonic(), generation)
        return providers

    @classmethod
    def get_provider(cls, provider_type: str) -> DocumentParseProvider | None:
        """按服务类型获取优先级最高的启用平台。

        Args:
            provider_type: DocumentParseProvider.ProviderType 值（textin / mineru）。

        Returns:
            匹配的启用平台；未配置时返回 None。
        """
        candidates = [p for p in cls.get_providers() if p.provider_type == provider_type]
        if not candidates:
            return None
        return min(candidates, key=lambda p: (p.priority, p.pk))

    @classmethod
    def _load_from_db(cls) -> list[DocumentParseProvider]:
        rows = list(DocumentParseProvider.objects.filter(enabled=True))
        rows.sort(key=lambda p: (p.priority, p.pk))
        return rows
