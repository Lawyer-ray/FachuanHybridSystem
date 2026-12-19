"""本机/内网免鉴权平台在 Agent 通道上的放行与占位 Key。

守三处（之前都会因为「api_keys 为空」直接判不可用，Ollama 接不上）：

1. ``gateway_cache.resolve_gateway_target``：本地/私网 URL 无 Key → 返回占位 Key 目标；
   公网 URL 无 Key → 仍返回 ``None``（漏填 Key 必须报不可用）；
2. ``pi.model_config.build_models_json``：本地 URL 无 Key → 渲染 ``models.json`` 用占位 apiKey；
3. ``dsh_config.build_config``：本地 URL 无 Key → 启动配置用占位 apiKey。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends import dsh_config, gateway_cache
from apps.agent.backends.dsh_config import DSH_HOME_ENV
from apps.agent.backends.gateway_cache import GatewaySettings, resolve_gateway_target
from apps.agent.pi import model_config
from apps.core.llm.provider_endpoint import KEYLESS_API_KEY


def _settings(**overrides: Any) -> GatewaySettings:
    base: dict[str, Any] = {
        "name": "本地 ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_keys": (),
        "models": ("qwen3",),
        "default_model": "qwen3",
    }
    base.update(overrides)
    return GatewaySettings(**base)


def _provider(**overrides: Any) -> Any:
    class _P:
        name = "本地 ollama"
        base_url = "http://127.0.0.1:11434/v1"
        api_keys = ""
        default_model = "qwen3"
        extra_models = ""
        enable_thinking = False
        vision_model = ""

        def parsed_models(self) -> list[str]:
            return []

        def supports_thinking(self, model: str = "") -> bool:
            return "kimi" in (model or self.default_model).lower()

    p = _P()
    for key, value in overrides.items():
        setattr(p, key, value)
    return p


class TestGatewayTargetKeyless:
    def test_local_url_without_keys_yields_placeholder_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "")
        target = resolve_gateway_target(_settings(), "qwen3")
        assert target is not None
        assert target.base_url == "http://127.0.0.1:11434/v1"
        assert target.api_key == KEYLESS_API_KEY
        assert target.model == "qwen3"

    def test_private_lan_url_without_keys_yields_placeholder_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "")
        target = resolve_gateway_target(_settings(base_url="http://192.168.1.20:8000/v1"), None)
        assert target is not None
        assert target.api_key == KEYLESS_API_KEY

    def test_public_url_without_keys_stays_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "")
        assert resolve_gateway_target(_settings(base_url="https://api.example.com/v1"), None) is None

    def test_local_url_with_real_key_keeps_real_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "")
        target = resolve_gateway_target(_settings(api_keys=("sk-local",)), None)  # pragma: allowlist secret
        assert target is not None
        assert target.api_key == "sk-local"  # pragma: allowlist secret

    def test_broker_mode_still_uses_broker_token_even_keyless(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "http://127.0.0.1:8012/v1")
        monkeypatch.setenv("FACHUAN_KEY_BROKER_TOKEN", "broker-token-for-test")  # pragma: allowlist secret
        from apps.core.llm import broker_health

        broker_health.reset_health_state()
        target = resolve_gateway_target(_settings(), None)
        assert target is not None
        assert target.via_broker is True
        assert target.api_key == "broker-token-for-test"  # pragma: allowlist secret
        broker_health.reset_health_state()


class TestPiModelsJsonKeyless:
    def test_local_provider_without_keys_renders_placeholder(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(model_config.GATEWAY_URL_ENV, "")
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider())
        payload = model_config.build_models_json("qwen3")

        assert payload is not None
        fachuan = payload["providers"]["fachuan"]
        assert fachuan["baseUrl"] == "http://127.0.0.1:11434/v1"
        assert fachuan["apiKey"] == KEYLESS_API_KEY
        assert [entry["id"] for entry in fachuan["models"]] == ["qwen3"]

    def test_public_provider_without_keys_still_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(model_config.GATEWAY_URL_ENV, "")
        monkeypatch.setattr(
            model_config, "_load_provider", lambda hint="": _provider(base_url="https://api.example.com/v1")
        )
        assert model_config.build_models_json("qwen3") is None

    def test_local_provider_with_real_key_uses_real_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(model_config.GATEWAY_URL_ENV, "")
        monkeypatch.setattr(
            model_config, "_load_provider", lambda hint="": _provider(api_keys="sk-local")
        )  # pragma: allowlist secret
        payload = model_config.build_models_json("qwen3")

        assert payload is not None
        assert payload["providers"]["fachuan"]["apiKey"] == "sk-local"  # pragma: allowlist secret

    def test_write_models_json_writes_placeholder_file(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        monkeypatch.setenv(model_config.GATEWAY_URL_ENV, "")
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider())
        path = model_config.write_models_json(tmp_path, model_hint="qwen3")

        assert path is not None
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["providers"]["fachuan"]["apiKey"] == KEYLESS_API_KEY


class TestDshConfigKeyless:
    def test_local_provider_without_keys_builds_config_with_placeholder(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        monkeypatch.setenv(DSH_HOME_ENV, str(tmp_path))
        monkeypatch.setenv("FACHUAN_DSH_AUTO_PROFILE", "0")
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "")
        config = dsh_config.build_config(user_id=1, provider=_provider(api_keys=""))

        assert config is not None
        assert config.base_url == "http://127.0.0.1:11434/v1"
        assert config.api_key == KEYLESS_API_KEY
        assert config.model == "qwen3"

    def test_public_provider_without_keys_returns_none(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        monkeypatch.setenv(DSH_HOME_ENV, str(tmp_path))
        monkeypatch.setenv("FACHUAN_DSH_AUTO_PROFILE", "0")
        assert dsh_config.build_config(user_id=1, provider=_provider(base_url="https://api.example.com/v1")) is None

    def test_local_provider_with_real_key_uses_real_key(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        monkeypatch.setenv(DSH_HOME_ENV, str(tmp_path))
        monkeypatch.setenv("FACHUAN_DSH_AUTO_PROFILE", "0")
        monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", "")
        config = dsh_config.build_config(user_id=1, provider=_provider(api_keys="sk-local"))  # pragma: allowlist secret

        assert config is not None
        assert config.api_key == "sk-local"  # pragma: allowlist secret


class TestKeylessProxySuppression:
    """loopback 代理对占位 Key 不得注入 ``Authorization: Bearer``。"""

    @staticmethod
    def _recording_server() -> tuple[Any, Any, dict[str, str]]:
        """起一个只收一次请求的本机 HTTP 服务器，返回 (server, thread, captured_headers)。"""
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        captured: dict[str, str] = {}

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                self.rfile.read(length)
                captured.update({k.lower(): v for k, v in self.headers.items()})
                payload = json.dumps(
                    {
                        "id": "x",
                        "object": "chat.completion",
                        "created": 0,
                        "model": "m",
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
                        ],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                    }
                ).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: Any) -> None:
                return None

        server = HTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        return server, thread, captured

    @pytest.mark.asyncio
    async def test_antigravity_gateway_omits_authorization_for_placeholder(self) -> None:
        import httpx

        from apps.agent.backends.antigravity_gateway import LoopbackGateway

        server, thread, captured = self._recording_server()
        port = server.server_address[1]
        gateway = LoopbackGateway()
        try:
            lease = await gateway.register(base_url=f"http://127.0.0.1:{port}/v1", api_key=KEYLESS_API_KEY)
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.post(
                    f"{lease.base_url}/chat/completions",
                    json={"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                )
            thread.join(timeout=3)
            assert response.status_code == 200
            assert "authorization" not in captured
            gateway.unregister(lease.token)
        finally:
            await gateway.stop()
            server.server_close()

    def test_codex_gateway_omits_authorization_for_placeholder(self) -> None:
        import urllib.request

        from apps.agent.backends.codex_gateway import GatewayProxy

        server, thread, captured = self._recording_server()
        port = server.server_address[1]
        with GatewayProxy() as proxy:
            base_url = proxy.lease(base_url=f"http://127.0.0.1:{port}/v1", api_key=KEYLESS_API_KEY)
            request = urllib.request.Request(  # noqa: S310 - 测试固定本机地址
                f"{base_url}/responses",
                data=b'{"model":"m","input":"hi"}',
                headers={"content-type": "application/json"},
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=5) as response:
                assert response.status == 200
        thread.join(timeout=3)
        assert "authorization" not in captured
        server.server_close()
