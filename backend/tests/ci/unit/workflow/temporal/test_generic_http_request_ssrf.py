"""B-INJ-09 回归：工作流 http 步骤（``generic_http_request``）SSRF / 重定向 / 响应体上限。

钉住五条边界（共享 ``apps.core.utils.outbound_guard``）：
1. 内网 / 环回 / 元数据 / 非 80-443 端口 / userinfo URL 直接拒绝（不创建会话）；
2. ``allow_redirects=False`` 且 3xx 手动逐跳校验：302 到内网被拒，合法逐跳放行并保留方法语义；
3. 响应体超 1MB（Content-Length 预检或流式超限）中止并报非重试错误；
4. ``{{previous_step.*}}`` 不得作为 http 步骤 url（写入端校验 + 运行时 _build_step_args 双防线）；
5. 正常公网地址（mock DNS + mock 传输）通过且请求钉在已校验 IP 上（Host/SNI 保留原域名）。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from temporalio.exceptions import ApplicationError

from apps.core.exceptions import ValidationException
from apps.workflow.services import get_workflow_template_service
from apps.workflow.temporal import activities as act_mod
from apps.workflow.temporal.workflows import _build_step_args, http_url_has_previous_step_template

_PUBLIC = [(None, None, None, "", ("93.184.216.34", 0))]
_LOOPBACK = [(None, None, None, "", ("127.0.0.1", 0))]


def _fn(activity_fn: Any) -> Any:
    return activity_fn.fn if hasattr(activity_fn, "fn") else activity_fn


class _AsyncBody:
    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks

    def iter_chunked(self, _size: int):
        async def _gen():
            for chunk in self._chunks:
                yield chunk

        return _gen()


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        body: bytes = b"{}",
        headers: dict[str, str] | None = None,
        chunks: list[bytes] | None = None,
    ):
        self.status = status
        self.headers = headers or {"Content-Type": "application/json; charset=utf-8"}
        self.content = _AsyncBody(chunks if chunks is not None else [body])


class _FakeCM:
    def __init__(self, resp: _FakeResponse):
        self._resp = resp

    async def __aenter__(self) -> _FakeResponse:
        return self._resp

    async def __aexit__(self, *a: object) -> None:
        pass


class _FakeSession:
    """按顺序吐出预设响应，并记录每次 request(method, **kwargs)。"""

    def __init__(self, responses: list[_FakeResponse]):
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def request(self, method: str, **kwargs: Any) -> _FakeCM:
        self.calls.append((method, kwargs))
        return _FakeCM(self._responses.pop(0))

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *a: object) -> None:
        pass


def _fake_aiohttp(session: _FakeSession) -> MagicMock:
    mock_aiohttp = MagicMock()
    mock_aiohttp.ClientTimeout.return_value = object()
    mock_aiohttp.ClientSession.return_value = session
    return mock_aiohttp


def _patch_dns(infos):
    return patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos)


async def _run(method: str, url: str, *, session: _FakeSession, dns=_PUBLIC, headers: str = "", body: str = ""):
    mock_aiohttp = _fake_aiohttp(session)
    with (
        patch.dict("sys.modules", {"aiohttp": mock_aiohttp}),
        _patch_dns(dns),
    ):
        return await _fn(act_mod.generic_http_request)(method, url, headers=headers, body=body)


# ── SSRF 前置阻断 ───────────────────────────────────────────────────────────


class TestGenericHttpRequestBlockedTargets:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:8002/api/v1/x",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/internal",
            "http://192.168.1.1/",
            "http://[::1]/",
            "https://example.com:8443/api",
            "http://example.com:22/",
            "http://user:pass@example.com/",  # pragma: allowlist secret
            "ftp://example.com/x",
            "file:///etc/passwd",
        ],
    )
    async def test_internal_and_unsafe_targets_rejected_without_session(self, url: str) -> None:
        session = _FakeSession([])
        with pytest.raises(ApplicationError, match="出站安全策略拒绝") as caught:
            await _run("GET", url, session=session)
        assert caught.value.non_retryable is True
        assert session.calls == []

    @pytest.mark.asyncio
    async def test_domain_resolving_to_loopback_rejected(self) -> None:
        session = _FakeSession([])
        with pytest.raises(ApplicationError, match="出站安全策略拒绝"):
            await _run("GET", "https://rebind.example.com/api", session=session, dns=_LOOPBACK)
        assert session.calls == []

    @pytest.mark.asyncio
    async def test_domain_with_mixed_dns_rejected(self) -> None:
        mixed = [
            (None, None, None, "", ("93.184.216.34", 0)),
            (None, None, None, "", ("10.0.0.8", 0)),
        ]
        session = _FakeSession([])
        with pytest.raises(ApplicationError, match="出站安全策略拒绝"):
            await _run("GET", "https://mixed.example.com/api", session=session, dns=mixed)
        assert session.calls == []


# ── 公网正常路径 ─────────────────────────────────────────────────────────────


class TestGenericHttpRequestPublicPath:
    @pytest.mark.asyncio
    async def test_public_json_request_pins_ip_and_keeps_host_sni(self) -> None:
        session = _FakeSession([_FakeResponse(body=b'{"ok": true}')])
        result = await _run("GET", "https://api.example.com/v1/x?q=1", session=session)
        assert result == {"status_code": 200, "data": {"ok": True}}
        method, kwargs = session.calls[0]
        assert method == "GET"
        assert kwargs["url"] == "https://93.184.216.34:443/v1/x?q=1"
        assert kwargs["headers"]["Host"] == "api.example.com"
        assert kwargs["server_hostname"] == "api.example.com"
        assert kwargs["allow_redirects"] is False
        assert "timeout" in kwargs

    @pytest.mark.asyncio
    async def test_caller_host_header_cannot_override_pinned_host(self) -> None:
        session = _FakeSession([_FakeResponse(body=b"{}")])
        await _run("GET", "https://api.example.com/x", session=session, headers='{"Host": "evil.example"}')
        _, kwargs = session.calls[0]
        assert kwargs["headers"]["Host"] == "api.example.com"

    @pytest.mark.asyncio
    async def test_non_json_text_response_decoded_with_charset(self) -> None:
        session = _FakeSession(
            [_FakeResponse(body="<html>好</html>".encode("gbk"), headers={"Content-Type": "text/html; charset=gbk"})]
        )
        result = await _run("GET", "https://example.com/page", session=session)
        assert result["status_code"] == 200
        assert result["data"] == "<html>好</html>"

    @pytest.mark.asyncio
    async def test_post_body_and_headers_forwarded(self) -> None:
        session = _FakeSession([_FakeResponse(body=b'{"id": 1}')])
        result = await _run(
            "POST",
            "https://api.example.com/items",
            session=session,
            headers='{"X-Trace": "t1"}',
            body='{"name": "x"}',
        )
        assert result["status_code"] == 200
        _, kwargs = session.calls[0]
        assert kwargs["headers"]["X-Trace"] == "t1"
        assert kwargs["json"] == {"name": "x"}

    @pytest.mark.asyncio
    async def test_explicit_443_still_matches_default_port(self) -> None:
        session = _FakeSession([_FakeResponse(body=b"{}")])
        await _run("GET", "https://api.example.com:443/x", session=session)
        _, kwargs = session.calls[0]
        assert kwargs["url"] == "https://93.184.216.34:443/x"
        assert kwargs["headers"]["Host"] == "api.example.com"

    @pytest.mark.asyncio
    async def test_http_80_public_allowed(self) -> None:
        session = _FakeSession([_FakeResponse(body=b"ok", headers={"Content-Type": "text/plain"})])
        result = await _run("GET", "http://api.example.com/x", session=session)
        assert result["data"] == "ok"
        _, kwargs = session.calls[0]
        assert kwargs["url"] == "http://93.184.216.34:80/x"


# ── 重定向逐跳校验 ───────────────────────────────────────────────────────────


class TestGenericHttpRequestRedirects:
    @pytest.mark.asyncio
    async def test_redirect_to_internal_target_rejected(self) -> None:
        redirect = _FakeResponse(status=302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        session = _FakeSession([redirect])
        with pytest.raises(ApplicationError, match="重定向目标被出站安全策略拒绝") as caught:
            await _run("GET", "https://api.example.com/start", session=session)
        assert caught.value.non_retryable is True
        assert len(session.calls) == 1
        assert session.calls[0][1]["allow_redirects"] is False

    @pytest.mark.asyncio
    async def test_redirect_to_loopback_domain_rejected(self) -> None:
        redirect = _FakeResponse(status=302, headers={"Location": "http://rebind.example.com/x"})
        session = _FakeSession([redirect])

        def dns(host: str, *args: Any, **kwargs: Any):
            return _LOOPBACK if host == "rebind.example.com" else _PUBLIC

        mock_aiohttp = _fake_aiohttp(session)
        with (
            patch.dict("sys.modules", {"aiohttp": mock_aiohttp}),
            patch("apps.core.utils.outbound_guard.socket.getaddrinfo", side_effect=dns),
        ):
            with pytest.raises(ApplicationError, match="重定向目标被出站安全策略拒绝"):
                await _fn(act_mod.generic_http_request)("GET", "https://api.example.com/start")
        assert len(session.calls) == 1

    @pytest.mark.asyncio
    async def test_public_redirect_followed_with_hop_validation(self) -> None:
        redirect = _FakeResponse(status=302, headers={"Location": "https://other.example.com/final"})
        session = _FakeSession([redirect, _FakeResponse(body=b'{"done": true}')])
        result = await _run("GET", "https://api.example.com/start", session=session)
        assert result == {"status_code": 200, "data": {"done": True}}
        assert len(session.calls) == 2
        _, second = session.calls[1]
        assert second["url"] == "https://93.184.216.34:443/final"
        assert second["headers"]["Host"] == "other.example.com"

    @pytest.mark.asyncio
    async def test_relative_redirect_resolved_against_previous_url(self) -> None:
        redirect = _FakeResponse(status=307, headers={"Location": "/next"})
        session = _FakeSession([redirect, _FakeResponse(body=b"ok", headers={"Content-Type": "text/plain"})])
        await _run("GET", "https://api.example.com/v1/start", session=session)
        _, second = session.calls[1]
        assert second["url"] == "https://93.184.216.34:443/next"

    @pytest.mark.asyncio
    async def test_too_many_redirects_rejected(self) -> None:
        loop_responses = [
            _FakeResponse(status=302, headers={"Location": "https://api.example.com/loop"})
            for _ in range(act_mod.WORKFLOW_HTTP_MAX_REDIRECTS + 1)
        ]
        session = _FakeSession(loop_responses)
        with pytest.raises(ApplicationError, match="重定向超过") as caught:
            await _run("GET", "https://api.example.com/loop", session=session)
        assert caught.value.non_retryable is True
        assert len(session.calls) == act_mod.WORKFLOW_HTTP_MAX_REDIRECTS + 1

    @pytest.mark.asyncio
    async def test_redirect_without_location_rejected(self) -> None:
        session = _FakeSession([_FakeResponse(status=302, headers={})])
        with pytest.raises(ApplicationError, match="缺少 Location"):
            await _run("GET", "https://api.example.com/start", session=session)

    @pytest.mark.asyncio
    async def test_303_redirect_switches_post_to_get_without_body(self) -> None:
        redirect = _FakeResponse(status=303, headers={"Location": "https://api.example.com/result"})
        session = _FakeSession([redirect, _FakeResponse(body=b"ok", headers={"Content-Type": "text/plain"})])
        await _run("POST", "https://api.example.com/submit", session=session, body='{"a": 1}')
        assert session.calls[0][1]["json"] == {"a": 1}
        method, second = session.calls[1]
        assert method == "GET"
        assert "json" not in second


# ── 响应体上限 ───────────────────────────────────────────────────────────────


class TestGenericHttpRequestBodyLimit:
    @pytest.mark.asyncio
    async def test_oversized_stream_aborted(self) -> None:
        limit = act_mod.WORKFLOW_HTTP_MAX_RESPONSE_BYTES
        chunks = [b"a" * (limit // 2), b"b" * (limit // 2), b"c"]  # 刚好超过 limit
        session = _FakeSession([_FakeResponse(chunks=chunks)])
        with pytest.raises(ApplicationError, match="响应体超过上限") as caught:
            await _run("GET", "https://api.example.com/big", session=session)
        assert caught.value.non_retryable is True

    @pytest.mark.asyncio
    async def test_declared_content_length_over_limit_rejected_before_read(self) -> None:
        limit = act_mod.WORKFLOW_HTTP_MAX_RESPONSE_BYTES
        session = _FakeSession(
            [_FakeResponse(headers={"Content-Type": "application/json", "Content-Length": str(limit + 1)})]
        )
        with pytest.raises(ApplicationError, match="响应体超过上限"):
            await _run("GET", "https://api.example.com/big", session=session)

    @pytest.mark.asyncio
    async def test_exactly_at_limit_allowed(self) -> None:
        limit = act_mod.WORKFLOW_HTTP_MAX_RESPONSE_BYTES
        payload = b"x" * limit
        session = _FakeSession([_FakeResponse(chunks=[payload], headers={"Content-Type": "text/plain"})])
        result = await _run("GET", "https://api.example.com/exact", session=session)
        assert result["status_code"] == 200
        assert len(result["data"]) == limit

    @pytest.mark.asyncio
    async def test_invalid_headers_json_rejected(self) -> None:
        session = _FakeSession([])
        with pytest.raises(ApplicationError, match="headers 必须为 JSON 对象"):
            await _run("GET", "https://api.example.com/x", session=session, headers="[1, 2]")


# ── http 步骤 url 禁止 previous_step 模板 ────────────────────────────────────


class TestHttpStepUrlTemplateForbidden:
    @pytest.mark.parametrize(
        "url",
        [
            "{{previous_step.result}}",
            "https://{{previous_step.url}}/api",
            "https://api.example.com/{{ previous_step.path }}",
        ],
    )
    def test_build_step_args_rejects_previous_step_in_http_url(self, url: str) -> None:
        step = {"type": "http", "config": {"method": "GET", "url": url}}
        ctx = {"_last_output": {"url": "http://127.0.0.1", "result": "http://169.254.169.254"}}
        with pytest.raises(ApplicationError, match="previous_step") as caught:
            _build_step_args(step, ctx, case_id=1, run_id=2)
        assert caught.value.non_retryable is True

    def test_build_step_args_static_http_url_still_works(self) -> None:
        step = {"type": "http", "config": {"method": "GET", "url": "https://api.example.com/v1"}}
        assert _build_step_args(step, {}, case_id=1, run_id=2)[1] == "https://api.example.com/v1"

    def test_helper_matches_variants(self) -> None:
        assert http_url_has_previous_step_template("https://x/{{previous_step.a}}")
        assert http_url_has_previous_step_template("{{ previous_step.a }}")
        assert not http_url_has_previous_step_template("https://x/{{case_id}}")
        assert not http_url_has_previous_step_template("https://x/previous_step")

    def test_template_write_path_rejects_previous_step_url(self) -> None:
        svc = get_workflow_template_service()

        def _step(**kwargs: Any) -> Any:
            base = {"type": "activity", "mcp_tool": "", "config": {}}
            base.update(kwargs)
            from types import SimpleNamespace

            return SimpleNamespace(**base)

        user = MagicMock(is_superuser=True)
        with pytest.raises(ValidationException) as caught:
            svc.validate_steps_for_user(
                user, [_step(type="http", config={"url": "https://{{previous_step.result}}/x"})]
            )
        assert caught.value.code == "HTTP_URL_TEMPLATE_FORBIDDEN"

        # 静态公网地址与不带 previous_step 的模板变量继续放行
        svc.validate_steps_for_user(user, [_step(type="http", config={"url": "https://api.example.com/v1"})])
        svc.validate_steps_for_user(user, [_step(type="http", config={"url": "https://api.example.com/{{case_id}}"})])
