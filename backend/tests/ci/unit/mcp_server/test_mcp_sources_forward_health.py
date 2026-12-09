"""转发层的「跳过」语义：冷却期内的外部源工具**不发请求**，直接回一句可读的话。

这条路径的价值全在「不发请求」上：额度用完 / key 失效时模型会反复调，每次一次
网络往返 + 一条同样的错；跳过让它在第一轮就知道换工具。
"""

from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache

from apps.core.exceptions import AuthenticationError, ExternalServiceError
from apps.enterprise_data.services import mcp_source_health
from apps.enterprise_data.services.mcp_sources import McpSourceSpec
from mcp_server.mcp_sources import forward as forward_module


def _spec(name: str = "jufa-case") -> McpSourceSpec:
    return McpSourceSpec(
        name=name,
        display_name="聚法·案例检索",  # privacy-allow 公开数据供应商（非当事人/客户）
        family="jufa",
        endpoint_url="https://example.invalid/mcp/case",
        transport="streamable_http",
        api_key_config_key="JUFA_MCP_API_KEY",  # pragma: allowlist secret
        tool_prefix="jufa_case",
        enabled=True,
        risk_level="low",
        timeout_seconds=60,
        page_size_cap=5,
        tool_allowlist=(),
        description="",
    )


class _FakeClient:
    """替身：记录是否真的被调用；按剧本抛异常。"""

    calls: list[dict[str, Any]] = []
    error: Exception | None = None

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs

    def call_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        type(self).calls.append({"tool": tool_name, "arguments": arguments})
        if type(self).error is not None:
            raise type(self).error
        return {"payload": {"ok": True, "items": []}}


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> None:
    cache.clear()
    _FakeClient.calls = []
    _FakeClient.error = None
    monkeypatch.setattr(forward_module, "McpToolClient", _FakeClient)
    monkeypatch.setattr(forward_module, "source_api_key", lambda spec: "k")


def test_cooled_down_source_skips_without_network() -> None:
    mcp_source_health.note_failure("jufa-case", kind="quota")

    with pytest.raises(ValueError) as excinfo:
        forward_module.forward_call(_spec(), "search_cases", {"keyword": "违约金"})

    assert "已跳过" in str(excinfo.value)
    assert "改用其它工具" in str(excinfo.value)
    # 关键断言：一次网络请求都没发
    assert _FakeClient.calls == []


def test_success_is_recorded_and_payload_returned() -> None:
    payload = forward_module.forward_call(_spec(), "search_cases", {"keyword": "违约金"})
    assert payload["ok"] is True
    assert mcp_source_health.cooldown_remaining("jufa-case") == 0


def test_auth_failure_opens_cooldown() -> None:
    _FakeClient.error = AuthenticationError(message="上游鉴权失败", code="MCP_AUTH_ERROR")

    with pytest.raises(AuthenticationError):
        forward_module.forward_call(_spec(), "search_cases", {"keyword": "违约金"})

    assert mcp_source_health.is_available("jufa-case") is False
    # 冷却生效后，下一次直接跳过
    with pytest.raises(ValueError):
        forward_module.forward_call(_spec(), "search_cases", {"keyword": "违约金"})
    assert len(_FakeClient.calls) == 1


def test_rate_limited_opens_quota_cooldown() -> None:
    _FakeClient.error = ExternalServiceError(message="HTTP 429", code="MCP_HTTP_ERROR", errors={"status_code": 429})

    with pytest.raises(ExternalServiceError):
        forward_module.forward_call(_spec(), "search_cases", {"keyword": "违约金"})

    assert mcp_source_health.is_available("jufa-case") is False


def test_page_size_is_capped_and_injected_only_when_accepted() -> None:
    forward_module.forward_call(_spec(), "search_cases", {"keyword": "x", "page_size": 20}, accepted_params={"keyword", "page_size"})
    assert _FakeClient.calls[-1]["arguments"]["page_size"] == 5

    forward_module.forward_call(_spec(), "get_case_detail", {"case_uuid": "abc"}, accepted_params={"case_uuid"})
    assert "page_size" not in _FakeClient.calls[-1]["arguments"]
