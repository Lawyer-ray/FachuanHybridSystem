"""申请开票接管端点与预填载荷纯函数单测（全打桩，不起真浏览器）。

覆盖：
- build_invoice_prefill 口径（未开票>0 / 回退固定律师费 / 都 0 → 无金额 / memo 三种组合 / project_id）
- ScriptExecutorService.prepare_invoice_takeover：权限透传、缺凭证 → 400、接管关闭 → 503
- POST /invoice-takeover 端点直调：成功 → start_for_user(user_id, START_URL, cookie_injector=…, prepare=…)
  返回 {session_id,status,url}；准备阶段异常透传；未登录 401
- cookie_injector：缓存 cookies 注入 / 空缓存走 fetch_headless_cookies / 仍无 → OA_SESSION_MISSING
- prepare：登录页 URL 抛 OA_SESSION_MISSING（不 hang）
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from ninja.errors import HttpError

from apps.oa_filing.api import archive_api as api_mod
from apps.oa_filing.services.invoice_prefill import InvoiceTakeoverPrep, build_invoice_prefill
from apps.oa_filing.services.oa_scripts.jtn.invoice.playwright_invoice import (
    OA_SESSION_MISSING_MESSAGE,
    OASessionMissingError,
)


class TestBuildInvoicePrefill:
    def _contract(self, **over: Any) -> Any:
        base = {
            "law_firm_oa_case_number": "OA-2026-1",
            "name": "张某诉某公司",
            "law_firm_oa_guid": "guid-1",
            "fixed_amount": Decimal("20000.00"),
        }
        base.update(over)
        return SimpleNamespace(**base)

    def test_uninvoiced_positive_wins(self) -> None:
        p = build_invoice_prefill(self._contract(), uninvoiced_amount=Decimal("10000.00"))
        assert p.amount == "10000.00"
        assert p.memo == "OA-2026-1-张某诉某公司"
        assert p.project_id == "guid-1"
        assert p.oa_case_number == "OA-2026-1"

    def test_uninvoiced_zero_falls_back_to_fixed_amount(self) -> None:
        p = build_invoice_prefill(self._contract(name=""), uninvoiced_amount=0)
        assert p.amount == "20000.00"
        assert p.memo == "OA-2026-1"

    def test_both_zero_means_no_amount(self) -> None:
        p = build_invoice_prefill(
            self._contract(fixed_amount=None, law_firm_oa_case_number=None, name="仅名称", law_firm_oa_guid=""),
            uninvoiced_amount=0,
        )
        assert p.amount is None
        assert p.memo == "仅名称"
        assert p.project_id == ""
        assert p.oa_case_number == ""

    def test_none_contract_is_empty_prefill(self) -> None:
        p = build_invoice_prefill(None)
        assert p.amount is None
        assert p.memo == ""
        assert p.project_id == ""
        assert p.oa_case_number == ""

    def test_reads_invoice_summary_when_uninvoiced_not_given(self) -> None:
        contract = self._contract()
        with patch("apps.contracts.services.contract.query.progress_service.ContractProgressService") as progress_cls:
            progress_cls.return_value.get_invoice_summary.return_value = {
                "uninvoiced_amount": Decimal("500.00"),
            }
            p = build_invoice_prefill(contract)
        assert p.amount == "500.00"

    def test_invoice_summary_failure_falls_back_to_fixed_amount(self) -> None:
        contract = self._contract()
        with patch("apps.contracts.services.contract.query.progress_service.ContractProgressService") as progress_cls:
            progress_cls.return_value.get_invoice_summary.side_effect = ValueError("boom")
            p = build_invoice_prefill(contract)
        assert p.amount == "20000.00"


# ── 准备阶段（ScriptExecutorService.prepare_invoice_takeover） ─────────────


def _cred() -> Any:
    return SimpleNamespace(account="acc", password="p")


class TestPrepareInvoiceTakeover:
    def _run(self, monkeypatch: pytest.MonkeyPatch, *, prepare_mock: Any = None) -> Any:
        monkeypatch.setattr(api_mod, "_get_task_executor_service", lambda: prepare_mock)
        return prepare_mock

    def test_permission_denied_propagates(self) -> None:
        from apps.core.exceptions import PermissionDenied
        from apps.oa_filing.services import script_executor_service as svc_mod

        with patch.object(svc_mod, "_ensure_contract_access", side_effect=PermissionDenied(message="无权")):
            with pytest.raises(PermissionDenied):
                svc_mod.ScriptExecutorService().prepare_invoice_takeover(1, MagicMock())

    def test_missing_credential_raises_credential_missing(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: None),
        ):
            with pytest.raises(OACredentialMissingError) as exc_info:
                svc_mod.ScriptExecutorService().prepare_invoice_takeover(1, MagicMock())
        assert exc_info.value.code == "OA_CREDENTIAL_MISSING"

    def test_takeover_disabled_raises_503(self) -> None:
        from apps.core.exceptions import ServiceUnavailableError
        from apps.oa_filing.services import script_executor_service as svc_mod

        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": False},
            ),
        ):
            with pytest.raises(ServiceUnavailableError):
                svc_mod.ScriptExecutorService().prepare_invoice_takeover(1, MagicMock())

    def test_builds_hooks_after_prefill(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod

        contract = SimpleNamespace(
            law_firm_oa_case_number="OA-1",
            name="案名",
            law_firm_oa_guid="g-1",
            fixed_amount=Decimal("100.00"),
        )
        injector = AsyncMock()
        prepare = AsyncMock()
        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": True},
            ),
            patch("apps.contracts.models.Contract") as contract_model,
            patch("apps.contracts.services.contract.query.progress_service.ContractProgressService") as progress_cls,
            patch.object(svc_mod, "create_adapter") as adapter_factory,
        ):
            contract_model.objects.filter.return_value.first.return_value = contract
            progress_cls.return_value.get_invoice_summary.return_value = {"uninvoiced_amount": 0}
            adapter_factory.return_value.build_invoice_takeover_hooks.return_value = (injector, prepare)
            prep = svc_mod.ScriptExecutorService().prepare_invoice_takeover(3, MagicMock())

        assert isinstance(prep, InvoiceTakeoverPrep)
        assert prep.cookie_injector is injector
        assert prep.prepare is prepare
        hook_call = adapter_factory.return_value.build_invoice_takeover_hooks.call_args
        assert hook_call.kwargs == {
            "oa_case_number": "OA-1",
            "amount": "100.00",
            "memo": "OA-1-案名",
            "project_id": "g-1",
        }


# ── 端点（POST /invoice-takeover） ────────────────────────────────────────


class _FakeSession:
    session_id = "sess-1"
    status = "running"
    url = "https://ims.jtn.com/invoice/FapiaoRequestReg.aspx?ProjectID=g"


class _FakeService:
    def __init__(self, prep: Any = None, error: BaseException | None = None) -> None:
        self.prep = prep or InvoiceTakeoverPrep(cookie_injector=AsyncMock(), prepare=AsyncMock())
        self.error = error
        self.calls: list[tuple[int, Any, str]] = []

    def prepare_invoice_takeover(self, contract_id: int, user: Any, site_name: str) -> Any:
        self.calls.append((contract_id, user, site_name))
        if self.error is not None:
            raise self.error
        return self.prep


def _request(user_id: int | None = 7) -> Any:
    if user_id is None:
        return SimpleNamespace(user=SimpleNamespace(is_authenticated=False), auth=None)
    return SimpleNamespace(user=SimpleNamespace(id=user_id, is_authenticated=True), auth=None)


def _call_endpoint(service: Any, request: Any = None, contract_id: int = 448) -> Any:
    payload = api_mod.InvoiceTakeoverIn(contract_id=contract_id)
    with patch.object(api_mod, "_get_task_executor_service", lambda: service):
        return asyncio.run(api_mod.invoice_takeover(request or _request(), payload))


class TestInvoiceTakeoverEndpoint:
    def test_success_starts_session_with_hooks(self) -> None:
        service = _FakeService()
        manager = MagicMock()
        manager.start_for_user.return_value = _FakeSession()
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            out = _call_endpoint(service)

        assert out.session_id == "sess-1"
        assert out.status == "running"
        assert out.url == _FakeSession.url
        assert out.contract_id == 448
        manager.start_for_user.assert_called_once_with(
            7,
            api_mod.START_URL,
            cookie_injector=service.prep.cookie_injector,
            prepare=service.prep.prepare,
        )
        assert service.calls == [(448, service.calls[0][1], "金诚同达OA")]

    def test_requires_login(self) -> None:
        service = _FakeService()
        with pytest.raises(HttpError) as exc_info:
            _call_endpoint(service, request=_request(None))
        assert exc_info.value.status_code == 401

    def test_prepare_errors_propagate(self) -> None:
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        service = _FakeService(error=OACredentialMissingError())
        with pytest.raises(OACredentialMissingError):
            _call_endpoint(service)

    def test_oa_session_missing_from_start_is_readable_400(self) -> None:
        from apps.core.exceptions import ValidationException

        service = _FakeService()
        manager = MagicMock()
        manager.start_for_user.side_effect = OASessionMissingError()
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            with pytest.raises(OASessionMissingError) as exc_info:
                _call_endpoint(service)
        assert isinstance(exc_info.value, ValidationException)
        assert exc_info.value.code == "OA_SESSION_MISSING"
        assert exc_info.value.message == OA_SESSION_MISSING_MESSAGE

    def test_start_browser_failure_becomes_503(self) -> None:
        from apps.core.exceptions import ServiceUnavailableError

        service = _FakeService()
        manager = MagicMock()
        manager.start_for_user.side_effect = RuntimeError("chromium missing")
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            with pytest.raises(ServiceUnavailableError):
                _call_endpoint(service)

    def test_start_url_is_in_takeover_whitelist(self) -> None:
        from apps.core.services.browser.takeover import is_allowed_takeover_url

        assert is_allowed_takeover_url(api_mod.START_URL) is True


# ── 接管钩子（adapter.build_invoice_takeover_hooks） ─────────────────────────


class TestBuildInvoiceTakeoverHooks:
    def _build(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        cached: Any = None,
        refreshed: Any = None,
    ) -> tuple[Any, Any, dict[str, Any]]:
        from apps.oa_filing.services.oa_scripts.jtn import adapter as adapter_mod

        mocks: dict[str, Any] = {}
        mocks["load_cookies"] = MagicMock(return_value=cached)
        mocks["inject"] = AsyncMock()
        mocks["fetch"] = AsyncMock(return_value=refreshed)
        mocks["prepare_invoice_page"] = AsyncMock()

        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.auth.service.JtnAuthService") as auth_cls,
            patch(
                "apps.oa_filing.services.oa_scripts.jtn.auth.service.inject_to_context",
                mocks["inject"],
            ),
            patch(
                "apps.oa_filing.services.oa_scripts.jtn.session_manager.fetch_headless_cookies",
                mocks["fetch"],
            ),
            patch("apps.oa_filing.services.oa_scripts.jtn.invoice.JtnInvoiceScript") as script_cls,
        ):
            auth_cls.return_value.load_cookies = mocks["load_cookies"]
            script_cls.return_value._auth = auth_cls.return_value
            script_cls.return_value.prepare_invoice_page = mocks["prepare_invoice_page"]
            adapter = adapter_mod.JTNAdapter("acc", "p")
            hooks = adapter.build_invoice_takeover_hooks(
                _cred(),
                oa_case_number="OA-1",
                amount="10.00",
                memo="OA-1-案名",
                project_id="g-1",
            )
        return hooks[0], hooks[1], mocks

    def test_cookie_injector_uses_cached_cookies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        injector, _, mocks = self._build(monkeypatch, cached=[{"name": "sid"}])
        context = object()
        asyncio.run(injector(context))
        mocks["load_cookies"].assert_called_once()
        mocks["fetch"].assert_not_awaited()
        mocks["inject"].assert_awaited_once_with(context, [{"name": "sid"}])

    def test_cookie_injector_refreshes_when_cache_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        injector, _, mocks = self._build(monkeypatch, cached=None, refreshed=[{"name": "fresh"}])
        asyncio.run(injector(object()))
        mocks["fetch"].assert_awaited_once()
        mocks["inject"].assert_awaited_once()

    def test_cookie_injector_raises_oa_session_missing_when_no_cookies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        injector, _, _ = self._build(monkeypatch, cached=None, refreshed=None)
        with pytest.raises(OASessionMissingError):
            asyncio.run(injector(object()))

    def test_prepare_passes_prefill_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _, prepare, mocks = self._build(monkeypatch, cached=[{"name": "sid"}])
        page = SimpleNamespace(url="https://ims.jtn.com/invoice/ProjectFapiaoRequest.aspx")
        context = object()
        asyncio.run(prepare(page, context))
        mocks["prepare_invoice_page"].assert_awaited_once_with(
            page,
            context,
            oa_case_number="OA-1",
            amount="10.00",
            memo="OA-1-案名",
            project_id="g-1",
        )

    def test_prepare_rejects_login_page_without_waiting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _, prepare, mocks = self._build(monkeypatch, cached=[{"name": "sid"}], refreshed=None)
        page = SimpleNamespace(url="https://ims.jtn.com/member/login.aspx")
        with pytest.raises(OASessionMissingError):
            asyncio.run(prepare(page, object()))
        mocks["prepare_invoice_page"].assert_not_awaited()
