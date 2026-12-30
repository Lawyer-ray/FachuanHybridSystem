"""案件文件夹绑定云存储账号越权回归（安全审计 093-be-core-2）。

覆盖服务层管理员纵深：非管理员解析/绑定/删除云存储账号均 PermissionDenied，
本地绑定与管理员云绑定行为不变；核心 CRUD 服务带 user 时同样拦截。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from apps.cases.models import CaseAssignment, CaseFolderBinding
from apps.cases.services.material.folder_scan_service import CaseFolderScanService
from apps.cases.services.template.folder_binding_service import CaseFolderBindingService
from apps.cloud_storage.models import CloudStorageAccount
from apps.core.exceptions import PermissionDenied, ValidationException
from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService
from apps.core.security.access_context import AccessContext
from apps.organization.models import LawFirm, Lawyer
from apps.testing.factories import CaseFactory


def _plain_user() -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, is_admin=False, is_superuser=False)


def _admin_user() -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, is_admin=True, is_superuser=False)


@pytest.fixture
def firm(db: None) -> LawFirm:
    return LawFirm.objects.create(name="占位律所")


@pytest.fixture
def plain_lawyer(db: None, firm: LawFirm) -> Lawyer:
    return Lawyer.objects.create_user(
        username="authz_plain_lawyer",
        password="testpass123",  # pragma: allowlist secret
        law_firm=firm,
    )


@pytest.fixture
def cloud_account(db: None) -> CloudStorageAccount:
    return CloudStorageAccount.objects.create(
        name="占位云存储账号", storage_type=CloudStorageAccount.StorageType.WEBDAV, is_active=True
    )


def _case_for(lawyer: Lawyer):
    case = CaseFactory()
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    return case


class TestCrudServiceCloudDefense:
    def test_non_admin_cloud_binding_rejected_before_owner_lookup(self) -> None:
        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        svc._require_owner = MagicMock()

        with pytest.raises(PermissionDenied) as exc_info:
            svc.create_binding(
                owner_id=1,
                folder_path="/cloud/占位目录",
                storage_type="webdav",
                storage_account="acc",
                user=_plain_user(),
            )

        assert exc_info.value.code == "PERMISSION_DENIED"
        svc._require_owner.assert_not_called()

    @pytest.mark.django_db
    def test_non_admin_local_binding_still_reaches_owner_lookup(self) -> None:
        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        svc.validate_folder_path = MagicMock(return_value=(False, "invalid"))
        svc._require_owner = MagicMock(side_effect=PermissionDenied("owner lookup"))

        with pytest.raises(PermissionDenied, match="owner lookup"):
            svc.create_binding(owner_id=1, folder_path="/tmp/占位", storage_type="local", user=_plain_user())

        svc._require_owner.assert_called_once()


@pytest.mark.django_db
class TestCaseFolderBindingServiceCloudAuthz:
    def test_resolve_storage_account_rejects_non_admin(self, cloud_account: CloudStorageAccount) -> None:
        svc = CaseFolderBindingService()
        with pytest.raises(PermissionDenied) as exc_info:
            svc.resolve_storage_account(cloud_account.id, "webdav", user=_plain_user())
        assert exc_info.value.code == "PERMISSION_DENIED"

    def test_resolve_storage_account_allows_admin(self, cloud_account: CloudStorageAccount) -> None:
        svc = CaseFolderBindingService()
        assert svc.resolve_storage_account(cloud_account.id, "webdav", user=_admin_user()) == cloud_account

    def test_resolve_storage_account_admin_missing_or_disabled_raises_validation(
        self, cloud_account: CloudStorageAccount
    ) -> None:
        svc = CaseFolderBindingService()
        with pytest.raises(ValidationException) as exc_info:
            svc.resolve_storage_account(999999, "webdav", user=_admin_user())
        assert exc_info.value.code == "STORAGE_ACCOUNT_NOT_FOUND"

        cloud_account.is_active = False
        cloud_account.save(update_fields=["is_active"])
        with pytest.raises(ValidationException):
            svc.resolve_storage_account(cloud_account.id, "webdav", user=_admin_user())

    def test_create_binding_ctx_rejects_non_admin_cloud(
        self, plain_lawyer: Lawyer, cloud_account: CloudStorageAccount
    ) -> None:
        case = _case_for(plain_lawyer)
        svc = CaseFolderBindingService()
        ctx = AccessContext(user=plain_lawyer, org_access=None, perm_open_access=False)

        with pytest.raises(PermissionDenied) as exc_info:
            svc.create_binding_ctx(
                case_id=case.id,
                folder_path="/cloud/占位目录",
                ctx=ctx,
                storage_type="webdav",
                storage_account=cloud_account,
            )

        assert exc_info.value.code == "PERMISSION_DENIED"
        assert not CaseFolderBinding.objects.filter(case_id=case.id).exists()

    def test_create_binding_ctx_allows_admin_cloud(
        self, firm: LawFirm, cloud_account: CloudStorageAccount
    ) -> None:
        case = CaseFactory()
        admin = Lawyer.objects.create_user(
            username="authz_admin_lawyer",
            password="testpass123",  # pragma: allowlist secret
            is_admin=True,
            law_firm=firm,
        )
        CaseAssignment.objects.create(case=case, lawyer=admin)
        svc = CaseFolderBindingService()
        ctx = AccessContext(user=admin, org_access=None, perm_open_access=False)

        binding = svc.create_binding_ctx(
            case_id=case.id,
            folder_path="/cloud/占位目录",
            ctx=ctx,
            storage_type="webdav",
            storage_account=cloud_account,
        )

        assert binding.storage_type == "webdav"
        assert binding.storage_account_id == cloud_account.id

    def test_create_binding_ctx_allows_non_admin_local(self, plain_lawyer: Lawyer, tmp_path) -> None:
        from django.test import override_settings

        target = tmp_path / "本地卷宗"
        target.mkdir()
        case = _case_for(plain_lawyer)
        svc = CaseFolderBindingService()
        ctx = AccessContext(user=plain_lawyer, org_access=None, perm_open_access=False)

        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]):
            binding = svc.create_binding_ctx(
                case_id=case.id, folder_path=str(target), ctx=ctx, storage_type="local"
            )

        assert binding.storage_type == "local"
        assert binding.folder_path == str(target)

    def test_delete_binding_ctx_rejects_non_admin_cloud(
        self, plain_lawyer: Lawyer, cloud_account: CloudStorageAccount
    ) -> None:
        case = _case_for(plain_lawyer)
        binding = CaseFolderBinding.objects.create(
            case=case, folder_path="/cloud/占位目录", storage_type="webdav", storage_account=cloud_account
        )
        svc = CaseFolderBindingService()
        ctx = AccessContext(user=plain_lawyer, org_access=None, perm_open_access=False)

        with pytest.raises(PermissionDenied):
            svc.delete_binding_ctx(case_id=case.id, ctx=ctx)

        assert CaseFolderBinding.objects.filter(id=binding.id).exists()

    def test_delete_binding_ctx_allows_admin_cloud(
        self, firm: LawFirm, cloud_account: CloudStorageAccount
    ) -> None:
        case = CaseFactory()
        admin = Lawyer.objects.create_user(
            username="authz_del_admin",
            password="testpass123",  # pragma: allowlist secret
            is_admin=True,
            law_firm=firm,
        )
        CaseAssignment.objects.create(case=case, lawyer=admin)
        binding = CaseFolderBinding.objects.create(
            case=case, folder_path="/cloud/占位目录", storage_type="webdav", storage_account=cloud_account
        )
        svc = CaseFolderBindingService()
        ctx = AccessContext(user=admin, org_access=None, perm_open_access=False)

        assert svc.delete_binding_ctx(case_id=case.id, ctx=ctx) is True
        assert not CaseFolderBinding.objects.filter(id=binding.id).exists()

    def test_delete_binding_ctx_allows_non_admin_local(self, plain_lawyer: Lawyer, tmp_path) -> None:
        target = tmp_path / "本地卷宗"
        target.mkdir()
        case = _case_for(plain_lawyer)
        binding = CaseFolderBinding.objects.create(case=case, folder_path=str(target), storage_type="local")
        svc = CaseFolderBindingService()
        ctx = AccessContext(user=plain_lawyer, org_access=None, perm_open_access=False)

        assert svc.delete_binding_ctx(case_id=case.id, ctx=ctx) is True
        assert not CaseFolderBinding.objects.filter(id=binding.id).exists()


@pytest.mark.django_db
class TestFolderScanBindingStorageType:
    def test_returns_local_when_unbound_or_local(self, tmp_path) -> None:
        case = CaseFactory()
        svc = CaseFolderScanService()
        assert svc.get_binding_storage_type(case_id=case.id) == "local"

        target = tmp_path / "本地卷宗"
        target.mkdir()
        CaseFolderBinding.objects.create(case=case, folder_path=str(target), storage_type="local")
        assert svc.get_binding_storage_type(case_id=case.id) == "local"

    def test_returns_cloud_type_when_bound(self, cloud_account: CloudStorageAccount) -> None:
        case = CaseFactory()
        CaseFolderBinding.objects.create(
            case=case, folder_path="/cloud/占位目录", storage_type="webdav", storage_account=cloud_account
        )
        assert CaseFolderScanService().get_binding_storage_type(case_id=case.id) == "webdav"
