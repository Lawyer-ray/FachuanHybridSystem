"""企业信息批量补全（enrich-parties）单测：虚构数据 + mock provider。

覆盖：库内已有 Client 命中不调 provider（按信用代码 / 按名称）、未命中调用一次、
同名去重只调一次、自然人不查、无匹配/多候选不猜、provider 未配置降级、provider 异常降级 200、超上限。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from apps.client.models import Client
from apps.client.services.client_enterprise_prefill_service import (
    MAX_ENRICH_PARTIES,
    ClientEnterprisePrefillService,
    _normalize_party_name,
)
from apps.core.exceptions import ExternalServiceError, ValidationException
from tests.ci.unit.client.test_client_enterprise_enrich_parties_fakes import (
    fake_search_result,
    provider_with_missing_key,
)


class TestNormalizePartyName:
    def test_fullwidth_and_spaces(self) -> None:
        assert _normalize_party_name(" 某虚构公司（广东） ") == "某虚构公司(广东)"
        assert _normalize_party_name("某虚构公司(广东)") == "某虚构公司(广东)"

    def test_empty(self) -> None:
        assert _normalize_party_name("   ") == ""


def _viewer(*, is_admin: bool = True) -> MagicMock:
    """有 client.view_client 权限的用户；默认管理员（可看任意负责人档案）。"""
    user = MagicMock(is_authenticated=True, is_admin=is_admin, is_staff=False, is_superuser=is_admin, id=7)
    user.has_perm.side_effect = lambda perm: perm in ("client.view_client",)
    return user


@pytest.mark.django_db
class TestEnrichExistingClient:
    def _service(self) -> tuple[ClientEnterprisePrefillService, MagicMock]:
        mock_eds = MagicMock()
        return ClientEnterprisePrefillService(enterprise_data_service=mock_eds), mock_eds

    def test_existing_by_credit_code_skips_provider(self) -> None:
        existing = Client.objects.create(
            name="某虚构甲有限公司",
            client_type=Client.LEGAL,
            id_number="91440101MA59ENR001",
            legal_representative="代表甲",
            address="虚构地址甲号",
        )
        svc, mock_eds = self._service()
        result = svc.enrich_parties(
            parties=[{"name": "另一个写法公司", "entity_type": "legal", "credit_code": "91440101MA59ENR001"}],
            user=_viewer(),
        )
        item = result["items"][0]
        assert item["outcome"] == "matched_existing"
        assert item["matched_existing"] is True
        assert item["match_kind"] == "exact_id"
        assert item["client_id"] == existing.pk
        assert item["client_label"] == "某虚构甲有限公司"
        assert item["existing"]["id_number"] == "91440101MA59ENR001"
        mock_eds.search_companies.assert_not_called()
        mock_eds.get_company_profile.assert_not_called()

    def test_existing_by_normalized_name_skips_provider(self) -> None:
        existing = Client.objects.create(name="某虚构乙公司(广东)", client_type=Client.LEGAL)
        svc, mock_eds = self._service()
        result = svc.enrich_parties(
            parties=[{"name": " 某虚构乙公司（广东） ", "entity_type": "legal"}], user=_viewer()
        )
        item = result["items"][0]
        assert item["outcome"] == "matched_existing"
        assert item["match_kind"] == "exact_name"
        assert item["client_id"] == existing.pk
        mock_eds.search_companies.assert_not_called()

    def test_existing_natural_person_label_still_matched_existing(self) -> None:
        existing = Client.objects.create(name="虚构自然人丙", client_type=Client.NATURAL)
        svc, mock_eds = self._service()
        result = svc.enrich_parties(parties=[{"name": "虚构自然人丙", "entity_type": "natural"}], user=_viewer())
        assert result["items"][0]["outcome"] == "matched_existing"
        assert result["items"][0]["client_id"] == existing.pk
        assert result["items"][0]["match_kind"] == "exact_name"
        mock_eds.search_companies.assert_not_called()


@pytest.mark.django_db
class TestEnrichProviderPaths:
    def _service(self, search_result=None, profile_result=None, side_effect=None):
        mock_eds = MagicMock()
        if side_effect is not None:
            mock_eds.search_companies.side_effect = side_effect
        else:
            mock_eds.search_companies.return_value = search_result
        mock_eds.get_company_profile.return_value = profile_result or {"data": {}, "meta": {}}
        return ClientEnterprisePrefillService(enterprise_data_service=mock_eds), mock_eds

    def test_natural_skips_provider(self) -> None:
        svc, mock_eds = self._service()
        result = svc.enrich_parties(parties=[{"name": "虚构自然人丁", "entity_type": "natural"}])
        assert result["items"][0]["outcome"] == "natural_skipped"
        assert result["items"][0]["reason"] == "natural_skipped"
        mock_eds.search_companies.assert_not_called()

    def test_exact_match_enriched(self) -> None:
        svc, mock_eds = self._service(
            search_result=fake_search_result([("c1", "某虚构丙有限公司", "代表丙", "存续", "有限责任公司")]),
            profile_result={
                "data": {
                    "company_id": "c1",
                    "company_name": "某虚构丙有限公司",
                    "unified_social_credit_code": "91440101MA59ENR003",
                    "legal_person": "代表丙",
                    "status": "存续",
                    "address": "虚构注册地址丙",
                    "enterprise_type": "有限责任公司",
                },
                "meta": {"provider": "fake-provider"},
            },
        )
        result = svc.enrich_parties(parties=[{"name": "某虚构丙有限公司", "entity_type": "legal"}])
        item = result["items"][0]
        assert item["outcome"] == "enriched"
        assert item["matched"] is True
        assert item["provider"] == "fake-provider"
        assert item["credit_code"] == "91440101MA59ENR003"
        assert item["address"] == "虚构注册地址丙"
        assert item["legal_representative"] == "代表丙"
        assert item["enterprise_type"] == "有限责任公司"
        assert item["prefill"]["id_number"] == "91440101MA59ENR003"
        mock_eds.search_companies.assert_called_once()
        mock_eds.get_company_profile.assert_called_once()

    def test_no_exact_match_returns_candidates(self) -> None:
        svc, mock_eds = self._service(
            search_result=fake_search_result(
                [("c2", "某虚构相似公司甲", "", "存续", ""), ("c3", "某虚构相似公司乙", "", "存续", "")]
            )
        )
        result = svc.enrich_parties(parties=[{"name": "某虚构不存在的公司", "entity_type": "legal"}])
        item = result["items"][0]
        assert item["outcome"] == "not_found"
        assert item["reason"] == "no_exact_match"
        assert len(item["candidates"]) == 2
        assert item["candidates"][0]["company_name"] == "某虚构相似公司甲"
        mock_eds.get_company_profile.assert_not_called()

    def test_multiple_exact_matches_not_guessed(self) -> None:
        svc, mock_eds = self._service(
            search_result=fake_search_result(
                [("c4", "某虚构丁有限公司", "", "存续", ""), ("c5", "某虚构丁有限公司", "", "存续", "")]
            )
        )
        result = svc.enrich_parties(parties=[{"name": "某虚构丁有限公司", "entity_type": "legal"}])
        item = result["items"][0]
        assert item["outcome"] == "not_found"
        assert item["reason"] == "multiple_candidates"
        assert len(item["candidates"]) == 2
        mock_eds.get_company_profile.assert_not_called()

    def test_empty_search_result(self) -> None:
        svc, _ = self._service(search_result=fake_search_result([]))
        result = svc.enrich_parties(parties=[{"name": "某虚构戊有限公司", "entity_type": "legal"}])
        item = result["items"][0]
        assert item["outcome"] == "not_found"
        assert item["reason"] == "not_found"
        assert item["candidates"] == []

    def test_provider_missing_key_degrades(self) -> None:
        svc, _ = self._service(side_effect=provider_with_missing_key())
        result = svc.enrich_parties(parties=[{"name": "某虚构己有限公司", "entity_type": "legal"}])
        item = result["items"][0]
        assert item["outcome"] == "not_found"
        assert item["reason"] == "provider_not_configured"

    def test_provider_exception_degrades_not_500(self) -> None:
        svc, _ = self._service(side_effect=ExternalServiceError(message="boom", code="MCP_TIMEOUT"))
        result = svc.enrich_parties(
            parties=[
                {"name": "某虚构庚公司甲", "entity_type": "legal"},
                {"name": "某虚构庚公司乙", "entity_type": "legal"},
            ]
        )
        assert result["total"] == 2
        assert all(i["outcome"] == "not_found" for i in result["items"])
        assert result["items"][0]["reason"] == "provider_timeout"

    def test_unexpected_runtime_error_degrades(self) -> None:
        svc, _ = self._service(side_effect=RuntimeError("transport exploded"))
        result = svc.enrich_parties(parties=[{"name": "某虚构辛有限公司", "entity_type": "legal"}])
        assert result["items"][0]["outcome"] == "not_found"
        assert result["items"][0]["reason"] == "provider_unavailable"

    def test_profile_failure_falls_back_to_candidate_fields(self) -> None:
        svc, mock_eds = self._service(
            search_result=fake_search_result([("c6", "某虚构壬有限公司", "代表壬", "存续", "")])
        )
        mock_eds.get_company_profile.side_effect = ExternalServiceError(message="boom", code="MCP_HTTP_ERROR")
        result = svc.enrich_parties(parties=[{"name": "某虚构壬有限公司", "entity_type": "legal"}])
        item = result["items"][0]
        assert item["outcome"] == "enriched"
        assert item["company_name"] == "某虚构壬有限公司"
        assert item["legal_representative"] == "代表壬"
        assert item["status"] == "存续"
        assert item["credit_code"] == ""


@pytest.mark.django_db
class TestEnrichDedupeAndLimits:
    def test_same_name_deduped_provider_called_once(self) -> None:
        mock_eds = MagicMock()
        mock_eds.search_companies.return_value = fake_search_result([("c7", "某虚构癸有限公司", "", "存续", "")])
        mock_eds.get_company_profile.return_value = {"data": {}, "meta": {}}
        svc = ClientEnterprisePrefillService(enterprise_data_service=mock_eds)
        result = svc.enrich_parties(
            parties=[
                {"name": "某虚构癸有限公司", "entity_type": "legal"},
                {"name": " 某虚构癸有限公司 ", "entity_type": "legal"},
                {"name": "某虚构癸有限公司", "entity_type": "legal"},
            ]
        )
        assert result["total"] == 1
        assert result["items"][0]["source_indexes"] == [0, 1, 2]
        assert mock_eds.search_companies.call_count == 1

    def test_dedupe_keeps_first_occurrence_and_other_names(self) -> None:
        mock_eds = MagicMock()
        mock_eds.search_companies.return_value = fake_search_result([])
        svc = ClientEnterprisePrefillService(enterprise_data_service=mock_eds)
        result = svc.enrich_parties(
            parties=[
                {"name": "某虚构公司子", "entity_type": "legal"},
                {"name": "另一虚构公司丑", "entity_type": "legal"},
                {"name": "某虚构公司子", "entity_type": "legal"},
            ]
        )
        assert result["total"] == 2
        assert [i["name"] for i in result["items"]] == ["某虚构公司子", "另一虚构公司丑"]
        assert result["items"][0]["source_indexes"] == [0, 2]
        assert result["items"][1]["source_indexes"] == [1]

    def test_over_limit_raises_validation(self) -> None:
        svc = ClientEnterprisePrefillService(enterprise_data_service=MagicMock())
        with pytest.raises(ValidationException):
            svc.enrich_parties(
                parties=[{"name": f"某虚构超限公司{i}", "entity_type": "legal"} for i in range(MAX_ENRICH_PARTIES + 1)]
            )

    def test_max_limit_accepted(self) -> None:
        mock_eds = MagicMock()
        mock_eds.search_companies.return_value = fake_search_result([])
        svc = ClientEnterprisePrefillService(enterprise_data_service=mock_eds)
        parties = [{"name": f"某虚构上限公司{i}", "entity_type": "natural"} for i in range(MAX_ENRICH_PARTIES)]
        result = svc.enrich_parties(parties=parties)
        assert result["total"] == MAX_ENRICH_PARTIES

    def test_empty_name_is_not_found(self) -> None:
        svc = ClientEnterprisePrefillService(enterprise_data_service=MagicMock())
        result = svc.enrich_parties(parties=[{"name": "   ", "entity_type": "legal"}])
        assert result["items"][0]["outcome"] == "not_found"
        assert result["items"][0]["reason"] == "empty_name"


# sync_to_async 在线程里查库：必须 transaction=True 才看得到本用例事务内建的 Client
@pytest.mark.django_db(transaction=True)
class TestEnrichApiEndpoint:
    def test_endpoint_returns_200_on_provider_failure(self, monkeypatch) -> None:
        import asyncio

        from apps.client.api import client_enterprise_api
        from apps.client.schemas import EnterprisePartyEnrichIn, EnterprisePartyEnrichPartyIn

        mock_eds = MagicMock()
        mock_eds.search_companies.side_effect = ExternalServiceError(message="boom", code="MCP_HTTP_ERROR")
        svc = ClientEnterprisePrefillService(enterprise_data_service=mock_eds)
        monkeypatch.setattr(client_enterprise_api, "_get_prefill_service", lambda: svc)

        payload = EnterprisePartyEnrichIn(
            parties=[EnterprisePartyEnrichPartyIn(name="某虚构接口公司", entity_type="legal")]
        )
        result = asyncio.run(client_enterprise_api.enrich_enterprise_parties(request=object(), payload=payload))
        assert result.total == 1
        assert result.items[0].outcome == "not_found"
        assert result.items[0].reason == "provider_unavailable"

    def test_endpoint_matched_existing_does_not_call_provider(self, monkeypatch) -> None:
        import asyncio

        from apps.client.api import client_enterprise_api
        from apps.client.schemas import EnterprisePartyEnrichIn, EnterprisePartyEnrichPartyIn

        existing = Client.objects.create(name="某虚构接口已有公司", client_type=Client.LEGAL)
        mock_eds = MagicMock()
        svc = ClientEnterprisePrefillService(enterprise_data_service=mock_eds)
        monkeypatch.setattr(client_enterprise_api, "_get_prefill_service", lambda: svc)

        payload = EnterprisePartyEnrichIn(
            parties=[EnterprisePartyEnrichPartyIn(name="某虚构接口已有公司", entity_type="legal")]
        )
        request = SimpleNamespace(user=_viewer(), auth=None)
        result = asyncio.run(client_enterprise_api.enrich_enterprise_parties(request=request, payload=payload))
        assert result.items[0].outcome == "matched_existing"
        assert result.items[0].client_id == existing.pk
        mock_eds.search_companies.assert_not_called()
