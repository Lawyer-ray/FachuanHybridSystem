"""外部 MCP 数据源注册表：读取口径的降级契约 + jufa种子数据。

## 为什么「读库失败不抛」值得钉死

``list_sources`` / ``get_source`` 的读者是共享 MCP 进程：库没迁移（表不存在）或连接不通
时若抛出去，进程起不来 = 全所 AI 停摆。降级成「没有数据源」只是能力缩水，所以这里用
``DatabaseError`` / ``ProgrammingError`` 桩把「返回空、不抛」这条契约钉住。

## 为什么断言迁移后的 12 条

种子是数据迁移，不是代码常量：``0003`` 写错一个 name、少写一条，单测里看不出来，
生产上表现为「admin 里少一个源、工具面少一组工具」。所以直接查库断言 name 集合与
共用列。

所有读库断言都显式带 ``refresh=True``：意思是「要当前库状态」，不吃任何进程内缓存。
（服务自身在 pytest 里也绕过缓存，见 ``mcp_sources._in_pytest``；两处都写上是为了
将来去掉任何一条防线时，这些用例仍然读得到真数据。）
"""

from __future__ import annotations

from typing import Any

import pytest
from django.db import DatabaseError, ProgrammingError

from apps.enterprise_data.models import McpSource
from apps.enterprise_data.services import mcp_sources
from apps.enterprise_data.services.mcp_sources import (
    McpSourceSpec,
    get_source,
    list_sources,
    resolve_tool_name,
    source_api_key,
    source_ready,
)

#: 0003 应灌入的 12 个jufa源。
_EXPECTED_JUFA_NAMES = frozenset(
    {
        "jufa-case",
        "jufa-law",
        "jufa-jcws",
        "jufa-contract",
        "jufa-tender",
        "jufa-company",
        "jufa-trademark",
        "jufa-dishonest",
        "jufa-patent",
        "jufa-auction",
        "jufa-court",
        "jufa-penalty",
    }
)


class _FailingManager:
    """``McpSource.objects`` 的替身：任何查询都按「库不可连 / 表不存在」抛。"""

    def __init__(self, error: BaseException) -> None:
        self._error = error

    def all(self) -> Any:
        raise self._error


class _FailingModel:
    """``McpSource`` 的替身。

    替的是**服务模块里的名字**而不是真模型上的 ``objects``：``Model.objects`` 是
    ``ManagerDescriptor``，派下去再恢复会把裸 Manager 实例钉在类上。
    """

    def __init__(self, error: BaseException) -> None:
        self.objects = _FailingManager(error)


