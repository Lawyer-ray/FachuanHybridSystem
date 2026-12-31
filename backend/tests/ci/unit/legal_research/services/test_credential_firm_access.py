"""凭证归属校验 fail-closed 回归测试（159-be-legal_research-1 / 161-be-legal_research-1）。

修复前 ``task/service.py``、``law_verification_service.py`` 用
``credential.lawyer.law_firm_id != user.law_firm_id`` 做等值比较：
``Lawyer.law_firm`` 允许 NULL，两个未挂律所的账号 ``None == None`` 不触发拒绝，
于是任意 law_firm_id=NULL 的非超管账号显式传 credential_id 就能跨人复用他人
威科/ BARLC 凭证（并可读他人任务）。修复后统一走
``credential_resolver.ensure_credential_firm_access``：非超管任一侧
``law_firm_id`` 为 None 或两者不等一律 403 ``PermissionDenied``。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import PermissionDenied
from apps.legal_research.services.credential_resolver import ensure_credential_firm_access
from apps.legal_research.services.task.service import LegalResearchTaskService, _check_permission


def _user(*, user_id: int = 10, law_firm_id: int | None = 1, is_superuser: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        is_authenticated=True,
        is_superuser=is_superuser,
        law_firm_id=law_firm_id,
        is_admin=False,
    )


def _credential(*, law_firm_id: int | None = 1) -> SimpleNamespace:
    return SimpleNamespace(
        id=6,
        lawyer=SimpleNamespace(law_firm_id=law_firm_id),
        site_name="wkxx",
        url="https://www.wkinfo.com.cn/",
    )


# ── 公共 fail-closed 判断 ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("user_firm_id", "cred_firm_id"),
    [
        (None, None),  # 修复前 NULL == NULL 放行的核心绕过路径
        (None, 1),
        (1, None),
        (1, 2),
    ],
)
def test_ensure_credential_firm_access_rejects_null_or_cross_firm(
    user_firm_id: int | None, cred_firm_id: int | None
) -> None:
    with pytest.raises(PermissionDenied):
        ensure_credential_firm_access(
            user=_user(law_firm_id=user_firm_id),
            credential=_credential(law_firm_id=cred_firm_id),
        )


def test_ensure_credential_firm_access_allows_same_firm_and_superuser() -> None:
    assert ensure_credential_firm_access(user=_user(law_firm_id=7), credential=_credential(law_firm_id=7)) is None
    assert (
        ensure_credential_firm_access(
            user=_user(law_firm_id=None, is_superuser=True),
            credential=_credential(law_firm_id=7),
        )
        is None
    )


def test_ensure_credential_firm_access_rejects_none_user() -> None:
    with pytest.raises(PermissionDenied):
        ensure_credential_firm_access(user=None, credential=_credential())


# ── TaskService.create_task ─────────────────────────────────────────────


def _payload() -> SimpleNamespace:
    return SimpleNamespace(
        keyword="合同纠纷",
        credential_id=6,
        case_summary="测试案情摘要",
        search_url="",
        search_mode=None,
        target_count=3,
        max_candidates=100,
        min_similarity_score=0.9,
        llm_model="",
        llm_scoring_concurrency=5,
    )


@pytest.mark.parametrize(
    ("user_firm_id", "cred_firm_id"),
    [(None, None), (None, 1), (1, None), (1, 2)],
)
def test_create_task_rejects_null_or_cross_firm_credential(user_firm_id: int | None, cred_firm_id: int | None) -> None:
    """修复前 (None, None) 一栏会通过校验并进入建任务（跨人 NULL 绕过）。"""
    model = MagicMock()
    model.objects.select_related.return_value.filter.return_value.first.return_value = _credential(
        law_firm_id=cred_firm_id
    )
    with (
        patch("apps.legal_research.services.task.service._get_account_credential_model", return_value=model),
        pytest.raises(PermissionDenied),
    ):
        LegalResearchTaskService().create_task(payload=_payload(), user=_user(law_firm_id=user_firm_id))


# ── _check_permission（按任务凭证归属读他人任务）─────────────────────────


def test_check_permission_rejects_null_null_credential_owner() -> None:
    """修复前 credential.lawyer.law_firm_id == user.law_firm_id (None == None) 放行。"""
    task = SimpleNamespace(created_by_id=99, credential_id=6, credential=_credential(law_firm_id=None))
    with pytest.raises(PermissionDenied):
        _check_permission(task=task, user=_user(user_id=10, law_firm_id=None))


def test_check_permission_still_allows_creator_and_same_firm() -> None:
    task = SimpleNamespace(created_by_id=99, credential_id=6, credential=_credential(law_firm_id=5))
    assert _check_permission(task=task, user=_user(user_id=99, law_firm_id=None)) is None
    assert _check_permission(task=task, user=_user(user_id=10, law_firm_id=5)) is None


# ── LawVerificationService.check_references ─────────────────────────────


class _FakeCredentialManager:
    def __init__(self, cred: SimpleNamespace) -> None:
        self._cred = cred

    def select_related(self, *_args: object) -> _FakeCredentialManager:
        return self

    def get(self, **_kwargs: object) -> SimpleNamespace:
        return self._cred


def _has_law_verification_plugin() -> bool:
    try:
        import plugins as _plugins
    except ImportError:
        return False
    return callable(getattr(_plugins, "has_law_verification_plugin", None))


@pytest.mark.skipif(not _has_law_verification_plugin(), reason="plugins 子模块不可用")
@pytest.mark.parametrize(
    ("user_firm_id", "cred_firm_id"),
    [(None, None), (1, 2)],
)
def test_law_verification_rejects_null_or_cross_firm_credential(
    user_firm_id: int | None, cred_firm_id: int | None
) -> None:
    from apps.legal_research.services.law_verification_service import LawVerificationService

    cred = _credential(law_firm_id=cred_firm_id)
    with (
        patch("apps.organization.models.AccountCredential") as mock_cred_model,
        pytest.raises(PermissionDenied) as exc_info,
    ):
        mock_cred_model.objects = _FakeCredentialManager(cred)
        LawVerificationService().check_references(
            text="《民法典》第一百四十三条", credential_id=6, user=_user(law_firm_id=user_firm_id)
        )
    assert exc_info.value.code == "CREDENTIAL_FORBIDDEN"


# ── CapabilityService._resolve_credential ───────────────────────────────


def test_capability_resolve_credential_rejects_null_null_firm() -> None:
    from apps.legal_research.services.capability.service import LegalResearchCapabilityService

    service = LegalResearchCapabilityService()
    service._task_service._is_weike_credential = MagicMock(return_value=True)  # type: ignore[method-assign]
    model = MagicMock()
    model.objects.select_related.return_value.filter.return_value.first.return_value = _credential(law_firm_id=None)
    payload = SimpleNamespace(credential_id=6)
    with (
        patch("apps.legal_research.services.capability.service._get_account_credential_model", return_value=model),
        patch("apps.legal_research.services.credential_resolver.resolve_weike_credential_id", return_value=6),
        pytest.raises(PermissionDenied),
    ):
        service._resolve_credential(payload=payload, user=_user(law_firm_id=None))
