"""ContractConflictCheckService 默认路径（注册表 + ConflictQueryAdapter）单测。

用 patch 替掉 ``service.create_adapter`` 与 ``AccountCredential.objects``（不建库、不联网），
钉住生产默认路径：
- 按 ``site_name__in=SUPPORTED_SITES`` 查凭证；有凭证 → ``create_adapter(site_name, account, password)``；
- 三个环节分别调用 adapter 的 ``load_conflict_cookies`` / ``conflict_name_variants`` / ``build_conflict_client``；
- 未登记凭证 → 抛中性 ``OACookieMissingError``（``code == "OA_COOKIE_MISSING"``）；
- 可选 ``site_name`` 入参只查该站点并透传给 ``create_adapter``。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.contracts.services.contract.conflict.service import ContractConflictCheckService
from apps.contracts.services.contract.conflict.verdict import ConflictProjectRow, ConflictVerdict
from apps.oa_filing.services.exceptions import OACookieMissingError
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME

_SERVICE_MODULE = "apps.contracts.services.contract.conflict.service"
_PRINCIPAL = "PRINCIPAL"


class _FakeQueryset:
    """``AccountCredential.objects.filter(...).order_by(...).first()`` 的替身。"""

    def __init__(self, credential: SimpleNamespace | None) -> None:
        self._credential = credential
        self.filters: list[dict[str, object]] = []
        self.order_by_args: tuple[str, ...] = ()

    def filter(self, **kwargs: object) -> _FakeQueryset:
        self.filters.append(kwargs)
        return self

    def order_by(self, *args: str) -> _FakeQueryset:
        self.order_by_args = args
        return self

    def select_related(self, *args: str) -> _FakeQueryset:
        return self

    def first(self) -> SimpleNamespace | None:
        return self._credential


class _FakeAdapter:
    """记录 ConflictQueryAdapter 三个方法被调用的参数。"""

    def __init__(self) -> None:
        self.cookies_calls: list[object] = []
        self.variant_calls: list[str] = []
        self.build_calls: list[dict[str, str]] = []
        self.client = _FakeClient()

    def load_conflict_cookies(self, credential: object) -> dict[str, str]:
        self.cookies_calls.append(credential)
        return {"ASP.NET_SessionId": "s1"}

    def conflict_name_variants(self, name: str) -> list[str]:
        self.variant_calls.append(name)
        return [name.strip() or name, name]

    def build_conflict_client(self, cookies: dict[str, str]) -> _FakeClient:
        self.build_calls.append(dict(cookies))
        return self.client


class _FakeClient:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.closed = False

    def query_projects(self, name: str) -> list[ConflictProjectRow]:
        self.queries.append(name)
        return [
            ConflictProjectRow(
                project_no="P-1",
                project_name="P-1买卖合同纠纷",
                customer_name="北京某某有限公司",
                status="在办中",
                manager_name="王律师",
                apptype="诉讼",
                relation="原告",
            )
        ]

    def close(self) -> None:
        self.closed = True


def _credential(site_name: str = DEFAULT_SITE_NAME) -> SimpleNamespace:
    return SimpleNamespace(account="user@example.test", password="p", site_name=site_name)


def _run_default_path(
    credential: SimpleNamespace | None,
    *,
    names: list[str] | None = None,
    check_site_name: str | None = None,
) -> tuple[object, _FakeAdapter, _FakeQueryset, MagicMock]:
    queryset = _FakeQueryset(credential)
    adapter = _FakeAdapter()
    create_adapter = MagicMock(return_value=adapter)
    with (
        patch(f"{_SERVICE_MODULE}.AccountCredential.objects", queryset),
        patch(f"{_SERVICE_MODULE}.create_adapter", create_adapter),
    ):
        service = ContractConflictCheckService()
        result = service.check(
            lawyer_id=7,
            names=names or ["北京某某有限公司"],
            side=_PRINCIPAL,
            site_name=check_site_name,
        )
    return result, adapter, queryset, create_adapter


class TestRegistryDefaultPath:
    def test_default_path_uses_registry_adapter_for_all_three_steps(self) -> None:
        credential = _credential()
        result, adapter, queryset, create_adapter = _run_default_path(credential)

        assert queryset.order_by_args == ("-last_login_success_at", "-id")
        assert queryset.filters[-1] == {"site_name__in": [DEFAULT_SITE_NAME]}
        create_adapter.assert_called_once_with(DEFAULT_SITE_NAME, "user@example.test", "p")
        assert adapter.cookies_calls == [credential]
        assert adapter.variant_calls == ["北京某某有限公司"]
        assert adapter.build_calls == [{"ASP.NET_SessionId": "s1"}]
        assert adapter.client.queries == ["北京某某有限公司"]
        assert adapter.client.closed is True
        assert result.verdict is ConflictVerdict.REVIEW  # type: ignore[attr-defined]
        assert result.total == 1  # type: ignore[attr-defined]

    def test_missing_credential_raises_neutral_cookie_missing(self) -> None:
        queryset = _FakeQueryset(None)
        create_adapter = MagicMock()
        with (
            patch(f"{_SERVICE_MODULE}.AccountCredential.objects", queryset),
            patch(f"{_SERVICE_MODULE}.create_adapter", create_adapter),
            pytest.raises(OACookieMissingError) as excinfo,
        ):
            ContractConflictCheckService().check(lawyer_id=7, names=["张三"], side=_PRINCIPAL)

        assert excinfo.value.code == "OA_COOKIE_MISSING"
        assert "账号密码" in str(excinfo.value.message)
        create_adapter.assert_not_called()

    def test_explicit_site_name_filters_credential_and_passes_to_create_adapter(self) -> None:
        credential = _credential(site_name="金诚同达OA")
        result, _adapter, queryset, create_adapter = _run_default_path(credential, check_site_name="金诚同达OA")

        assert queryset.filters[-1] == {"site_name": "金诚同达OA"}
        create_adapter.assert_called_once_with("金诚同达OA", "user@example.test", "p")
        assert result.verdict is ConflictVerdict.REVIEW  # type: ignore[attr-defined]

    def test_blocked_degradation_when_adapter_client_raises_request_error(self) -> None:
        from apps.oa_filing.services.exceptions import OAConflictRequestError

        credential = _credential()
        queryset = _FakeQueryset(credential)
        adapter = _FakeAdapter()
        adapter.client.query_projects = MagicMock(
            side_effect=OAConflictRequestError("利冲接口调用失败：ConnectTimeout")
        )

        with (
            patch(f"{_SERVICE_MODULE}.AccountCredential.objects", queryset),
            patch(f"{_SERVICE_MODULE}.create_adapter", MagicMock(return_value=adapter)),
        ):
            result = ContractConflictCheckService().check(lawyer_id=7, names=["张三"], side=_PRINCIPAL)

        assert result.verdict is ConflictVerdict.UNKNOWN
        assert result.degraded_reason is not None
        assert "ConnectTimeout" in result.degraded_reason
