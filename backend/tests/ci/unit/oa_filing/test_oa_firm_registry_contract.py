"""契约测试：oa_firm_registry 与 base_firm_adapter 协议面。

钉住多律所 OA 隔离的机械约束（不连库）：
- ``_ADAPTERS`` 非空；每个 value 的 dotted path 必须位于
  ``apps.oa_filing.services.oa_scripts.<slug>.`` 且 ``<slug>`` 在 ``oa_scripts/`` 下真实存在；
- ``oa_scripts/`` 下每个真实子包目录都必须有注册条目（防复制了目录忘了注册）；
- ``SUPPORTED_SITES == list(_ADAPTERS)``；未知站点抛 ``ValueError``；
- 每个注册站点经 ``create_adapter`` 构造的实例对 ``base_firm_adapter`` 全部
  ``@runtime_checkable Protocol`` 为 ``isinstance`` 真（当前 10 个）；
- 协议方法完整性：``JTNAdapter`` 的公开方法中不在任何 Protocol 里的只能用
  ``UNPROTOCOLED_ALLOWLIST`` 冻结（只减不增）。
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from apps.oa_filing.services import base_firm_adapter as base_adapter_mod
from apps.oa_filing.services.oa_firm_registry import _ADAPTERS, SUPPORTED_SITES, create_adapter, get_adapter_class

_BACKEND_ROOT = Path(__file__).resolve().parents[4]
_OA_SCRIPTS_DIR = _BACKEND_ROOT / "apps" / "oa_filing" / "services" / "oa_scripts"
_SCRIPTS_MODULE_PREFIX = "apps.oa_filing.services.oa_scripts"

#: base_firm_adapter 里必须保持的 runtime_checkable Protocol 集合（当前 10 个）。
#: 新增/删除 Protocol 时同步更新这里，确保下面的实例符合性测试覆盖到全部协议。
EXPECTED_PROTOCOLS: tuple[str, ...] = (
    "FilingAdapter",
    "StampAdapter",
    "ArchiveAdapter",
    "ConflictCheckAdapter",
    "ConflictQueryAdapter",
    "CaseImportAdapter",
    "CaseGuidLookupAdapter",
    "SessionRefreshAdapter",
    "SsoLoginAdapter",
    "ClientImportAdapter",
)

#: JTNAdapter 公开方法中尚未纳入任何 Protocol 的冻结清单（只减不增）。
#: P4 已把 search_case_candidates_by_name 纳入 CaseGuidLookupAdapter；只剩
#: fetch_refreshed_oa_cookies 待后续（或让调度器不再直接依赖具体 adapter）。
UNPROTOCOLED_ALLOWLIST: frozenset[str] = frozenset(
    {
        "fetch_refreshed_oa_cookies",
    }
)


def _runtime_protocols() -> dict[str, type]:
    """收集 base_firm_adapter 中全部 ``@runtime_checkable`` Protocol。"""
    return {
        name: obj
        for name, obj in vars(base_adapter_mod).items()
        if inspect.isclass(obj) and getattr(obj, "_is_runtime_protocol", False)
    }


def _firm_package_slugs() -> set[str]:
    """oa_scripts/ 下真实存在的所子包目录名（含 ``__init__.py`` 的目录）。"""
    return {
        d.name
        for d in _OA_SCRIPTS_DIR.iterdir()
        if d.is_dir() and d.name != "__pycache__" and (d / "__init__.py").is_file()
    }


def _protocol_method_names(protocols: dict[str, type]) -> set[str]:
    """所有 Protocol 声明的公开方法名合集。"""
    names: set[str] = set()
    for protocol in protocols.values():
        for name, value in vars(protocol).items():
            if not name.startswith("_") and callable(value):
                names.add(name)
    return names


def _jtn_public_method_names() -> set[str]:
    """JTNAdapter 自身定义的公开方法名（不含 ``_`` 开头与继承成员）。"""
    from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter

    return {name for name, value in vars(JTNAdapter).items() if not name.startswith("_") and inspect.isfunction(value)}


class TestRegistryStructure:
    def test_adapters_non_empty(self) -> None:
        assert _ADAPTERS, "oa_firm_registry._ADAPTERS 不能为空"
        assert all(isinstance(site, str) and site for site in _ADAPTERS), _ADAPTERS

    def test_every_adapter_path_points_into_real_firm_package(self) -> None:
        real_slugs = _firm_package_slugs()
        problems: list[str] = []
        for site, dotted in _ADAPTERS.items():
            parts = dotted.split(".")
            if len(parts) < 6 or ".".join(parts[:4]) != _SCRIPTS_MODULE_PREFIX:
                problems.append(f"{site!r} → {dotted!r} 不在 {_SCRIPTS_MODULE_PREFIX}.<slug>.* 下")
                continue
            slug = parts[4]
            if slug not in real_slugs:
                problems.append(f"{site!r} → {dotted!r} 的 slug {slug!r} 在 oa_scripts/ 下不存在")
        assert not problems, "注册表条目未指向真实所目录：\n" + "\n".join(problems)

    def test_every_real_firm_package_is_registered(self) -> None:
        registered_slugs = {dotted.split(".")[4] for dotted in _ADAPTERS.values() if len(dotted.split(".")) >= 6}
        real_slugs = _firm_package_slugs()
        missing = sorted(real_slugs - registered_slugs)
        assert not missing, f"oa_scripts/ 下这些所目录已存在但未在 _ADAPTERS 注册：{missing}"
        # 每个真实目录都必须有注册条目（反向多余目录同样不允许留孤儿）
        assert real_slugs <= registered_slugs

    def test_supported_sites_matches_adapters_order(self) -> None:
        assert list(_ADAPTERS) == SUPPORTED_SITES

    def test_unknown_site_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="不支持的 OA 系统"):
            get_adapter_class("不存在的律所")
        with pytest.raises(ValueError, match="不存在的律所"):
            create_adapter("不存在的律所", "dummy", "dummy")


class TestProtocolConformance:
    def test_protocol_inventory_is_the_expected_ten(self) -> None:
        protocols = _runtime_protocols()
        assert set(protocols) == set(EXPECTED_PROTOCOLS), (
            f"base_firm_adapter 的 runtime_checkable Protocol 集合变了：{sorted(protocols)}；"
            "请同步更新 EXPECTED_PROTOCOLS 并确认每个 adapter 满足新协议"
        )
        assert len(protocols) == 10

    def test_every_registered_site_adapter_satisfies_all_protocols(self) -> None:
        protocols = _runtime_protocols()
        assert set(protocols) == set(EXPECTED_PROTOCOLS)
        for site in _ADAPTERS:
            adapter = create_adapter(site, "dummy", "dummy")
            for proto_name in EXPECTED_PROTOCOLS:
                protocol = protocols[proto_name]
                assert isinstance(adapter, protocol), f"站点 {site!r} 的 adapter 未满足 {proto_name}"

    def test_no_unprotocoled_public_methods_beyond_allowlist(self) -> None:
        protocols = _runtime_protocols()
        protocol_methods = _protocol_method_names(protocols)
        public_methods = _jtn_public_method_names()
        unproto = public_methods - protocol_methods

        added = sorted(unproto - UNPROTOCOLED_ALLOWLIST)
        assert not added, (
            f"JTNAdapter 新增了不在任何 Protocol 里的公开方法：{added}；"
            "请纳入 base_firm_adapter 协议，或先与 owner 说明并登记 allowlist"
        )
        resolved = sorted(UNPROTOCOLED_ALLOWLIST - unproto)
        assert not resolved, (
            f"UNPROTOCOLED_ALLOWLIST 里的方法已纳入协议或已删除：{resolved}；请从 allowlist 中删掉（只减不增）"
        )


def test_allowlist_documents_expected_one_method() -> None:
    """冻结清单只包含当前实测的 1 个未覆盖方法（防止名字拼错导致 allowlist 失效）。"""
    expected = frozenset({"fetch_refreshed_oa_cookies"})
    assert expected == UNPROTOCOLED_ALLOWLIST
    assert len(UNPROTOCOLED_ALLOWLIST) == 1
