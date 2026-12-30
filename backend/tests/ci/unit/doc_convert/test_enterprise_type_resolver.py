"""企业类型解析器单测（mock EnterpriseDataService，无真实网络/数据）。"""

from __future__ import annotations

import json
from unittest.mock import patch

from apps.core.exceptions.base import BusinessException
from apps.doc_convert.services import enterprise_type_resolver as resolver_mod
from apps.doc_convert.services.enterprise_type_resolver import resolve_enterprise_type

_PATCH_TARGET = "apps.enterprise_data.services.EnterpriseDataService"


def _search_result(items: list[dict]) -> dict:
    return {"data": {"items": items, "total": len(items)}, "meta": {"provider": "qichacha"}}


class _FakeService:
    def __init__(self, search_items, profiles=None, search_exc=None, profile_exc=None):
        self.search_items = search_items
        self.profiles = profiles or {}
        self.search_exc = search_exc
        self.profile_exc = profile_exc
        self.calls: list[tuple] = []

    def search_companies(self, *, keyword, provider=None, include_raw=False):
        self.calls.append(("search", keyword, provider))
        if self.search_exc:
            raise self.search_exc
        return _search_result(self.search_items)

    def get_company_profile(self, *, company_id, provider=None, include_raw=False):
        self.calls.append(("profile", company_id, provider))
        if self.profile_exc:
            raise self.profile_exc
        return self.profiles.get(company_id, {"data": {}, "raw": None})


def _run(fake) -> str:
    resolver_mod._cache.clear()
    with patch(_PATCH_TARGET, return_value=fake):
        return resolve_enterprise_type("示例有限公司", "91440101MA59AAAA01")


class TestResolveEnterpriseType:
    def test_qichacha_json_string_raw(self):
        raw_payload = {
            "content": [{"text": json.dumps({"企业类型": "有限责任公司（自然人独资）"}, ensure_ascii=False)}]
        }
        fake = _FakeService(
            [{"company_id": "c1", "company_name": "示例有限公司"}],
            profiles={"c1": {"data": {"company_name": "示例有限公司"}, "raw": raw_payload}},
        )
        assert _run(fake) == "有限责任公司（自然人独资）"
        # 按名称搜，不是信用代码
        assert fake.calls[0] == ("search", "示例有限公司", None)

    def test_tianyancha_markdown_table_raw(self):
        markdown = (
            "| 项目 | 内容 |\n|---|---|\n| 企业类型 | 有限责任公司（港澳台投资、非独资） |\n| 法定代表人 | 张某 |"
        )
        fake = _FakeService(
            [{"company_id": "c2", "company_name": "示例有限公司"}],
            profiles={"c2": {"data": {}, "raw": {"content": [{"type": "text", "text": markdown}]}}},
        )
        assert _run(fake) == "有限责任公司（港澳台投资、非独资）"

    def test_data_field_wins_over_raw(self):
        fake = _FakeService(
            [{"company_id": "c3", "company_name": "示例有限公司"}],
            profiles={"c3": {"data": {"enterprise_type": "股份有限公司"}, "raw": None}},
        )
        assert _run(fake) == "股份有限公司"

    def test_default_provider_fails_falls_back_to_qichacha(self):
        class FallbackService:
            def __init__(self):
                self.providers = []

            def search_companies(self, *, keyword, provider=None, include_raw=False):
                self.providers.append(provider)
                if provider is None:
                    raise BusinessException(message="MCP_REMOTE_ERROR: tianyancha 上游拒绝")
                return _search_result([{"company_id": "c4", "company_name": "示例有限公司"}])

            def get_company_profile(self, *, company_id, provider=None, include_raw=False):
                self.providers.append(("profile", provider))
                return {"data": {"enterprise_type": "有限责任公司"}, "raw": None}

        svc = FallbackService()
        assert _run(svc) == "有限责任公司"
        assert svc.providers == [None, "qichacha", ("profile", "qichacha")]

    def test_all_providers_fail_returns_empty(self):
        fake = _FakeService([], search_exc=BusinessException(message="down"))
        assert _run(fake) == ""

    def test_profile_failure_returns_empty(self):
        fake = _FakeService(
            [{"company_id": "c5", "company_name": "示例有限公司"}],
            profile_exc=BusinessException(message="down"),
        )
        assert _run(fake) == ""

    def test_no_exact_match_returns_empty(self):
        fake = _FakeService([{"company_id": "c6", "company_name": "别的公司"}])
        assert _run(fake) == ""
