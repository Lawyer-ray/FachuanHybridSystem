"""免鉴权本地平台（Ollama / llama.cpp / vLLM）在服务通道上的真实 SDK 契约。

锁三件事：

1. 空 Key / 占位 Key 建客户端不抛 ``Missing credentials``；
2. 发到上游的请求**不带** ``Authorization`` 头（不能把占位符当 Bearer 发出去）；
3. 有真实 Key 时照旧带 ``Authorization: Bearer <key>``（不回归鉴权路径）。

走真实 ``openai`` SDK + ``httpx2.MockTransport``，不连网络。
"""

from __future__ import annotations

import json

import httpx2
import openai
import pytest

from apps.core.llm.backends.base import BackendConfig, OpenAIProviderConfig
from apps.core.llm.backends.openai_compatible import OpenAICompatibleBackend
from apps.core.llm.provider_endpoint import KEYLESS_API_KEY

CHAT_RESPONSE = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}
EMBED_RESPONSE = {
    "object": "list",
    "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
    "model": "embed",
    "usage": {"prompt_tokens": 1, "total_tokens": 1},
}


class _Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path.endswith("/embeddings"):
            return httpx2.Response(200, json=EMBED_RESPONSE)
        return httpx2.Response(200, json=CHAT_RESPONSE)

    def last_has_auth(self) -> bool:
        return any(key.lower() == "authorization" for key in self.requests[-1].headers)


def _provider(key: str) -> OpenAIProviderConfig:
    return OpenAIProviderConfig(
        name="local",
        base_url="http://127.0.0.1:11434/v1",
        api_keys=[key] if key else [],
        default_model="m",
        embedding_model="embed",
    )


def _backend(provider: OpenAIProviderConfig) -> BackendConfig:
    return BackendConfig(
        name="oai",
        enabled=True,
        priority=1,
        default_model="m",
        providers=[provider],
    )


def _patch_real_clients(monkeypatch: pytest.MonkeyPatch, recorder: _Recorder) -> None:
    """把后端建客户端的两处换成「真实 SDK + MockTransport」，保留生产参数逻辑之外的一切。"""

    def build_sync(self: OpenAICompatibleBackend, api_key: str, base_url: str, timeout_seconds: float) -> openai.OpenAI:
        http_client = httpx2.Client(transport=httpx2.MockTransport(recorder.handler), timeout=timeout_seconds)
        return openai.OpenAI(
            api_key=api_key if api_key else KEYLESS_API_KEY,
            base_url=base_url,
            http_client=http_client,
            max_retries=0,
            timeout=timeout_seconds,
        )

    async def build_async(
        self: OpenAICompatibleBackend, api_key: str, base_url: str, timeout_seconds: float
    ) -> openai.AsyncOpenAI:
        http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(recorder.handler), timeout=timeout_seconds)
        return openai.AsyncOpenAI(
            api_key=api_key if api_key else KEYLESS_API_KEY,
            base_url=base_url,
            http_client=http_client,
            max_retries=0,
            timeout=timeout_seconds,
        )

    monkeypatch.setattr(OpenAICompatibleBackend, "_build_sync_client", build_sync)
    monkeypatch.setattr(OpenAICompatibleBackend, "_build_async_client", build_async)


class TestKeylessChat:
    def test_empty_key_chat_omits_authorization(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _Recorder()
        _patch_real_clients(monkeypatch, recorder)
        backend = OpenAICompatibleBackend(config=_backend(_provider("")))

        result = backend.chat([{"role": "user", "content": "hi"}], model="m")

        assert result.content == "ok"
        assert len(recorder.requests) == 1
        assert recorder.last_has_auth() is False
        body = json.loads(recorder.requests[0].read())
        assert body["model"] == "m"

    def test_placeholder_key_chat_omits_authorization(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _Recorder()
        _patch_real_clients(monkeypatch, recorder)
        backend = OpenAICompatibleBackend(config=_backend(_provider(KEYLESS_API_KEY)))

        backend.chat([{"role": "user", "content": "hi"}], model="m")

        assert recorder.last_has_auth() is False

    def test_real_key_keeps_bearer_header(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _Recorder()
        _patch_real_clients(monkeypatch, recorder)
        backend = OpenAICompatibleBackend(config=_backend(_provider("sk-real")))

        backend.chat([{"role": "user", "content": "hi"}], model="m")

        assert recorder.requests[-1].headers["authorization"] == "Bearer sk-real"

    def test_empty_key_embed_omits_authorization(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _Recorder()
        _patch_real_clients(monkeypatch, recorder)
        backend = OpenAICompatibleBackend(config=_backend(_provider("")))

        vectors = backend.embed_texts(["a"], model="embed")

        assert vectors == [[0.1, 0.2]]
        assert recorder.last_has_auth() is False

    @pytest.mark.asyncio
    async def test_empty_key_achat_omits_authorization(self, monkeypatch: pytest.MonkeyPatch) -> None:
        recorder = _Recorder()
        _patch_real_clients(monkeypatch, recorder)
        backend = OpenAICompatibleBackend(config=_backend(_provider("")))

        result = await backend.achat([{"role": "user", "content": "hi"}], model="m")

        assert result.content == "ok"
        assert recorder.last_has_auth() is False


class TestKeylessClientConstruction:
    """不 mock ``_build_sync_client``：直接验证空 Key 不再触发 ``Missing credentials``。"""

    def test_build_sync_client_accepts_empty_key(self) -> None:
        backend = OpenAICompatibleBackend(config=_backend(_provider("")))

        client = backend._build_sync_client(api_key="", base_url="http://127.0.0.1:11434/v1", timeout_seconds=30)

        assert client.api_key == KEYLESS_API_KEY
        backend.close_clients()

    def test_keyless_request_kwargs_only_for_placeholder(self) -> None:
        assert "extra_headers" in OpenAICompatibleBackend._keyless_request_kwargs("")
        assert "extra_headers" in OpenAICompatibleBackend._keyless_request_kwargs(KEYLESS_API_KEY)
        assert OpenAICompatibleBackend._keyless_request_kwargs("sk-real") == {}
