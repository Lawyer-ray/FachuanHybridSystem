from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from django.core.cache import cache

from apps.core.llm.config import LLMConfig

logger = logging.getLogger(__name__)

CACHE_KEY = "llm_model_list"
CACHE_KEY_STATUS = "llm_model_list_status"
DEFAULT_CACHE_TTL = 3600

# 预置默认模型列表（API 不可用时降级）
_FALLBACK_MODELS: list[dict[str, Any]] = []

# 已知模型的上下文窗口大小（API 未返回时的兜底）
_KNOWN_CONTEXT_WINDOWS: dict[str, int] = {
    "gpt-4o": 128000,
    "gpt-4o-mini": 128000,
    "gpt-4-turbo": 128000,
    "gpt-4": 8192,
    "gpt-3.5-turbo": 16385,
    "claude-sonnet-4": 200000,
    "claude-haiku-4-5": 200000,
    "deepseek-chat": 65536,
    "deepseek-reasoner": 65536,
    "kimi26": 1000000,  # 业务方口径 1M（2026-11-22）；与 pi/models.json 声明同源
    # kimi-k2 是现役模型（见 gateway_profile 的思考能力表）但**不是** 1M 口径：
    # 它与 kimi-2.6 是两个不同的权重，实测/模型卡为 256k。不写这一行的话，
    # 两个后端都会把未知模型 fail-open 到 1M（→ 780k 才开始压缩 → 跑到一半 400）。
    "kimi-k2": 256000,
}


def _normalize_model_key(model_id: str) -> str:
    """模型名归一：只留字母数字并转小写（``kimi-2.6`` / ``kimi26`` / ``Kimi_2.6`` → 同一个键）。"""
    return "".join(ch for ch in (model_id or "").lower() if ch.isalnum())


def _exact_known_context_window(model_id: str) -> int:
    """按归一化键精确查表（``kimi-2.6`` / ``kimi26`` / ``Kimi_2.6`` 命中同一条）。"""
    key = _normalize_model_key(model_id)
    if not key:
        return 0
    for name, window in _KNOWN_CONTEXT_WINDOWS.items():
        if _normalize_model_key(name) == key:
            return int(window or 0)
    return 0


def declared_context_window(model_id: str) -> int:
    """该模型的上下文窗口声明（未知返回 0，**不做猜测**）。

    存在的理由：agent 后端要决定「何时开始自动压缩」，而 pydantic-ai / pi 两个后端
    各自维护一份模型名→窗口的表必然漂移（历史上 `pydantic_ai_history` 把 `kimi-2.6`
    写成 256k，而这里声明的是 1M，同一段对话换个后端就突然开始摘要）。所以两边
    都只能从这里取真值，未知时才回落到各自的代码默认值 + 环境变量。
    """
    key = _normalize_model_key(model_id)
    if not key:
        return 0
    # **最长匹配优先**：`gpt-4o-mini` 同时包含 `gpt4o`(128k) 与 `gpt4`(8192) 时取更长的键，
    # 否则会被短键抢走，把 128k 模型当成 8k 每轮摘要。但键尾是数字且后一字符也是数字时
    # （`gpt-4.1`→`gpt41`、`kimi-k2.5`→`kimik25`）说明是另一个版本号，不能按子串归到短键，
    # 按未登记返回 0（不做猜测）。
    best: tuple[int, int] = (0, 0)
    for name, window in _KNOWN_CONTEXT_WINDOWS.items():
        declared = _normalize_model_key(name)
        if not declared:
            continue
        start = key.find(declared)
        if start == -1:
            continue
        end = start + len(declared)
        if declared[-1].isdigit() and end < len(key) and key[end].isdigit():
            continue
        best = max(best, (len(declared), int(window or 0)))
    return best[1]


def _make_model(model_id: str, context_window: int = 0) -> dict[str, Any]:
    """构建标准模型字典"""
    ctx = context_window or _exact_known_context_window(model_id)
    return {
        "id": model_id,
        "name": model_id.split("/")[-1].split(":")[-1],
        "context_window": ctx,
    }


@dataclass
class ModelListResult:
    """模型列表获取结果"""

    models: list[dict[str, Any]] = field(default_factory=list)
    is_fallback: bool = False
    error_message: str = ""

    @property
    def is_ok(self) -> bool:
        return not self.is_fallback


