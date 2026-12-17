from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)


class _ConfigGetter(Protocol):
    def get_value(self, key: str, default: str = "") -> str: ...


def _get_config_service() -> _ConfigGetter | None:
    from apps.core.interfaces import ServiceLocator

    return ServiceLocator.get_system_config_service()


@dataclass(frozen=True)
class LegalResearchTuningConfig:
    recall_weight_keyword: float = 0.18
    recall_weight_summary: float = 0.22
    recall_weight_bm25: float = 0.22
    recall_weight_vector: float = 0.18
    recall_weight_passage: float = 0.16
    recall_weight_metadata: float = 0.04

    passage_top_k: int = 5
    passage_max_chars: int = 18000
    passage_preview_max_chars: int = 1600

    feedback_query_limit: int = 3
    feedback_min_terms: int = 3
    feedback_min_score_floor: float = 0.62
    feedback_score_margin: float = 0.22

    query_variant_enabled: bool = True
    query_variant_max_count: int = 2
    query_variant_model: str = ""

    detail_cache_ttl_seconds: int = 21600
    similarity_cache_ttl_seconds: int = 86400
    similarity_local_cache_max_size: int = 1024

    semantic_vector_enabled: bool = True
    semantic_vector_model: str = ""
    semantic_vector_cache_ttl_seconds: int = 86400
    semantic_vector_local_cache_max_size: int = 2048

    weike_session_restrict_cooldown_seconds: int = 180
    weike_search_api_degrade_streak_threshold: int = 2
    weike_search_api_degrade_cooldown_seconds: int = 180

    dual_review_enabled: bool = True
    dual_review_model: str = "Qwen/Qwen2.5-14B-Instruct"
    dual_review_primary_weight: float = 0.62
    dual_review_secondary_weight: float = 0.38
    dual_review_trigger_floor: float = 0.60
    dual_review_gap_tolerance: float = 0.18
    dual_review_required_min: float = 0.55

    # ── 速度与准确率优化 V26.28 ──
    title_prefilter_enabled: bool = True
    title_prefilter_min_overlap: float = 0.15
    coarse_recall_hard_floor: float = 0.20
    llm_scoring_concurrency: int = 5
    element_extraction_enabled: bool = True
    element_extraction_model: str = ""
    element_extraction_timeout_seconds: int = 20

    online_tuning_enabled: bool = True
    online_min_similarity_delta: float = 0.0
    adaptive_threshold_enabled: bool = True
    adaptive_threshold_floor: float = 0.76
    adaptive_threshold_step: float = 0.025
    adaptive_threshold_scan_interval: int = 30

    # ── 语义向量常开模式 ──
    semantic_vector_always_on: bool = False

    # ── 交叉编码器重排序 ──
    reranker_enabled: bool = False
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_top_k: int = 10
    reranker_score_weight: float = 0.4
    reranker_api_base_url: str = ""

    @classmethod
    def load(cls) -> LegalResearchTuningConfig:
        try:
            config_service = _get_config_service()
        except Exception:
            return cls()
        if config_service is None:
            return cls()
        return cls(
            # 在线调参：这些键过去只有 services/task/feedback_loop.py 写入、并由它自己
            # 读-改-写做 clamp，而**评分消费侧从不读**，于是律师点「相关/不相关」时配置表在变、
            # 排序一点不变。这里补上读取，才算闭回路。
            #
            # key 名与 min/max 必须与 feedback_loop.py 的 _FloatTuningKey 保持一致：读侧比写侧
            # 宽，手改配置表时行为就不可预测；两处改一处必须同改另一处。
            online_tuning_enabled=_get_bool(
                config_service, "LEGAL_RESEARCH_ONLINE_TUNING_ENABLED", cls.online_tuning_enabled
            ),
            online_min_similarity_delta=_get_float(
                config_service,
                "LEGAL_RESEARCH_ONLINE_MIN_SIMILARITY_DELTA",
                cls.online_min_similarity_delta,
                -0.25,
                0.25,
            ),
            feedback_score_margin=_get_float(
                config_service, "LEGAL_RESEARCH_FEEDBACK_SCORE_MARGIN", cls.feedback_score_margin, 0.01, 0.6
            ),
            feedback_min_score_floor=_get_float(
                config_service, "LEGAL_RESEARCH_FEEDBACK_MIN_SCORE_FLOOR", cls.feedback_min_score_floor, 0.0, 1.0
            ),
            recall_weight_keyword=_get_float(
                config_service, "LEGAL_RESEARCH_RECALL_WEIGHT_KEYWORD", cls.recall_weight_keyword, 0.0, 3.0
            ),
            recall_weight_summary=_get_float(
                config_service, "LEGAL_RESEARCH_RECALL_WEIGHT_SUMMARY", cls.recall_weight_summary, 0.0, 3.0
            ),
            recall_weight_bm25=_get_float(
                config_service, "LEGAL_RESEARCH_RECALL_WEIGHT_BM25", cls.recall_weight_bm25, 0.0, 3.0
            ),
            recall_weight_vector=_get_float(
                config_service, "LEGAL_RESEARCH_RECALL_WEIGHT_VECTOR", cls.recall_weight_vector, 0.0, 3.0
            ),
            recall_weight_passage=_get_float(
                config_service, "LEGAL_RESEARCH_RECALL_WEIGHT_PASSAGE", cls.recall_weight_passage, 0.0, 3.0
            ),
            recall_weight_metadata=_get_float(
                config_service, "LEGAL_RESEARCH_RECALL_WEIGHT_METADATA", cls.recall_weight_metadata, 0.0, 3.0
            ),
            semantic_vector_always_on=_get_bool(
                config_service, "LEGAL_RESEARCH_SEMANTIC_VECTOR_ALWAYS_ON", cls.semantic_vector_always_on
            ),
            # 审计 B194-138：模型名原没有任何读取路径，默认空串会让语义向量与
            # ALWAYS_ON 开关一起静默失效；未显式配置时回退到平台配置的向量模型。
            semantic_vector_model=_get_text_with_fallback(
                config_service,
                "LEGAL_RESEARCH_SEMANTIC_VECTOR_MODEL",
                _default_semantic_vector_model,
                max_len=128,
            ),
            reranker_enabled=_get_bool(config_service, "LEGAL_RESEARCH_RERANKER_ENABLED", cls.reranker_enabled),
            reranker_model=_get_text(config_service, "LEGAL_RESEARCH_RERANKER_MODEL", cls.reranker_model, max_len=128),
            reranker_top_k=_get_int(config_service, "LEGAL_RESEARCH_RERANKER_TOP_K", cls.reranker_top_k, 1, 50),
            reranker_score_weight=_get_float(
                config_service, "LEGAL_RESEARCH_RERANKER_SCORE_WEIGHT", cls.reranker_score_weight, 0.0, 1.0
            ),
            # 审计 B194-141：base_url 原没有任何读取路径且默认为空，
            # create_reranker_from_tuning 恒返回 None；未显式配置时回退平台 base_url。
            reranker_api_base_url=_get_text_with_fallback(
                config_service,
                "LEGAL_RESEARCH_RERANKER_API_BASE_URL",
                _default_reranker_api_base_url,
                max_len=256,
            ),
        )

    @property
    def normalized_recall_weights(self) -> tuple[float, float, float, float, float, float]:
        raw = [
            max(0.0, self.recall_weight_keyword),
            max(0.0, self.recall_weight_summary),
            max(0.0, self.recall_weight_bm25),
            max(0.0, self.recall_weight_vector),
            max(0.0, self.recall_weight_passage),
            max(0.0, self.recall_weight_metadata),
        ]
        total = sum(raw)
        if total <= 0:
            defaults = [0.18, 0.22, 0.22, 0.18, 0.16, 0.04]
            total = sum(defaults)
            return tuple(v / total for v in defaults)  # type: ignore[return-value]
        return tuple(v / total for v in raw)  # type: ignore[return-value]


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _get_int(config_service: _ConfigGetter, key: str, default: int, min_value: int, max_value: int) -> int:
    raw = str(config_service.get_value(key, str(default)) or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(min_value, min(max_value, value))


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _get_float(config_service: _ConfigGetter, key: str, default: float, min_value: float, max_value: float) -> float:
    raw = str(config_service.get_value(key, str(default)) or "").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return max(min_value, min(max_value, value))


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _get_bool(config_service: _ConfigGetter, key: str, default: bool) -> bool:
    raw = str(config_service.get_value(key, "True" if default else "False") or "").strip().lower()
    if raw in {"1", "true", "yes", "on", "y"}:
        return True
    if raw in {"0", "false", "no", "off", "n"}:
        return False
    return default


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _get_text(config_service: _ConfigGetter, key: str, default: str, *, max_len: int) -> str:
    value = str(config_service.get_value(key, default) or "").strip()
    if not value:
        return default
    return value[:max_len]


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _get_text_with_fallback(
    config_service: _ConfigGetter,
    key: str,
    fallback: Callable[[], str],
    *,
    max_len: int,
) -> str:
    value = str(config_service.get_value(key, "") or "").strip()
    if value:
        return value[:max_len]
    return str(fallback() or "").strip()[:max_len]


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _default_semantic_vector_model() -> str:
    """未显式配置语义向量模型时，回退到当前 AI 平台配置的向量模型。"""
    from apps.core.llm.config import LLMConfig

    return str(LLMConfig.get_openai_compatible_embedding_model() or "").strip()


# ↓↓ 由 LegalResearchTuningConfig 下沉的模块级纯函数（四层架构静态方法棘轮）
def _default_reranker_api_base_url() -> str:
    """未显式配置重排服务地址时，回退到当前 AI 平台的 base_url。"""
    from apps.core.llm.config import LLMConfig

    return str(LLMConfig.get_openai_compatible_base_url() or "").strip()
