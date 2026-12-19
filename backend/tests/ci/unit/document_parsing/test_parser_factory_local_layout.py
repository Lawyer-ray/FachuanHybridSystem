"""auto 模式落到本机版面后端 ``layout`` 的开关（``DOCUMENT_PARSE_ALLOW_LOCAL_LAYOUT``）。

四条契约，顺序即优先级：

1. 开关关（默认）→ 没有云平台时**仍然**是 ``local``：默认行为一位都不许漂移；
2. 开关开 + 没有云平台 + 本机 docling 可用 → ``layout``；
3. 开关开 + 有云平台 → 仍按 priority 选云平台，本机版面不抢；
4. 开关开但本机跑不了 Docling（未安装）→ 安全回落 ``local``，不抛。

平台不再是前提：可用性只看 docling 装没装（macOS / Linux 同等对待），
所以下面只打桩 ``_docling_module_missing`` 一个探测点。

`SystemConfig` 与 provider 表只在打桩层出现：这几条是选路逻辑，不该为了读一个布尔去连库。
"""

import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from redis.exceptions import RedisError

from apps.core.services.system_config_service import SystemConfigService
from apps.document_parsing.services import parser_factory
from apps.document_parsing.services.backends import layout_backend
from apps.document_parsing.services.parser_factory import create_parser, resolve_auto_backend


def _provider(*, name: str, provider_type: str, priority: int, pk: int) -> SimpleNamespace:
    return SimpleNamespace(name=name, provider_type=provider_type, priority=priority, pk=pk)


def _resolve(
    *,
    providers: list[SimpleNamespace],
    switch_value: str | None,
    docling_installed: bool = True,
) -> str:
    """跑一次 ``resolve_auto_backend``，外部依赖全部打桩。

    Args:
        providers: ``ParseProviderService.get_providers()`` 的返回值（provider 表的替代）。
        switch_value: ``DOCUMENT_PARSE_ALLOW_LOCAL_LAYOUT`` 的值；``None`` 模拟读配置抛错
            （pytest-django 无库访问 / 库不可用），验证「读不到按关处理」。
        docling_installed: ``importlib.util.find_spec("docling")`` 的反面（唯一可用性判据）。
    """

    def _get_value(self: SystemConfigService, key: str, default: str = "") -> str:
        assert key == parser_factory.ALLOW_LOCAL_LAYOUT_KEY
        if switch_value is None:
            raise RuntimeError("Database access not allowed")
        return switch_value

    # 安装探测打桩在 layout_backend 上而不是 parser_factory 上：这样 ``_local_layout_available``
    # 本身仍被执行，被测的是「auto 用的是不是那套探测」，而不是「auto 会不会调一个桩」。
    with (
        patch.object(parser_factory.ParseProviderService, "get_providers", return_value=list(providers)),
        patch.object(SystemConfigService, "get_value", _get_value),
        patch.object(layout_backend, "_docling_module_missing", return_value=not docling_installed),
    ):
        return resolve_auto_backend()


class TestSwitchOffKeepsLocal:
    """默认行为防漂移：开关不参与时，无云平台就是 local。"""

    def test_no_provider_with_switch_off_returns_local(self) -> None:
        """开关 ``0`` + 无 provider 行：即便本机能跑 Docling 也不许自动开。"""
        assert _resolve(providers=[], switch_value="0") == "local"

    def test_no_provider_with_switch_absent_returns_local(self) -> None:
        """键没登记 / 值为空：``get_value`` 给默认值，空串同样按关处理。"""
        assert _resolve(providers=[], switch_value="") == "local"


class TestSwitchReadFailures:
    """读不到开关：按关处理，绝不把 ``create_parser("auto")`` 整条链带下去。"""

    def test_unreadable_switch_returns_local(self) -> None:
        """pytest-django 拒绝无库访问（``RuntimeError``）：无 provider 行 → local。"""
        assert _resolve(providers=[], switch_value=None) == "local"

    def test_cache_outage_returns_local(self) -> None:
        """缓存层断线时 ``get_value`` 抛的是 ``redis.exceptions.RedisError``（实测），
        既不是 ``OSError`` 也不是 ``RuntimeError``——这种也不许冒到调用方。"""
        with (
            patch.object(parser_factory.ParseProviderService, "get_providers", return_value=[]),
            patch.object(SystemConfigService, "get_value", side_effect=RedisError("redis 不可达")),
            patch.object(layout_backend, "_docling_module_missing", return_value=False),
        ):
            assert resolve_auto_backend() == "local"


class TestSwitchOnFallsToLayout:
    """开关开 + 无云平台 + 本机 docling 可用 → layout。"""

    @pytest.mark.parametrize("switch_value", ["1", "true", "TRUE", "yes", "on"])
    def test_no_provider_with_switch_on_returns_layout(self, switch_value: str) -> None:
        assert _resolve(providers=[], switch_value=switch_value) == "layout"

    def test_linux_with_docling_installed_returns_layout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Linux 不再是门槛：docling 装了就该能选到 layout。"""
        monkeypatch.setattr(sys, "platform", "linux")
        assert _resolve(providers=[], switch_value="1") == "layout"

    def test_create_parser_auto_returns_layout_backend(self) -> None:
        """端到端一小步：auto 选中 layout 时真的能造出 LayoutBackend（注册表键名对得上）。"""
        with (
            patch.object(parser_factory.ParseProviderService, "get_providers", return_value=[]),
            patch.object(parser_factory, "_allow_local_layout", return_value=True),
            patch.object(parser_factory, "_local_layout_available", return_value=True),
        ):
            assert type(create_parser("auto")).__name__ == "LayoutBackend"


class TestCloudPlatformStillWins:
    """有云平台时本机版面不抢：云平台按 priority 选，扫不扫得到 layout 行都不影响。"""

    def test_switch_on_with_mineru_row_keeps_mineru(self) -> None:
        providers = [_provider(name="MinerU", provider_type="mineru", priority=10, pk=1)]
        assert _resolve(providers=providers, switch_value="1") == "mineru"

    def test_switch_on_picks_cloud_platform_by_priority(self) -> None:
        providers = [
            _provider(name="M1", provider_type="mineru", priority=20, pk=1),
            _provider(name="T1", provider_type="textin", priority=5, pk=2),
        ]
        assert _resolve(providers=providers, switch_value="1") == "textin"

    def test_layout_provider_row_is_not_treated_as_cloud_platform(self) -> None:
        """``ProviderType`` 有了 layout 之后，provider 表里多一行 layout 不能绕过开关当云平台。"""
        providers = [
            _provider(name="本机版面", provider_type="layout", priority=1, pk=1),
            _provider(name="MinerU", provider_type="mineru", priority=10, pk=2),
        ]
        assert _resolve(providers=providers, switch_value="0") == "mineru"

    def test_only_layout_provider_row_with_switch_off_returns_local(self) -> None:
        providers = [_provider(name="本机版面", provider_type="layout", priority=1, pk=1)]
        assert _resolve(providers=providers, switch_value="0") == "local"


class TestLocalLayoutUnavailable:
    """开关开但本机跑不了 Docling：安全回落 local，绝不抛。"""

    @pytest.mark.parametrize("system_platform", ["darwin", "linux"], ids=["macOS", "Linux"])
    def test_switch_on_with_docling_missing_returns_local(
        self, monkeypatch: pytest.MonkeyPatch, system_platform: str
    ) -> None:
        """两个平台一样：docling 没装就回落 local，与平台无关。"""
        monkeypatch.setattr(sys, "platform", system_platform)
        assert _resolve(providers=[], switch_value="1", docling_installed=False) == "local"