class _ExplodingConfigService:
    """SystemConfigService 替身：被调用即失败——用来证明「不需要 key 的源」不去读配置。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("不需要 key 的数据源不该读系统配置")


def _config_service_class(values: dict[str, str] | None = None, error: BaseException | None = None) -> type:
    """造一个 SystemConfigService 替身类：按 key 返值，或按给定异常抛。"""

    class _ConfigService:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._values = values or {}

        def get_value(self, key: str, default: str = "") -> str:
            if error is not None:
                raise error
            return self._values.get(key, default)

    return _ConfigService


def _spec(**overrides: Any) -> McpSourceSpec:
    fields: dict[str, Any] = {
        "name": "jufa-case",
        "display_name": "聚法·案例检索",  # privacy-allow 公开数据供应商（非当事人/客户）
        "family": "jufa",
        "endpoint_url": "https://example.invalid/mcp/case",
        "transport": "streamable_http",
        "api_key_config_key": "JUFA_MCP_API_KEY",  # pragma: allowlist secret —— 配置键名，不是密钥本身
        "tool_prefix": "jufa_case",
        "enabled": True,
        "risk_level": "low",
        "timeout_seconds": 60,
        "page_size_cap": 5,
        "tool_allowlist": (),
        "description": "",
    }
    fields.update(overrides)
    return McpSourceSpec(**fields)


@pytest.mark.parametrize(
    "error",
    [
        DatabaseError("库不可连"),
        ProgrammingError('relation "enterprise_data_mcpsource" does not exist'),
    ],
)
def test_list_sources_and_get_source_degrade_to_empty_when_db_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    """读库失败 -> ``[]`` / ``None``，只 warning 不抛（MCP 进程起不来是全所停摆）。"""
    monkeypatch.setattr(mcp_sources, "McpSource", _FailingModel(error))

    assert list_sources(refresh=True) == []
    assert list_sources(only_enabled=False, refresh=True) == []
    assert get_source("jufa-case", refresh=True) is None


def test_source_api_key_returns_empty_string_when_source_needs_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """``api_key_config_key`` 为空 = 这个源不需要 key，空串直出、不碰系统配置。"""
    monkeypatch.setattr(mcp_sources, "SystemConfigService", _ExplodingConfigService)

    assert source_api_key(_spec(api_key_config_key="")) == ""


def test_source_api_key_degrades_to_empty_when_config_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    """读配置失败按「没有 key」处理：缺 key 只该让这个源不可用，不该弄死调用方。"""
    monkeypatch.setattr(
        mcp_sources,
        "SystemConfigService",
        _config_service_class(error=DatabaseError("库不可连")),
    )

    assert source_api_key(_spec()) == ""


@pytest.mark.parametrize(
    ("spec_overrides", "configured_values", "expected"),
    [
        # 关着就是不能用，哪怕 key 已配好
        ({"enabled": False}, {"JUFA_MCP_API_KEY": "k"}, False),  # pragma: allowlist secret
        # 不需要 key 的源：开着就能用
        ({"enabled": True, "api_key_config_key": ""}, {}, True),
        # 需要 key 但没配
        ({"enabled": True}, {}, False),
        # key 配好（含前后空白）就绪
        ({"enabled": True}, {"JUFA_MCP_API_KEY": "  k  "}, True),  # pragma: allowlist secret
    ],
)
def test_source_ready(
    monkeypatch: pytest.MonkeyPatch,
    spec_overrides: dict[str, Any],
    configured_values: dict[str, str],
    expected: bool,
) -> None:
    """``source_ready`` 四个分支：未启用 / 无需 key / 需 key 但缺 / 需 key 且已配。"""
    monkeypatch.setattr(mcp_sources, "SystemConfigService", _config_service_class(configured_values))

    assert source_ready(_spec(**spec_overrides)) is expected


def test_resolve_tool_name_prepends_prefix() -> None:
    """有前缀：``<前缀>__<远端工具名>``，给平铺的 MCP 工具名排重。"""
    assert resolve_tool_name(_spec(tool_prefix="jufa_case"), "search") == "jufa_case__search"


def test_resolve_tool_name_keeps_remote_name_when_prefix_empty() -> None:
    """无前缀：工具名与远端逐字一致。"""
    assert resolve_tool_name(_spec(tool_prefix=""), "search") == "search"
    assert resolve_tool_name(_spec(tool_prefix="   "), "search") == "search"


@pytest.mark.django_db
def test_tool_allowlist_is_converted_to_tuple() -> None:
    """JSONField 里的 list 出参一律是 tuple（快照不可变，调用方也没法原地改库）。"""
    McpSource.objects.create(
        name="unit-allowlist",
        display_name="单测用源",
        family="jufa",
        endpoint_url="https://example.invalid/mcp/unit",
        tool_allowlist=["unit__search", "unit__detail"],
    )

    spec = get_source("unit-allowlist", refresh=True)

    assert spec is not None
    assert spec.tool_allowlist == ("unit__search", "unit__detail")


def _seed_jufa_rows() -> None:
    """按 0003 的 forward 现场灌一次种子，并先清空表，避免依赖「迁移灌的行还在」。

    为什么不能直接断言「迁移已经在库里灌好」：pytest-django 的 ``transactional_db``
    用例收尾会 flush 整个库，数据迁移写的行连同表一起被清空（``--reuse-db`` 时还会
    跨运行残留「表是空的」这个状态）。用例自带数据后，断言只依赖本用例自己灌的 12 条。
    """
    import importlib

    from django.apps import apps as django_apps

    McpSource.objects.all().delete()
    migration = importlib.import_module("apps.enterprise_data.migrations.0003_seed_jufa_mcp_sources")
    migration.seed_jufa_sources(django_apps, None)


@pytest.mark.django_db
def test_seed_migration_creates_twelve_jufa_sources() -> None:
    """0003 灌入 12 条jufa源，共用列按契约（全关 / streamable_http / 同一把 key 键名）。"""
    _seed_jufa_rows()
    rows = list(McpSource.objects.all())

    assert {row.name for row in rows} == set(_EXPECTED_JUFA_NAMES)
    assert McpSource.objects.count() == 12
    assert {row.family for row in rows} == {"jufa"}
    assert {row.transport for row in rows} == {"streamable_http"}
    assert {row.api_key_config_key for row in rows} == {"JUFA_MCP_API_KEY"}  # pragma: allowlist secret
    assert {row.enabled for row in rows} == {False}
    assert {row.risk_level for row in rows} == {"low"}
    assert {(row.timeout_seconds, row.page_size_cap) for row in rows} == {(60, 5)}
    assert {tuple(row.tool_allowlist) for row in rows} == {()}
    assert all(row.tool_prefix for row in rows)


@pytest.mark.django_db
def test_list_sources_hides_disabled_but_get_source_still_finds_them() -> None:
    """种子默认全关：``list_sources()`` 为空，而 ``get_source`` 仍能按 name 找到它。"""
    _seed_jufa_rows()
    assert list_sources(refresh=True) == []

    spec = get_source("jufa-case", refresh=True)

    assert spec is not None
    assert spec.enabled is False
    assert spec.tool_prefix == "jufa_case"
