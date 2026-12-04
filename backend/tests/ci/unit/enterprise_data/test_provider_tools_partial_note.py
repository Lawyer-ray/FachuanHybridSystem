"""降级过的工具面必须在 provider 描述里留痕，不能显示成「全部正常」。

## 背景（2026-12-04 真实事故）

企查查有 6 个独立 MCP Server。当天 `qichacha_history` 回 MCP 错误
「当前用户未授权使用历史信息服务」，而 `QichachaMcpProvider.list_tools()` 当时不容错，
一个子服务越权就把整份工具面清成 `[]` —— 界面上是「企查查没有任何能力」，其实
search / prefill 走 `qichacha_company` 一直是好的。

修法是**部分降级**：一个 Server 活着就返回它的工具面。但降级**不等于正常** ——
如果 `_resolve_provider_tools` 依旧返回空 note，界面上就是 5/6 个服务在跑却一片绿，
正是 `docs/harness/pitfalls.md` §0.2-1「假成功比失败更贵」。

本测试锁住这条：provider 报出 `last_tool_probe_warnings` 时，note 必须带上原因。
"""

from __future__ import annotations

from unittest.mock import MagicMock

from apps.enterprise_data.services.enterprise_data_service import EnterpriseDataService


def _make_service(provider: MagicMock) -> EnterpriseDataService:
    registry = MagicMock()
    registry.get_provider.return_value = provider
    registry.get_cache_ttl_seconds.return_value = 300
    return EnterpriseDataService(registry=registry, metrics_service=MagicMock())


def _make_provider(**attrs: object) -> MagicMock:
    provider = MagicMock()
    provider.list_tools.return_value = ["search_companies", "get_company_profile"]
    for key, value in attrs.items():
        setattr(provider, key, value)
    return provider


class TestPartialToolProbeNote:
    def test_partial_failure_is_surfaced_in_note(self) -> None:
        provider = _make_provider(
            last_tool_probe_warnings=("history: MCPError: 当前用户未授权使用历史信息服务",),
        )
        service = _make_service(provider)

        tools, note = service._resolve_provider_tools("qichacha")

        assert tools == ["search_companies", "get_company_profile"], "降级后仍要给出活着的子服务的工具"
        assert "部分子服务不可用" in note
        assert "history" in note
        assert "当前用户未授权使用历史信息服务" in note

    def test_multiple_failures_are_all_listed(self) -> None:
        provider = _make_provider(
            last_tool_probe_warnings=("history: MCPError: 未授权", "court: ConnectError: All connection attempts failed"),
        )
        service = _make_service(provider)

        _tools, note = service._resolve_provider_tools("qichacha")

        assert "history" in note and "court" in note

    def test_all_healthy_keeps_note_empty(self) -> None:
        provider = _make_provider(last_tool_probe_warnings=())
        service = _make_service(provider)

        tools, note = service._resolve_provider_tools("qichacha")

        assert tools == ["search_companies", "get_company_profile"]
        assert note == ""

    def test_provider_without_the_property_keeps_note_empty(self) -> None:
        """天眼查（单 Server）没有这个属性：不许因此炸或乱写 note。"""
        provider = MagicMock(spec=["list_tools"])
        provider.list_tools.return_value = ["search_companies"]
        service = _make_service(provider)

        tools, note = service._resolve_provider_tools("tianyancha")

        assert tools == ["search_companies"]
        assert note == ""

    def test_total_failure_still_reports_probe_failure(self) -> None:
        """全挂走的是另一条路（provider 抛异常）→ 旧的「工具探测失败」口径不变。"""
        provider = MagicMock()
        provider.list_tools.side_effect = RuntimeError("qichacha_history 调用异常")
        service = _make_service(provider)

        tools, note = service._resolve_provider_tools("qichacha")

        assert tools == []
        assert note.startswith("工具探测失败:")
        assert "qichacha_history 调用异常" in note
