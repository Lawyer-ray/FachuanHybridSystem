"""``_ensure_oa_site_ready`` 前置校验单测（P1 多律所 OA 隔离）。

覆盖三条真实分支（见 ``apps/oa_filing/services/script_executor_service.py``）：

- 未注册站点 → ``ServiceUnavailableError``（HTTP 503，code ``OA_PLUGIN_UNAVAILABLE``，service_name ``oa_filing``），
  且不应再查凭证表；
- 站点已注册但当前用户无凭证 → ``OACredentialMissingError``（HTTP 400，code ``OA_CREDENTIAL_MISSING``）；
- 有凭证 → 原样返回该凭证，且只按当前用户查找（别人的同站点凭证不得被命中）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from apps.oa_filing.services import script_executor_service as mod
from apps.oa_filing.services.exceptions import OA_CREDENTIAL_MISSING_MESSAGE, OACredentialMissingError
from apps.oa_filing.services.script_executor_service import _ensure_oa_site_ready


def test_unknown_site_raises_503_plugin_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """未知站点：抛 ServiceUnavailableError（handler 翻 503），且不查凭证。"""
    from apps.core.exceptions import ServiceUnavailableError

    calls: list[tuple[Any, str]] = []

    def fake_find(user: Any, site: str) -> Any:
        calls.append((user, site))
        return None

    monkeypatch.setattr(mod, "_find_credential", fake_find)
    with pytest.raises(ServiceUnavailableError) as exc_info:
        _ensure_oa_site_ready(SimpleNamespace(id=1), "不存在的律所OA")

    exc = exc_info.value
    assert exc.code == "OA_PLUGIN_UNAVAILABLE"
    assert exc.service_name == "oa_filing"
    assert "不存在的律所OA" in str(exc.message)
    assert "插件缺失或未注册" in str(exc.message)
    assert calls == [], "未知站点必须在查凭证之前拦住"


def test_registered_site_without_credential_raises_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """站点已注册但无凭证：抛 OACredentialMissingError（400 可读文案）。"""
    user = SimpleNamespace(id=7)
    calls: list[tuple[Any, str]] = []

    def fake_find(u: Any, site: str) -> Any:
        calls.append((u, site))
        return None

    monkeypatch.setattr(mod, "_find_credential", fake_find)
    with pytest.raises(OACredentialMissingError) as exc_info:
        _ensure_oa_site_ready(user, "金诚同达OA")

    exc = exc_info.value
    assert exc.code == "OA_CREDENTIAL_MISSING"
    assert exc.message == OA_CREDENTIAL_MISSING_MESSAGE
    assert calls == [(user, "金诚同达OA")]


def test_returns_credential_found_for_current_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """有凭证：原样返回该凭证，且只把当前用户与站点名传给 _find_credential。"""
    user = SimpleNamespace(id=42)
    credential = SimpleNamespace(id=99, account="dummy", site_name="金诚同达OA")
    calls: list[tuple[Any, str]] = []

    def fake_find(u: Any, site: str) -> Any:
        calls.append((u, site))
        return credential

    monkeypatch.setattr(mod, "_find_credential", fake_find)
    result = _ensure_oa_site_ready(user, "金诚同达OA")

    assert result is credential
    assert calls == [(user, "金诚同达OA")]


@pytest.mark.django_db
def test_only_current_users_credential_is_visible() -> None:
    """真实 ORM：同站点两用户各有凭证，只返回当前用户自己的；无凭证者不被别人的凭证兜底。"""
    from apps.organization.models import AccountCredential
    from apps.testing.factories import LawyerFactory

    owner = LawyerFactory()
    other = LawyerFactory()
    dummy = "pwd"
    owner_cred = AccountCredential.objects.create(
        lawyer=owner, site_name="金诚同达OA", account="owner_acc", password=dummy
    )
    AccountCredential.objects.create(lawyer=other, site_name="金诚同达OA", account="other_acc", password=dummy)
    stranger = LawyerFactory()

    assert _ensure_oa_site_ready(owner, "金诚同达OA").pk == owner_cred.pk
    assert _ensure_oa_site_ready(other, "金诚同达OA").account == "other_acc"
    with pytest.raises(OACredentialMissingError):
        _ensure_oa_site_ready(stranger, "金诚同达OA")
