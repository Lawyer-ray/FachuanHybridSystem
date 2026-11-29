"""``openai_compatible`` 异步路径的租约释放：必须走协程版 ``arelease_slot``。

背景：``KeyPool.release_slot`` 内部是同步 ``redis_lease.release_lease``——在事件循环里做一次
Redis ``ZREM`` 往返，会把同时段在飞的其他请求（每条 SSE 都在同一个循环上）一起卡住。本文件
锁四件事：

1. async chat / async stream 的**成功**释放都 ``await pool.arelease_slot(...)``，参数
   （``success`` / ``model`` / ``tokens``）与同步版逐项一致；
2. 上游抛错时仍按 ``success=False`` 释放，且原始异常不被吞掉（同一个实例继续上抛）；
3. 池子只有同步 ``release_slot``（单测替身常见的形状）时 async 路径退回同步调用并跑通
   ——兼容分支不能给替身挖坑；
4. 同步 chat 路径零改动：仍只调同步 ``release_slot``，绝不 ``await`` 协程版。

全部离线：``_aresolve_provider`` / ``_chat_async_once`` / ``_create_async_stream`` /
``_chat_sync_once`` / ``_key_pool`` 一律用假实现顶掉。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from apps.core.llm.backends.base import BackendConfig, LLMResponse, OpenAIProviderConfig
from apps.core.llm.backends.openai_compatible import OpenAICompatibleBackend
from apps.core.llm.exceptions import LLMAPIError
from apps.core.llm.key_pool import SlotLease

_MODEL = "kimi-2.6"
_MESSAGES = [{"role": "user", "content": "hi"}]
_ASYNC_MUST_NOT_CALL_SYNC = "异步路径不许调同步 release_slot：那是事件循环里的一次 Redis 往返"
_SYNC_MUST_NOT_CALL_ASYNC = "同步路径不许 await 协程版 arelease_slot"


def _backend() -> tuple[OpenAICompatibleBackend, OpenAIProviderConfig]:
    provider = OpenAIProviderConfig(
        name="pool-provider",
        base_url="https://api.example.com/v1",
        api_keys=["sk-fake-1"],  # pragma: allowlist secret
        default_model=_MODEL,
    )
    config = BackendConfig(
        name="openai_compatible",
        enabled=True,
        priority=1,
        default_model=_MODEL,
        providers=[provider],
    )
    return OpenAICompatibleBackend(config=config), provider


def _response() -> LLMResponse:
    return LLMResponse(
        content="ok",
        model=_MODEL,
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=42,
        duration_ms=1.0,
    )


def _chunk(content: str) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content))], usage=None)


class _LeasePoolBase:
    """假池公共部分：单 Key、单次尝试，租约形状与生产 ``SlotLease`` 一致。"""

    def __init__(self) -> None:
        self.lease = SlotLease(index=0, key="sk-fake-1")  # pragma: allowlist secret
        self.releases: list[dict[str, Any]] = []

    def has_key_for(self, model: str = "") -> bool:
        return True

    def attempt_budget(self, model: str = "") -> int:
        return 1

    def candidate_count(self, model: str = "") -> int:
        return 1

    def is_cooling(self, idx: int, model: str = "") -> bool:
        return False

    def acquire_slot(
        self, model: str = "", *, timeout: float | None = None, lease_ttl: float | None = None
    ) -> SlotLease:
        return self.lease

    async def aacquire_slot(
        self, model: str = "", *, timeout: float | None = None, lease_ttl: float | None = None
    ) -> SlotLease:
        return self.lease


class _CoroutineReleasePool(_LeasePoolBase):
    """生产形状：有协程版 ``arelease_slot`` 记账；同步版一旦被调就炸。"""

    async def arelease_slot(self, lease: SlotLease, **kwargs: Any) -> None:
        self.releases.append(kwargs)

    def release_slot(self, lease: SlotLease, **kwargs: Any) -> None:
        raise AssertionError(_ASYNC_MUST_NOT_CALL_SYNC)


class _SyncOnlyReleasePool(_LeasePoolBase):
    """替身形状：只有同步 ``release_slot``，没有协程版（兼容分支要认得这种池）。"""

    def release_slot(self, lease: SlotLease, **kwargs: Any) -> None:
        self.releases.append(kwargs)


class _SyncPathPool(_LeasePoolBase):
    """同步路径专用：同步版记账；协程版一旦被 ``await`` 就炸。"""

    def release_slot(self, lease: SlotLease, **kwargs: Any) -> None:
        self.releases.append(kwargs)

    async def arelease_slot(self, lease: SlotLease, **kwargs: Any) -> None:
        raise AssertionError(_SYNC_MUST_NOT_CALL_ASYNC)


class TestAsyncPathsReleaseViaCoroutine:
    @pytest.mark.asyncio
    async def test_achat_and_astream_await_arelease_slot(self) -> None:
        """async chat 与 async stream 都应以协程版释放，参数与同步版一致。"""
        backend, provider = _backend()
        chat_pool = _CoroutineReleasePool()

        with (
            patch.object(backend, "_aresolve_provider", new=AsyncMock(return_value=provider)),
            patch.object(backend, "_key_pool", return_value=chat_pool),
            patch.object(backend, "_chat_async_once", new=AsyncMock(return_value=_response())),
        ):
            await backend.achat(_MESSAGES, model=_MODEL)

        assert chat_pool.releases == [{"success": True, "model": _MODEL, "tokens": 42}], (
            "async chat 必须以协程版释放，且 tokens 取的是 LLMResponse.total_tokens"
        )

        stream_pool = _CoroutineReleasePool()

        async def _stream() -> AsyncIterator[Any]:
            yield _chunk("你")
            yield _chunk("好")

        with (
            patch.object(backend, "_aresolve_provider", new=AsyncMock(return_value=provider)),
            patch.object(backend, "_key_pool", return_value=stream_pool),
            patch.object(backend, "_create_async_stream", new=AsyncMock(side_effect=lambda *a, **k: _stream())),
        ):
            chunks = [chunk async for chunk in backend.astream(_MESSAGES, model=_MODEL)]

        assert [chunk.content for chunk in chunks] == ["你", "好"]
        assert stream_pool.releases == [{"success": True, "model": _MODEL, "error": None, "cooldown_seconds": None}], (
            "流式生成器结束后也必须以协程版释放（一次，不重复）"
        )


class TestAsyncFailedRelease:
    @pytest.mark.asyncio
    async def test_achat_releases_failed_lease_and_reraises_original(self) -> None:
        """上游抛错：仍以 ``success=False`` 协程释放，异常原样上抛（同一个实例）。"""
        backend, provider = _backend()
        pool = _CoroutineReleasePool()
        upstream = LLMAPIError(message="上游 400", status_code=400)

        with (
            patch.object(backend, "_aresolve_provider", new=AsyncMock(return_value=provider)),
            patch.object(backend, "_key_pool", return_value=pool),
            patch.object(backend, "_chat_async_once", new=AsyncMock(side_effect=upstream)),
        ):
            with pytest.raises(LLMAPIError) as exc_info:
                await backend.achat(_MESSAGES, model=_MODEL)

        assert exc_info.value is upstream, "释放逻辑不能吞掉或替换原始异常"
        assert pool.releases == [{"success": False, "model": _MODEL, "error": upstream, "cooldown_seconds": None}]


class TestReleaseCompatibilityBranch:
    @pytest.mark.asyncio
    async def test_async_path_falls_back_to_sync_release(self) -> None:
        """池子没有协程版（只实现了同步 ``release_slot``）时 async 路径仍跑通。"""
        backend, provider = _backend()
        pool = _SyncOnlyReleasePool()

        with (
            patch.object(backend, "_aresolve_provider", new=AsyncMock(return_value=provider)),
            patch.object(backend, "_key_pool", return_value=pool),
            patch.object(backend, "_chat_async_once", new=AsyncMock(return_value=_response())),
        ):
            result = await backend.achat(_MESSAGES, model=_MODEL)

        assert result.content == "ok"
        assert pool.releases == [{"success": True, "model": _MODEL, "tokens": 42}], "兼容分支只释放一次"


class TestSyncPathUnchanged:
    def test_sync_chat_releases_exactly_once(self) -> None:
        """同步 chat 仍只调同步 ``release_slot``——不许顺手把它也改成协程版。"""
        backend, provider = _backend()
        pool = _SyncPathPool()

        with (
            patch.object(backend, "_resolve_provider", return_value=provider),
            patch.object(backend, "_key_pool", return_value=pool),
            patch.object(backend, "_chat_sync_once", return_value=_response()),
        ):
            result = backend.chat(_MESSAGES, model=_MODEL)

        assert result.content == "ok"
        assert pool.releases == [{"success": True, "model": _MODEL, "tokens": 42}]
