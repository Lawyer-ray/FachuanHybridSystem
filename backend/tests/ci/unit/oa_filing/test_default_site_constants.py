"""默认站点常量（多律所 OA P3）：DEFAULT_SITE_NAME 锁值 + 与注册表一致。

P3 把散落的站点名字面量收口到 ``oa_firm_registry.DEFAULT_SITE_NAME``，但**不改默认值**
（P6 slug 化之前仍是 ``"金诚同达OA"``）。这组断言把「值不变」钉死：若有人顺手把注册表
key 改成 slug，这里会立刻变红，提醒同步升级默认值口径与兼容测试。
"""

from __future__ import annotations

from apps.oa_filing.services.oa_firm_registry import _ADAPTERS, DEFAULT_SITE_NAME, SUPPORTED_SITES


def test_default_site_name_is_in_supported_sites() -> None:
    assert DEFAULT_SITE_NAME in SUPPORTED_SITES


def test_default_site_name_is_locked_before_p6_slug_migration() -> None:
    """P6 之前默认值字符串必须保持 ``"金诚同达OA"``（行为只增不改）。"""
    assert DEFAULT_SITE_NAME == "金诚同达OA"


def test_default_site_name_is_first_registry_key() -> None:
    """P6 slug 化前默认站点即注册表首个 key。"""
    assert next(iter(_ADAPTERS)) == DEFAULT_SITE_NAME
