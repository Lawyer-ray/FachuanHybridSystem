"""loopback 网关日志不泄露路由 token（安全审计 C-22）。

``codex_gateway`` 的 ``BaseHTTPRequestHandler.log_message`` 原样打印 requestline
（``"POST /r/<token>/v1/responses HTTP/1.1"``）；``antigravity_gateway`` 的转发失败
warning 打印 ``token[:8]`` 前缀。两者都会把等价于临时凭据的路由 token 写进
``logs/api.log``。本文件钉住：

1. ``redact_route_token`` / ``safe_route_path`` 只保留固定 ``/r/`` 前缀，token 整段替换；
2. ``codex_gateway._Handler`` 的 ``log_message`` / ``log_request`` 输出不含 token；
3. ``antigravity_gateway.LoopbackGateway._handle`` 失败 warning 不含 token（含前缀）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends.gateway_log_redaction import REDACTED_TOKEN, redact_route_token, safe_route_path

#: 测试用随机 token（非真实凭据）。
_TOKEN = "route-token-should-never-appear-0123456789"


class TestRedactionHelpers:
    def test_redact_replaces_whole_token(self) -> None:
        out = redact_route_token(f"POST /r/{_TOKEN}/v1/responses HTTP/1.1")
        assert _TOKEN not in out
        assert f"/r/{REDACTED_TOKEN}/v1/responses" in out

    def test_redact_prefix_only_is_not_enough(self) -> None:
        """哪怕只有 token 前缀也不得留下：整个 token 段都替换。"""
        out = redact_route_token(f"/r/{_TOKEN[:8]}/v1/chat/completions")
        assert _TOKEN[:8] not in out
        assert f"/r/{REDACTED_TOKEN}/v1/chat/completions" in out

    def test_redact_is_idempotent(self) -> None:
        once = redact_route_token(f"/r/{_TOKEN}/v1/models")
        assert redact_route_token(once) == once

    def test_safe_route_path_drops_query(self) -> None:
        out = safe_route_path(f"/r/{_TOKEN}/v1/models?api_key=leak")
        assert _TOKEN not in out
        assert "api_key" not in out
        assert out == f"/r/{REDACTED_TOKEN}/v1/models"

    def test_non_route_text_untouched(self) -> None:
        text = "POST /v1/responses HTTP/1.1"
        assert redact_route_token(text) == text


class TestCodexGatewayLogging:
    def _handler(self) -> Any:
        from apps.agent.backends.codex_gateway import _Handler

        handler = _Handler.__new__(_Handler)
        handler.command = "POST"
        handler.path = f"/r/{_TOKEN}/v1/responses"
        return handler

    def test_log_message_redacts_token(self, caplog: pytest.LogCaptureFixture) -> None:
        handler = self._handler()
        with caplog.at_level(logging.DEBUG, logger="apps.agent.backends.codex_gateway"):
            handler.log_message('"%s" %s %s', f"POST /r/{_TOKEN}/v1/responses HTTP/1.1", "200", "-")
        assert _TOKEN not in caplog.text
        assert REDACTED_TOKEN in caplog.text

    def test_log_request_does_not_emit_raw_requestline(self, caplog: pytest.LogCaptureFixture) -> None:
        handler = self._handler()
        with caplog.at_level(logging.DEBUG, logger="apps.agent.backends.codex_gateway"):
            handler.log_request(200, 42)
        assert _TOKEN not in caplog.text
        assert "POST" in caplog.text
        assert f"/r/{REDACTED_TOKEN}/v1/responses" in caplog.text


class TestAntigravityGatewayLogging:
    def test_upstream_failure_warning_hides_token(self, caplog: pytest.LogCaptureFixture) -> None:
        from apps.agent.backends.antigravity_gateway import LoopbackGateway, _Route

        gateway = LoopbackGateway()
        gateway._routes[_TOKEN] = _Route(
            base_url="http://127.0.0.1:1/v1",
            api_key="sk-test-placeholder",  # pragma: allowlist secret
            extra_body={},
            created_at=time.monotonic(),
        )

        class _Request:
            method = "POST"
            url = SimpleNamespace(path=f"/r/{_TOKEN}/v1/chat/completions", query="")

            headers = {"content-type": "application/json", "accept": "*/*"}

            async def body(self) -> bytes:
                return b"{}"

        with caplog.at_level(logging.WARNING, logger="apps.agent.backends.antigravity_gateway"):
            response = asyncio.run(gateway._handle(_Request()))

        assert response.status_code == 502
        assert _TOKEN not in caplog.text
        assert _TOKEN[:8] not in caplog.text
        assert f"/r/{REDACTED_TOKEN}/v1/chat/completions" in caplog.text

    def test_source_never_logs_token_prefix(self) -> None:
        """防回流：gateway 源码不得再写 ``token[:`` 这类日志标识。"""
        from pathlib import Path

        gateway_path = (
            Path(__file__).resolve().parents[4]
            / "apps"
            / "agent"
            / "backends"
            / "antigravity_gateway.py"
        )
        source = gateway_path.read_text(encoding="utf-8")
        assert "token[:" not in source