class ModelListService:
    """模型列表公共服务（AI 平台表 / LLMProvider 路由）"""

    def __init__(self, cache_ttl: int = DEFAULT_CACHE_TTL) -> None:
        self._cache_ttl = cache_ttl

    def get_models(self) -> list[dict[str, Any]]:
        """获取可用模型列表，优先从缓存读取"""
        result = self.get_result()
        return result.models

    def get_result(self) -> ModelListResult:
        """获取模型列表及连接状态，优先从缓存读取。

        自动合并 SystemConfig 中配置的额外模型（LLM_EXTRA_MODELS 等），
        确保所有消费者都能看到完整模型列表。
        """
        cached: list[dict[str, Any]] | None = cache.get(CACHE_KEY)
        cached_status: dict[str, Any] | None = cache.get(CACHE_KEY_STATUS)
        if cached is not None and cached_status is not None:
            result = ModelListResult(
                models=cached,
                is_fallback=cached_status.get("is_fallback", False),
                error_message=cached_status.get("error_message", ""),
            )
        else:
            result = self._fetch_from_api()
            cache.set(CACHE_KEY, result.models, self._cache_ttl)
            cache.set(
                CACHE_KEY_STATUS,
                {"is_fallback": result.is_fallback, "error_message": result.error_message},
                self._cache_ttl,
            )

        # 合并 SystemConfig 中的模型（LLM_EXTRA_MODELS 等）
        result.models = self._merge_system_config_models(result.models)
        return result

    @staticmethod
    def _merge_system_config_models(api_models: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """将 SystemConfig 中用户显式配置的模型合并到 API 模型列表中."""
        seen: set[str] = {m.get("id", "") for m in api_models}
        merged: list[dict[str, Any]] = []

        def _add(model_id: str) -> None:
            mid = model_id.strip()
            if mid and mid not in seen:
                seen.add(mid)
                merged.append(_make_model(mid))

        # 1. LLM_EXTRA_MODELS（用户在 SystemConfig 中配置的额外模型）
        extra_raw = LLMConfig._get_system_config("LLM_EXTRA_MODELS", "")
        if extra_raw:
            for part in extra_raw.split(","):
                _add(part)

        # 2. 当前配置的默认模型（Ollama 已下线，仅 openai_compatible）
        default_model = LLMConfig.get_openai_compatible_model()
        if default_model:
            _add(default_model)

        # 3. 各 AI 平台（LLMProvider）注册的模型
        for provider in LLMConfig._get_llm_providers():
            for model_id in provider.all_models:
                _add(model_id)

        return merged + api_models

    @staticmethod
    async def _amerge_system_config_models(api_models: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """异步版本。将 SystemConfig 中用户显式配置的模型合并到 API 模型列表中."""
        seen: set[str] = {m.get("id", "") for m in api_models}
        merged: list[dict[str, Any]] = []

        def _add(model_id: str) -> None:
            mid = model_id.strip()
            if mid and mid not in seen:
                seen.add(mid)
                merged.append(_make_model(mid))

        # 1. LLM_EXTRA_MODELS（用户在 SystemConfig 中配置的额外模型）
        extra_raw = await LLMConfig._get_system_config_async("LLM_EXTRA_MODELS", "")
        if extra_raw:
            for part in extra_raw.split(","):
                _add(part)

        # 2. 当前配置的默认模型（Ollama 已下线，仅 openai_compatible）
        default_model = await LLMConfig.get_openai_compatible_model_async()
        if default_model:
            _add(default_model)

        # 3. 各 AI 平台（LLMProvider）注册的模型
        for provider in await LLMConfig._aget_llm_providers():
            for model_id in provider.all_models:
                _add(model_id)

        return merged + api_models

    def _fetch_from_api(self) -> ModelListResult:
        """获取模型列表基线（AI 平台注册的模型在 merge 阶段并入）。"""
        return ModelListResult(
            models=self._get_fallback_models(),
            is_fallback=True,
            error_message="使用默认模型列表（AI 平台模型将在合并阶段补齐）",
        )

    async def aget_result(self) -> ModelListResult:
        """异步版本。获取模型列表及连接状态，优先从缓存读取。"""
        cached: list[dict[str, Any]] | None = await cache.aget(CACHE_KEY)
        cached_status: dict[str, Any] | None = await cache.aget(CACHE_KEY_STATUS)
        if cached is not None and cached_status is not None:
            result = ModelListResult(
                models=cached,
                is_fallback=cached_status.get("is_fallback", False),
                error_message=cached_status.get("error_message", ""),
            )
        else:
            result = await self._afetch_from_api()
            await cache.aset(CACHE_KEY, result.models, self._cache_ttl)
            await cache.aset(
                CACHE_KEY_STATUS,
                {"is_fallback": result.is_fallback, "error_message": result.error_message},
                self._cache_ttl,
            )

        result.models = await self._amerge_system_config_models(result.models)
        return result

    async def aget_models(self) -> list[dict[str, Any]]:
        """异步版本。获取可用模型列表，优先从缓存读取。"""
        result = await self.aget_result()
        return result.models

    async def _afetch_from_api(self) -> ModelListResult:
        """异步版本。获取模型列表基线（AI 平台注册的模型在 merge 阶段并入）。"""
        return ModelListResult(
            models=self._get_fallback_models(),
            is_fallback=True,
            error_message="使用默认模型列表（AI 平台模型将在合并阶段补齐）",
        )

    @staticmethod
    def _get_fallback_models() -> list[dict[str, Any]]:
        """返回预置默认模型列表"""
        return list(_FALLBACK_MODELS)
