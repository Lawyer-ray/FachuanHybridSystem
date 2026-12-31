"""核心路径模型外发闸门（本地模式 / 仅本地平台）。

材料分类等需要把案件文本片段发给 LLM 的路径，外发前必须同时满足：

- 进程级保密开关 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY`` 未开启（与 #1092 同一开关语义）；
- 当前路由模型解析到的 AI 平台是本机/私网地址（``is_local_or_private_url``），
  且平台 ``fallback_models`` 全部解析到本机/私网平台（避免主模型失败后跨平台/外部重试）。

解析失败、无平台、无路由模型一律 fail-closed，按非本地处理。
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("apps.core.llm.egress_policy")

LOCAL_ONLY_ENV = "PDF_SPLIT_LAYOUT_LOCAL_ONLY"
CALLER_MATERIAL_CLASSIFICATION = "core.material_classification"


def local_layout_only_enabled() -> bool:
    """``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1``：进程级保密开关，禁止任何模型外发。"""
    return os.getenv(LOCAL_ONLY_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def is_local_provider_for_model(model: str) -> bool:
    """所选模型对应的 AI 平台是否为本机/私网，且全部降级模型也解析到本机/私网平台。"""
    if not model:
        return False
    try:
        from apps.core.llm.config import LLMConfig
        from apps.core.llm.provider_endpoint import is_local_or_private_url

        provider = LLMConfig.get_openai_compatible_provider(model)
        if provider is None or not is_local_or_private_url(provider.base_url or ""):
            return False
        for fallback_model in provider.fallback_models:
            fallback_provider = LLMConfig.get_openai_compatible_provider(fallback_model)
            if fallback_provider is None or not is_local_or_private_url(fallback_provider.base_url or ""):
                return False
        return True
    except (ImportError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
        logger.warning("解析 AI 平台外发边界失败，按非本地处理（禁止外发）", exc_info=True)
        return False


def material_classification_egress_block_reason() -> str:
    """材料分类外发闸门：返回阻断原因码；空串表示允许调用 LLM。"""
    if local_layout_only_enabled():
        return "local_only"
    try:
        from apps.core.llm.config import LLMConfig

        model = (LLMConfig.get_openai_compatible_model() or "").strip()
    except (ImportError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
        logger.warning("解析材料分类路由模型失败，按非本地处理（禁止外发）", exc_info=True)
        return "skipped_external"
    if is_local_provider_for_model(model):
        return ""
    return "skipped_external"


def model_egress_block_reason(model: str | None = None) -> str:
    """通用模型外发闸门：返回阻断原因码；空串表示允许调用 LLM。

    ``model`` 为空时按统一层默认路由模型判定；解析失败 / 未配置 / 公网平台 /
    降级链含公网平台一律 fail-closed 返回 ``skipped_external``。
    """
    if local_layout_only_enabled():
        return "local_only"
    candidate = (model or "").strip()
    if not candidate:
        try:
            from apps.core.llm.config import LLMConfig

            candidate = (LLMConfig.get_openai_compatible_model() or "").strip()
        except (ImportError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
            logger.warning("解析模型外发边界失败，按非本地处理（禁止外发）", exc_info=True)
            return "skipped_external"
    if candidate and is_local_provider_for_model(candidate):
        return ""
    return "skipped_external"


__all__ = [
    "model_egress_block_reason",
    "CALLER_MATERIAL_CLASSIFICATION",
    "LOCAL_ONLY_ENV",
    "is_local_provider_for_model",
    "local_layout_only_enabled",
    "material_classification_egress_block_reason",
]
