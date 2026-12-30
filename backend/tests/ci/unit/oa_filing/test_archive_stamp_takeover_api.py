"""归档/用印接管端点与 Playwright prepare 阶段单测（全打桩，不起真浏览器）。

覆盖：
- ScriptExecutorService.prepare_archive_takeover / prepare_stamp_takeover：
  权限透传、缺凭证 400、缺案号 400、接管关闭 503、成功时 build_*_takeover_hooks 参数正确
- 端点直调：未登录 401、成功返回 {session_id,status,url}、准备阶段异常透传
- cookie_injector：缓存 cookies / 空缓存走 fetch_headless_cookies / 仍无 → OASessionMissingError
- prepare_archive_page / prepare_stamp_page 假 page：直达 project_id、列表搜索兜底、
  login URL 抛 OASessionMissingError、不点保存、上传失败在接管里被吞掉
- _start_takeover_session：异常映射（ValidationException 透传 / ValueError → 400 / 运行时 → 503）
- START URL 在白名单内
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from ninja.errors import HttpError

from apps.oa_filing.api import archive_api as api_mod
from apps.oa_filing.services.invoice_prefill import InvoicePrepareError, OASessionMissingError, TakeoverPrep
from apps.oa_filing.services.oa_scripts.jtn.archive import constants as archive_const
from apps.oa_filing.services.oa_scripts.jtn.archive.service import JtnArchiveScript
from apps.oa_filing.services.oa_scripts.jtn.stamp import constants as stamp_const
from apps.oa_filing.services.oa_scripts.jtn.stamp.service import JtnStampScript


def _cred() -> Any:
    return SimpleNamespace(account="acc", password="p")


# ── 准备阶段（ScriptExecutorService.prepare_*_takeover） ─────────────────


class TestPrepareArchiveTakeover:
    def test_permission_denied_propagates(self) -> None:
        from apps.core.exceptions import PermissionDenied
        from apps.oa_filing.services import script_executor_service as svc_mod

        with patch.object(svc_mod, "_ensure_contract_access", side_effect=PermissionDenied(message="无权")):
            with pytest.raises(PermissionDenied):
                svc_mod.ScriptExecutorService().prepare_archive_takeover(1, MagicMock())

    def test_missing_credential_raises_credential_missing(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: None),
        ):
            with pytest.raises(OACredentialMissingError) as exc_info:
                svc_mod.ScriptExecutorService().prepare_archive_takeover(1, MagicMock())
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
                svc_mod.ScriptExecutorService().prepare_archive_takeover(1, MagicMock())

    def test_missing_contract_raises_not_found(self) -> None:
        from apps.core.exceptions import NotFoundError
        from apps.oa_filing.services import script_executor_service as svc_mod

        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": True},
            ),
            patch("apps.contracts.models.Contract") as contract_model,
        ):
            contract_model.objects.filter.return_value.first.return_value = None
            with pytest.raises(NotFoundError):
                svc_mod.ScriptExecutorService().prepare_archive_takeover(1, MagicMock())

    def test_missing_case_number_and_guid_raises_400(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod
        from apps.oa_filing.services.stamp_lookup_service import OACaseNumberMissingError

        contract = SimpleNamespace(law_firm_oa_case_number="", law_firm_oa_guid="")
        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": True},
            ),
            patch("apps.contracts.models.Contract") as contract_model,
        ):
            contract_model.objects.filter.return_value.first.return_value = contract
            with pytest.raises(OACaseNumberMissingError):
                svc_mod.ScriptExecutorService().prepare_archive_takeover(1, MagicMock())

    def test_builds_hooks_with_case_payload_and_final_file(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod

        contract = SimpleNamespace(
            law_firm_oa_case_number="OA-1",
            law_firm_oa_guid="g-1",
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
            patch(
                "apps.contracts.services.archive.generation.service.ArchiveGenerationService"
            ) as archive_gen_cls,
            patch.object(svc_mod, "create_adapter") as adapter_factory,
        ):
            contract_model.objects.filter.return_value.first.return_value = contract
            archive_gen_cls.return_value.resolve_latest_final_archive_file.return_value = "/tmp/5-Final.pdf"
            adapter_factory.return_value.build_archive_takeover_hooks.return_value = (injector, prepare)
            prep = svc_mod.ScriptExecutorService().prepare_archive_takeover(
                3, MagicMock(), "判决已生效", "金诚同达OA"
            )

        assert isinstance(prep, TakeoverPrep)
        assert prep.cookie_injector is injector
        assert prep.prepare is prepare
        adapter_factory.return_value.build_archive_takeover_hooks.assert_called_once_with(
            _cred_any(),
            oa_case_number="OA-1",
            description="判决已生效",
            file_paths=["/tmp/5-Final.pdf"],
            project_id="g-1",
        )

    def test_without_final_file_passes_empty_file_paths(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod

        contract = SimpleNamespace(law_firm_oa_case_number="OA-1", law_firm_oa_guid="")
        with (
            patch.object(svc_mod, "_ensure_contract_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": True},
            ),
            patch("apps.contracts.models.Contract") as contract_model,
            patch(
                "apps.contracts.services.archive.generation.service.ArchiveGenerationService"
            ) as archive_gen_cls,
            patch.object(svc_mod, "create_adapter") as adapter_factory,
        ):
            contract_model.objects.filter.return_value.first.return_value = contract
            archive_gen_cls.return_value.resolve_latest_final_archive_file.return_value = None
            adapter_factory.return_value.build_archive_takeover_hooks.return_value = (AsyncMock(), AsyncMock())
            svc_mod.ScriptExecutorService().prepare_archive_takeover(3, MagicMock())

        kwargs = adapter_factory.return_value.build_archive_takeover_hooks.call_args.kwargs
        assert kwargs["file_paths"] == []
        assert kwargs["project_id"] == ""
        assert kwargs["description"] == "详见卷宗"


def _cred_any() -> Any:
    """任意凭据替身：断言只关心属性 account/password（SimpleNamespace 相等按值）。"""
    return SimpleNamespace(account="acc", password="p")


class TestPrepareStampTakeover:
    def test_permission_denied_propagates(self) -> None:
        from apps.core.exceptions import PermissionDenied
        from apps.oa_filing.services import script_executor_service as svc_mod

        with patch.object(svc_mod, "_ensure_case_access", side_effect=PermissionDenied(message="无权")):
            with pytest.raises(PermissionDenied):
                svc_mod.ScriptExecutorService().prepare_stamp_takeover(1, MagicMock())

    def test_missing_credential_raises_credential_missing(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        with (
            patch.object(svc_mod, "_ensure_case_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: None),
        ):
            with pytest.raises(OACredentialMissingError):
                svc_mod.ScriptExecutorService().prepare_stamp_takeover(1, MagicMock())

    def test_takeover_disabled_raises_503(self) -> None:
        from apps.core.exceptions import ServiceUnavailableError
        from apps.oa_filing.services import script_executor_service as svc_mod

        with (
            patch.object(svc_mod, "_ensure_case_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": False},
            ),
        ):
            with pytest.raises(ServiceUnavailableError):
                svc_mod.ScriptExecutorService().prepare_stamp_takeover(1, MagicMock())

    def test_missing_oa_case_number_raises_400(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod
        from apps.oa_filing.services.stamp_lookup_service import OACaseNumberMissingError

        case = SimpleNamespace(contract=SimpleNamespace(law_firm_oa_case_number=""))
        with (
            patch.object(svc_mod, "_ensure_case_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": True},
            ),
            patch("apps.cases.models.Case") as case_model,
        ):
            case_model.objects.filter.return_value.first.return_value = case
            with pytest.raises(OACaseNumberMissingError) as exc_info:
                svc_mod.ScriptExecutorService().prepare_stamp_takeover(1, MagicMock())
        assert exc_info.value.code == "OA_CASE_NUMBER_MISSING"

    def test_builds_hooks_with_case_number(self) -> None:
        from apps.oa_filing.services import script_executor_service as svc_mod

        case = SimpleNamespace(contract=SimpleNamespace(law_firm_oa_case_number="OA-9"))
        injector = AsyncMock()
        prepare = AsyncMock()
        with (
            patch.object(svc_mod, "_ensure_case_access", MagicMock()),
            patch.object(svc_mod, "_find_credential", lambda user, site: _cred()),
            patch(
                "apps.core.services.browser.capabilities.get_browser_capabilities",
                return_value={"takeover_available": True},
            ),
            patch("apps.cases.models.Case") as case_model,
            patch.object(svc_mod, "create_adapter") as adapter_factory,
        ):
            case_model.objects.filter.return_value.first.return_value = case
            adapter_factory.return_value.build_stamp_takeover_hooks.return_value = (injector, prepare)
            prep = svc_mod.ScriptExecutorService().prepare_stamp_takeover(7, MagicMock())

        assert isinstance(prep, TakeoverPrep)
        assert prep.cookie_injector is injector
        assert prep.prepare is prepare
        adapter_factory.return_value.build_stamp_takeover_hooks.assert_called_once_with(
            _cred_any(), oa_case_number="OA-9"
        )


# ── 端点直调（POST /archive-takeover、POST /stamp-takeover） ─────────────


class _FakeSession:
    session_id = "sess-1"
    status = "running"
    url = "https://ims.jtn.com/projclose/projcloseapp.aspx"


class _FakeService:
    def __init__(self, prep: Any = None, error: BaseException | None = None) -> None:
        self.prep = prep or TakeoverPrep(cookie_injector=AsyncMock(), prepare=AsyncMock())
        self.error = error
        self.archive_calls: list[tuple[int, Any, str, str]] = []
        self.stamp_calls: list[tuple[int, Any, str]] = []

    def prepare_archive_takeover(
        self, contract_id: int, user: Any, description: str, site_name: str
    ) -> Any:
        self.archive_calls.append((contract_id, user, description, site_name))
        if self.error is not None:
            raise self.error
        return self.prep

    def prepare_stamp_takeover(self, case_id: int, user: Any, site_name: str) -> Any:
        self.stamp_calls.append((case_id, user, site_name))
        if self.error is not None:
            raise self.error
        return self.prep


def _request(user_id: int | None = 7) -> Any:
    if user_id is None:
        return SimpleNamespace(user=SimpleNamespace(is_authenticated=False), auth=None)
    return SimpleNamespace(user=SimpleNamespace(id=user_id, is_authenticated=True), auth=None)


def _call_archive_endpoint(service: Any, request: Any = None, contract_id: int = 448) -> Any:
    payload = api_mod.ArchiveTakeoverIn(contract_id=contract_id, description="详见卷宗")
    with patch.object(api_mod, "_get_task_executor_service", lambda: service):
        return asyncio.run(api_mod.archive_takeover(request or _request(), payload))


def _call_stamp_endpoint(service: Any, request: Any = None, case_id: int = 488) -> Any:
    payload = api_mod.OpenStampIn(case_id=case_id)
    with patch.object(api_mod, "_get_task_executor_service", lambda: service):
        return asyncio.run(api_mod.stamp_takeover(request or _request(), payload))


class TestArchiveTakeoverEndpoint:
    def test_success_starts_session_with_hooks(self) -> None:
        service = _FakeService()
        manager = MagicMock()
        manager.start_for_user.return_value = _FakeSession()
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            out = _call_archive_endpoint(service)

        assert out.session_id == "sess-1"
        assert out.status == "running"
        assert out.url == _FakeSession.url
        assert out.contract_id == 448
        manager.start_for_user.assert_called_once_with(
            7,
            api_mod.ARCHIVE_TAKEOVER_START_URL,
            cookie_injector=service.prep.cookie_injector,
            prepare=service.prep.prepare,
        )
        assert service.archive_calls[0][0] == 448
        assert service.archive_calls[0][2:] == ("详见卷宗", "金诚同达OA")

    def test_requires_login(self) -> None:
        service = _FakeService()
        with pytest.raises(HttpError) as exc_info:
            _call_archive_endpoint(service, request=_request(None))
        assert exc_info.value.status_code == 401

    def test_prepare_errors_propagate(self) -> None:
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        service = _FakeService(error=OACredentialMissingError())
        with pytest.raises(OACredentialMissingError):
            _call_archive_endpoint(service)

    def test_oa_session_missing_from_start_is_readable_400(self) -> None:
        service = _FakeService()
        manager = MagicMock()
        manager.start_for_user.side_effect = OASessionMissingError()
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            with pytest.raises(OASessionMissingError) as exc_info:
                _call_archive_endpoint(service)
        assert exc_info.value.code == "OA_SESSION_MISSING"

    def test_start_url_is_in_takeover_whitelist(self) -> None:
        from apps.core.services.browser.takeover import is_allowed_takeover_url

        assert is_allowed_takeover_url(api_mod.ARCHIVE_TAKEOVER_START_URL) is True


class TestStampTakeoverEndpoint:
    def test_success_starts_session_with_hooks(self) -> None:
        service = _FakeService()
        manager = MagicMock()
        manager.start_for_user.return_value = _FakeSession()
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            out = _call_stamp_endpoint(service)

        assert out.session_id == "sess-1"
        assert out.status == "running"
        assert out.url == _FakeSession.url
        assert out.case_id == 488
        manager.start_for_user.assert_called_once_with(
            7,
            api_mod.STAMP_TAKEOVER_START_URL,
            cookie_injector=service.prep.cookie_injector,
            prepare=service.prep.prepare,
        )
        assert service.stamp_calls[0][0] == 488
        assert service.stamp_calls[0][2] == "金诚同达OA"

    def test_requires_login(self) -> None:
        service = _FakeService()
        with pytest.raises(HttpError) as exc_info:
            _call_stamp_endpoint(service, request=_request(None))
        assert exc_info.value.status_code == 401

    def test_prepare_errors_propagate(self) -> None:
        from apps.oa_filing.services.stamp_lookup_service import OACaseNumberMissingError

        service = _FakeService(error=OACaseNumberMissingError())
        with pytest.raises(OACaseNumberMissingError):
            _call_stamp_endpoint(service)

    def test_start_url_is_in_takeover_whitelist(self) -> None:
        from apps.core.services.browser.takeover import is_allowed_takeover_url

        assert is_allowed_takeover_url(api_mod.STAMP_TAKEOVER_START_URL) is True


class TestStartTakeoverSession:
    def test_value_error_becomes_prepare_error(self) -> None:
        manager = MagicMock()
        manager.start_for_user.side_effect = ValueError("URL 不在白名单")
        prep = TakeoverPrep(cookie_injector=AsyncMock(), prepare=AsyncMock())
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            with pytest.raises(InvoicePrepareError):
                api_mod._start_takeover_session(1, prep, "archive", 9, api_mod.ARCHIVE_TAKEOVER_START_URL)

    def test_runtime_error_becomes_503(self) -> None:
        from apps.core.exceptions import ServiceUnavailableError

        manager = MagicMock()
        manager.start_for_user.side_effect = RuntimeError("chromium missing")
        prep = TakeoverPrep(cookie_injector=AsyncMock(), prepare=AsyncMock())
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            with pytest.raises(ServiceUnavailableError):
                api_mod._start_takeover_session(1, prep, "stamp", 9, api_mod.STAMP_TAKEOVER_START_URL)

    def test_oa_session_missing_passes_through(self) -> None:
        manager = MagicMock()
        manager.start_for_user.side_effect = OASessionMissingError()
        prep = TakeoverPrep(cookie_injector=AsyncMock(), prepare=AsyncMock())
        with patch("apps.core.services.browser.takeover.get_takeover_manager", return_value=manager):
            with pytest.raises(OASessionMissingError):
                api_mod._start_takeover_session(1, prep, "archive", 9, api_mod.ARCHIVE_TAKEOVER_START_URL)


# ── 钩子（adapter.build_*_takeover_hooks） ────────────────────────────────


class TestBuildArchiveTakeoverHooks:
    def _build(
        self,
        *,
        cached: Any = None,
        refreshed: Any = None,
    ) -> tuple[Any, Any, dict[str, Any]]:
        from apps.oa_filing.services.oa_scripts.jtn import adapter as adapter_mod

        mocks: dict[str, Any] = {
            "load_cookies": MagicMock(return_value=cached),
            "inject": AsyncMock(),
            "fetch": AsyncMock(return_value=refreshed),
            "prepare_archive_page": AsyncMock(),
        }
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
            patch("apps.oa_filing.services.oa_scripts.jtn.archive.JtnArchiveScript") as script_cls,
        ):
            auth_cls.return_value.load_cookies = mocks["load_cookies"]
            script_cls.return_value._auth = auth_cls.return_value
            script_cls.return_value.prepare_archive_page = mocks["prepare_archive_page"]
            adapter = adapter_mod.JTNAdapter("acc", "p")
            hooks = adapter.build_archive_takeover_hooks(
                _cred(),
                oa_case_number="OA-1",
                description="判决已生效",
                file_paths=["/tmp/a.pdf"],
                project_id="g-1",
            )
        return hooks[0], hooks[1], mocks

    def test_cookie_injector_uses_cached_cookies(self) -> None:
        injector, _, mocks = self._build(cached=[{"name": "sid"}])
        context = object()
        asyncio.run(injector(context))
        mocks["load_cookies"].assert_called_once()
        mocks["fetch"].assert_not_awaited()
        mocks["inject"].assert_awaited_once_with(context, [{"name": "sid"}])

    def test_cookie_injector_refreshes_when_cache_empty(self) -> None:
        injector, _, mocks = self._build(cached=None, refreshed=[{"name": "fresh"}])
        asyncio.run(injector(object()))
        mocks["fetch"].assert_awaited_once()
        mocks["inject"].assert_awaited_once()

    def test_cookie_injector_raises_when_no_cookies(self) -> None:
        injector, _, _ = self._build(cached=None, refreshed=None)
        with pytest.raises(OASessionMissingError):
            asyncio.run(injector(object()))

    def test_prepare_passes_payload(self) -> None:
        _, prepare, mocks = self._build(cached=[{"name": "sid"}])
        page = SimpleNamespace(url="https://ims.jtn.com/projclose/projcloseapp.aspx")
        context = object()
        asyncio.run(prepare(page, context))
        mocks["prepare_archive_page"].assert_awaited_once_with(
            page,
            context,
            oa_case_number="OA-1",
            description="判决已生效",
            file_paths=["/tmp/a.pdf"],
            project_id="g-1",
        )

    def test_prepare_rejects_login_page_without_waiting(self) -> None:
        _, prepare, mocks = self._build(cached=[{"name": "sid"}], refreshed=None)
        page = SimpleNamespace(url="https://ims.jtn.com/member/login.aspx")
        with pytest.raises(OASessionMissingError):
            asyncio.run(prepare(page, object()))
        mocks["prepare_archive_page"].assert_not_awaited()


class TestBuildStampTakeoverHooks:
    def _build(self, *, cached: Any = None, refreshed: Any = None) -> tuple[Any, Any, dict[str, Any]]:
        from apps.oa_filing.services.oa_scripts.jtn import adapter as adapter_mod

        mocks: dict[str, Any] = {
            "load_cookies": MagicMock(return_value=cached),
            "inject": AsyncMock(),
            "fetch": AsyncMock(return_value=refreshed),
            "prepare_stamp_page": AsyncMock(),
        }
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
            patch("apps.oa_filing.services.oa_scripts.jtn.stamp.JtnStampScript") as script_cls,
        ):
            auth_cls.return_value.load_cookies = mocks["load_cookies"]
            script_cls.return_value._auth = auth_cls.return_value
            script_cls.return_value.prepare_stamp_page = mocks["prepare_stamp_page"]
            adapter = adapter_mod.JTNAdapter("acc", "p")
            hooks = adapter.build_stamp_takeover_hooks(_cred(), oa_case_number="OA-9")
        return hooks[0], hooks[1], mocks

    def test_cookie_injector_uses_cached_cookies(self) -> None:
        injector, _, mocks = self._build(cached=[{"name": "sid"}])
        context = object()
        asyncio.run(injector(context))
        mocks["inject"].assert_awaited_once_with(context, [{"name": "sid"}])

    def test_cookie_injector_raises_when_no_cookies(self) -> None:
        injector, _, _ = self._build(cached=None, refreshed=None)
        with pytest.raises(OASessionMissingError):
            asyncio.run(injector(object()))

    def test_prepare_passes_case_number(self) -> None:
        _, prepare, mocks = self._build(cached=[{"name": "sid"}])
        page = SimpleNamespace(url="https://ims.jtn.com/projdoc/officedocreg.aspx")
        context = object()
        asyncio.run(prepare(page, context))
        mocks["prepare_stamp_page"].assert_awaited_once_with(page, context, oa_case_number="OA-9")

    def test_prepare_rejects_login_page_without_waiting(self) -> None:
        _, prepare, mocks = self._build(cached=[{"name": "sid"}], refreshed=None)
        page = SimpleNamespace(url="https://ims.jtn.com/member/login.aspx")
        with pytest.raises(OASessionMissingError):
            asyncio.run(prepare(page, object()))
        mocks["prepare_stamp_page"].assert_not_awaited()


# ── Playwright prepare_archive_page / prepare_stamp_page（假 page） ───────


class _FakePage:
    def __init__(self, url: str) -> None:
        self.url = url
        self.goto = AsyncMock(side_effect=self._goto)
        self.wait_for_selector = AsyncMock()

    async def _goto(self, url: str, **kwargs: Any) -> None:
        self.url = url


class TestPrepareArchivePage:
    def _script(self) -> Any:
        script = JtnArchiveScript(account="acc", password="p")
        script._resolve_project_id = AsyncMock(return_value=None)
        script._search_and_select_case = AsyncMock()
        script._fill_description = AsyncMock()
        script._click_delete_button = AsyncMock()
        script._upload_files = AsyncMock()
        script._save = AsyncMock()
        return script

    def test_direct_project_id_goes_straight_to_form_without_search(self) -> None:
        script = self._script()
        page = _FakePage(archive_const.ARCHIVE_PAGE_URL)
        asyncio.run(
            script.prepare_archive_page(
                page,
                object(),
                oa_case_number="OA-1",
                description="判决已生效",
                file_paths=[],
                project_id="guid-1",
            )
        )
        page.goto.assert_awaited_once_with(
            archive_const.PROJCLOSE_APP_URL_TEMPLATE.format(project_id="guid-1"),
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        script._resolve_project_id.assert_not_awaited()
        script._search_and_select_case.assert_not_awaited()
        script._fill_description.assert_awaited_once_with(page, "判决已生效")
        script._click_delete_button.assert_awaited_once_with(page)
        script._upload_files.assert_not_awaited()
        script._save.assert_not_awaited()

    def test_resolves_project_id_then_falls_back_to_search(self) -> None:
        script = self._script()
        script._resolve_project_id = AsyncMock(return_value=None)
        page = _FakePage(archive_const.ARCHIVE_PAGE_URL)
        asyncio.run(script.prepare_archive_page(page, object(), oa_case_number="OA-1", description="详见卷宗"))
        script._resolve_project_id.assert_awaited_once_with("OA-1")
        page.goto.assert_awaited_once_with(
            archive_const.ARCHIVE_PAGE_URL, wait_until="domcontentloaded", timeout=30_000
        )
        script._search_and_select_case.assert_awaited_once_with(page, "OA-1")
        script._fill_description.assert_awaited_once_with(page, "详见卷宗")

    def test_unique_resolved_project_id_goes_direct(self) -> None:
        script = self._script()
        script._resolve_project_id = AsyncMock(return_value="guid-9")
        page = _FakePage(archive_const.ARCHIVE_PAGE_URL)
        asyncio.run(script.prepare_archive_page(page, object(), oa_case_number="OA-1"))
        page.goto.assert_awaited_once_with(
            archive_const.PROJCLOSE_APP_URL_TEMPLATE.format(project_id="guid-9"),
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        script._search_and_select_case.assert_not_awaited()

    def test_login_url_before_navigation_raises_session_missing(self) -> None:
        script = self._script()
        page = _FakePage("https://ims.jtn.com/member/login.aspx")
        with pytest.raises(OASessionMissingError):
            asyncio.run(script.prepare_archive_page(page, object(), oa_case_number="OA-1"))
        page.goto.assert_not_awaited()
        script._fill_description.assert_not_awaited()

    def test_redirect_to_login_after_goto_raises_session_missing(self) -> None:
        script = self._script()
        page = _FakePage(archive_const.ARCHIVE_PAGE_URL)

        async def goto_login(url: str, **kwargs: Any) -> None:
            page.url = "https://ims.jtn.com/member/login.aspx"

        page.goto = AsyncMock(side_effect=goto_login)
        with pytest.raises(OASessionMissingError):
            asyncio.run(script.prepare_archive_page(page, object(), oa_case_number="OA-1", project_id="g-1"))
        script._fill_description.assert_not_awaited()

    def test_upload_failure_is_swallowed_in_takeover(self) -> None:
        script = self._script()
        script._upload_files = AsyncMock(side_effect=RuntimeError("上传框缺失"))
        page = _FakePage(archive_const.ARCHIVE_PAGE_URL)
        asyncio.run(
            script.prepare_archive_page(
                page,
                object(),
                oa_case_number="OA-1",
                description="详见卷宗",
                file_paths=["/tmp/a.pdf"],
                project_id="g-1",
            )
        )
        script._fill_description.assert_awaited_once()
        script._click_delete_button.assert_awaited_once()
        script._upload_files.assert_awaited_once_with(page, ["/tmp/a.pdf"])
        script._save.assert_not_awaited()


class TestPrepareStampPage:
    def _script(self) -> Any:
        script = JtnStampScript(account="acc", password="p")
        script._search_and_select_case = AsyncMock()
        script._fill_stamp_form = AsyncMock()
        script._upload_file = AsyncMock()
        script._save_form = AsyncMock()
        return script

    def test_navigates_searches_and_fills_without_saving(self) -> None:
        script = self._script()
        page = _FakePage(stamp_const.STAMP_PAGE_URL)
        asyncio.run(script.prepare_stamp_page(page, object(), oa_case_number="OA-9"))
        page.goto.assert_awaited_once_with(stamp_const.STAMP_PAGE_URL, wait_until="domcontentloaded", timeout=30_000)
        page.wait_for_selector.assert_awaited_once()
        script._search_and_select_case.assert_awaited_once_with(page, "OA-9")
        script._fill_stamp_form.assert_awaited_once()
        form_data = script._fill_stamp_form.call_args.args[1]
        assert form_data.oa_case_number == "OA-9"
        assert form_data.file_type == "所函"
        assert form_data.stamp_types == ["公章", "电子公章"]
        assert form_data.stamp_copies == stamp_const.DEFAULT_STAMP_COPIES
        assert form_data.file_path == ""
        script._upload_file.assert_not_awaited()
        script._save_form.assert_not_awaited()

    def test_login_url_raises_session_missing(self) -> None:
        script = self._script()
        page = _FakePage("https://ims.jtn.com/member/login.aspx")
        with pytest.raises(OASessionMissingError):
            asyncio.run(script.prepare_stamp_page(page, object(), oa_case_number="OA-9"))
        page.goto.assert_not_awaited()
        script._fill_stamp_form.assert_not_awaited()

    def test_redirect_to_login_after_goto_raises_session_missing(self) -> None:
        script = self._script()
        page = _FakePage(stamp_const.STAMP_PAGE_URL)

        async def goto_login(url: str, **kwargs: Any) -> None:
            page.url = "https://ims.jtn.com/member/login.aspx"

        page.goto = AsyncMock(side_effect=goto_login)
        with pytest.raises(OASessionMissingError):
            asyncio.run(script.prepare_stamp_page(page, object(), oa_case_number="OA-9"))
        script._fill_stamp_form.assert_not_awaited()
