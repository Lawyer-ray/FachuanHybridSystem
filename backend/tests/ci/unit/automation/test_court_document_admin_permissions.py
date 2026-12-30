"""法院文书 Admin 删除权限与批量 action 权限校验回归测试（安全审计 036-be-automation-1）。

攻击路径（修复前）：
- A：任意 is_staff（无任何模型权限）直连 `/admin/automation/courtdocument/<id>/delete/` 即可删除
  文书记录；`post_delete` 信号在事务提交后 unlink 物理文件。
- B：仅 `view_courtdocument` 权限的 staff 可在 changelist POST `batch_delete_with_files`，
  批量删库 + 删磁盘文件；`retry_failed_downloads` 可无权限把 FAILED 重置为 PENDING。

修复后：`has_delete_permission` 回到 Django 模型权限判定；三个自定义 action 都声明
`allowed_permissions`（删除类走 delete，写状态/下载类走 change）；`batch_delete_with_files`
入口再做一次纵深校验（无 delete 权限直接 PermissionDenied）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.automation.admin.scraper.court_document_admin import CourtDocumentAdmin
from apps.automation.models import CourtDocument, DocumentDownloadStatus, ScraperTask, ScraperTaskType
from apps.organization.models import Lawyer

_ACTION_BATCH_DELETE = "batch_delete_with_files"
_ACTION_RETRY_FAILED = "retry_failed_downloads"
_ACTION_BATCH_DOWNLOAD = "batch_download_documents"
_ACTION_DELETE_SELECTED = "delete_selected"

_DELETE_ACTION_LABEL = "删除选中的文书（包含文件）"
_RETRY_ACTION_LABEL = "重试失败的下载"


@pytest.fixture
def media_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "media"
    (root / "court_documents").mkdir(parents=True)
    settings.MEDIA_ROOT = str(root)
    return root


@pytest.fixture
def scraper_task(db: Any) -> ScraperTask:
    return ScraperTask.objects.create(task_type=ScraperTaskType.COURT_DOCUMENT, url="https://example.com/task")


@pytest.fixture
def admin_obj() -> CourtDocumentAdmin:
    return CourtDocumentAdmin(CourtDocument, AdminSite())


def _make_document(
    scraper_task: ScraperTask,
    media_root: Path,
    serial: str,
    status: str = DocumentDownloadStatus.FAILED,
) -> tuple[CourtDocument, Path]:
    rel_path = f"court_documents/示例文书-{serial}.pdf"
    file_path = media_root / rel_path
    file_path.write_bytes(b"%PDF-1.4 sample")
    doc = CourtDocument.objects.create(
        scraper_task=scraper_task,
        c_sdbh=f"SD-PERM-{serial}",
        c_stbh=f"ST-PERM-{serial}",
        wjlj=f"https://example.com/doc-{serial}.pdf",
        c_wsbh=f"WS-PERM-{serial}",
        c_wsmc=f"示例文书-{serial}",
        c_fybh="FY-PERM",
        c_fymc="示例法院",
        c_wjgs="pdf",
        dt_cjsj=timezone.now(),
        download_status=status,
        local_file_path=rel_path,
    )
    return doc, file_path


def _grant(user: Lawyer, *codenames: str) -> Lawyer:
    perms = Permission.objects.filter(content_type__app_label="automation", codename__in=codenames)
    assert perms.count() == len(codenames), f"缺少权限: {codenames}"
    user.user_permissions.add(*perms)
    return Lawyer.objects.get(pk=user.pk)


def _staff_with(suffix: str, *codenames: str) -> Lawyer:
    user = Lawyer.objects.create_user(username=f"perm_{suffix}", password="sample-pass-only", is_staff=True)
    return _grant(user, *codenames) if codenames else user


def _login(user: Lawyer) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _changefilter_request(user: Lawyer) -> Any:
    request = RequestFactory().get("/admin/automation/courtdocument/")
    request.user = Lawyer.objects.get(pk=user.pk)
    return request


def _action_post_data(action_name: str, doc_ids: list[int]) -> dict[str, Any]:
    return {
        "action": action_name,
        "index": "0",
        "_selected_action": [str(pk) for pk in doc_ids],
    }


@pytest.mark.django_db
class TestCourtDocumentAdminActionPermissions:
    """路径 B：仅 view 权限 staff 看不到也执行不了写/删 action。"""

    def test_view_only_staff_actions_exclude_delete_and_write_actions(
        self, admin_obj: CourtDocumentAdmin, media_root: Path
    ) -> None:
        staff = _staff_with("view_only", "view_courtdocument")
        actions = admin_obj.get_actions(_changefilter_request(staff))
        assert _ACTION_BATCH_DELETE not in actions
        assert _ACTION_DELETE_SELECTED not in actions
        assert _ACTION_RETRY_FAILED not in actions
        assert _ACTION_BATCH_DOWNLOAD not in actions

    def test_delete_permission_staff_sees_delete_actions(self, admin_obj: CourtDocumentAdmin, media_root: Path) -> None:
        staff = _staff_with("delete_view", "view_courtdocument", "delete_courtdocument")
        actions = admin_obj.get_actions(_changefilter_request(staff))
        assert _ACTION_BATCH_DELETE in actions
        assert _ACTION_DELETE_SELECTED in actions
        # 无 change 权限：不改状态的 action 仍被过滤
        assert _ACTION_RETRY_FAILED not in actions

    def test_change_permission_staff_sees_write_actions_but_not_delete_actions(
        self, admin_obj: CourtDocumentAdmin, media_root: Path
    ) -> None:
        staff = _staff_with("change_only", "change_courtdocument")
        actions = admin_obj.get_actions(_changefilter_request(staff))
        assert _ACTION_RETRY_FAILED in actions
        assert _ACTION_BATCH_DOWNLOAD in actions
        assert _ACTION_BATCH_DELETE not in actions
        assert _ACTION_DELETE_SELECTED not in actions

    def test_view_only_staff_changelist_hides_privileged_action_options(
        self, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, _ = _make_document(scraper_task, media_root, "01")
        staff = _staff_with("view_html", "view_courtdocument")
        client = _login(staff)

        response = client.get(reverse("admin:automation_courtdocument_changelist"), HTTP_HOST="localhost")

        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert _DELETE_ACTION_LABEL not in html
        assert _RETRY_ACTION_LABEL not in html
        assert str(doc.pk) in html  # 仍可查看列表

    def test_view_only_staff_post_batch_delete_keeps_record_and_file(
        self, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "02")
        staff = _staff_with("view_post_del", "view_courtdocument")
        client = _login(staff)

        response = client.post(
            reverse("admin:automation_courtdocument_changelist"),
            _action_post_data(_ACTION_BATCH_DELETE, [doc.pk]),
            HTTP_HOST="localhost",
        )

        assert response.status_code in (200, 302)
        assert CourtDocument.objects.filter(pk=doc.pk).exists(), "仅 view 权限 staff 的批量删除 action 不应生效"
        assert file_path.exists(), "仅 view 权限 staff 的批量删除 action 不应删文件"

    def test_view_only_staff_post_delete_selected_keeps_record_and_file(
        self, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "03")
        staff = _staff_with("view_post_sel", "view_courtdocument")
        client = _login(staff)

        client.post(
            reverse("admin:automation_courtdocument_changelist"),
            {**_action_post_data(_ACTION_DELETE_SELECTED, [doc.pk]), "post": "yes"},
            HTTP_HOST="localhost",
        )

        assert CourtDocument.objects.filter(pk=doc.pk).exists()
        assert file_path.exists()

    def test_view_only_staff_post_retry_failed_keeps_failed_status(
        self, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, _ = _make_document(scraper_task, media_root, "04", status=DocumentDownloadStatus.FAILED)
        staff = _staff_with("view_post_retry", "view_courtdocument")
        client = _login(staff)

        client.post(
            reverse("admin:automation_courtdocument_changelist"),
            _action_post_data(_ACTION_RETRY_FAILED, [doc.pk]),
            HTTP_HOST="localhost",
        )

        doc.refresh_from_db()
        assert doc.download_status == DocumentDownloadStatus.FAILED, "仅 view 权限 staff 不应重置失败下载状态"

    def test_batch_delete_action_entry_raises_permission_denied_without_delete_perm(
        self, admin_obj: CourtDocumentAdmin, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "05")
        staff = _staff_with("entry_guard", "view_courtdocument")
        request = RequestFactory().post("/admin/automation/courtdocument/")
        request.user = staff

        with pytest.raises(PermissionDenied):
            admin_obj.batch_delete_with_files(request, CourtDocument.objects.filter(pk=doc.pk))

        assert CourtDocument.objects.filter(pk=doc.pk).exists()
        assert file_path.exists()

    def test_delete_permission_staff_batch_delete_removes_record_and_file(
        self, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "06")
        staff = _staff_with("del_batch", "view_courtdocument", "delete_courtdocument")
        client = _login(staff)

        response = client.post(
            reverse("admin:automation_courtdocument_changelist"),
            _action_post_data(_ACTION_BATCH_DELETE, [doc.pk]),
            HTTP_HOST="localhost",
        )

        assert response.status_code in (200, 302)
        assert not CourtDocument.objects.filter(pk=doc.pk).exists(), "有 delete 权限的 staff 应能批量删除记录"
        assert not file_path.exists(), "有 delete 权限的 staff 批量删除应同时清理物理文件"

    def test_change_permission_staff_retry_failed_resets_to_pending(
        self, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, _ = _make_document(scraper_task, media_root, "07", status=DocumentDownloadStatus.FAILED)
        staff = _staff_with("chg_retry", "change_courtdocument")
        client = _login(staff)

        client.post(
            reverse("admin:automation_courtdocument_changelist"),
            _action_post_data(_ACTION_RETRY_FAILED, [doc.pk]),
            HTTP_HOST="localhost",
        )

        doc.refresh_from_db()
        assert doc.download_status == DocumentDownloadStatus.PENDING


@pytest.mark.django_db
class TestCourtDocumentAdminSingleDeletePermissions:
    """路径 A：无模型权限 staff 直连 delete URL 必须 403；有 delete 权限 / superuser 可删。"""

    def test_no_model_perm_staff_delete_url_get_forbidden(self, scraper_task: ScraperTask, media_root: Path) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "11")
        staff = _staff_with("no_perm_get")
        client = _login(staff)

        response = client.get(
            reverse("admin:automation_courtdocument_delete", args=[doc.pk]),
            HTTP_HOST="localhost",
        )

        assert response.status_code == 403
        assert CourtDocument.objects.filter(pk=doc.pk).exists()
        assert file_path.exists()

    def test_no_model_perm_staff_delete_url_post_forbidden(self, scraper_task: ScraperTask, media_root: Path) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "12")
        staff = _staff_with("no_perm_post")
        client = _login(staff)

        response = client.post(
            reverse("admin:automation_courtdocument_delete", args=[doc.pk]),
            {"post": "yes"},
            HTTP_HOST="localhost",
        )

        assert response.status_code == 403
        assert CourtDocument.objects.filter(pk=doc.pk).exists(), "无模型权限 staff 直连 delete URL 不应删记录"
        assert file_path.exists(), "无模型权限 staff 直连 delete URL 不应删物理文件"

    def test_view_or_change_only_staff_has_delete_permission_false(
        self, admin_obj: CourtDocumentAdmin, scraper_task: ScraperTask, media_root: Path
    ) -> None:
        doc, _ = _make_document(scraper_task, media_root, "13")
        for suffix, codename in (("has_del_view", "view_courtdocument"), ("has_del_change", "change_courtdocument")):
            staff = _staff_with(suffix, codename)
            request = RequestFactory().get("/admin/automation/courtdocument/")
            request.user = staff
            assert admin_obj.has_delete_permission(request, doc) is False
            assert admin_obj.has_delete_permission(request) is False

    def test_delete_permission_staff_can_delete_record_and_file(
        self, scraper_task: ScraperTask, media_root: Path, django_capture_on_commit_callbacks: Any
    ) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "14")
        staff = _staff_with("del_single", "view_courtdocument", "delete_courtdocument")
        client = _login(staff)

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(
                reverse("admin:automation_courtdocument_delete", args=[doc.pk]),
                {"post": "yes"},
                HTTP_HOST="localhost",
            )

        assert response.status_code == 302
        assert not CourtDocument.objects.filter(pk=doc.pk).exists()
        assert not file_path.exists()

    def test_superuser_can_delete_record_and_file(
        self, scraper_task: ScraperTask, media_root: Path, django_capture_on_commit_callbacks: Any
    ) -> None:
        doc, file_path = _make_document(scraper_task, media_root, "15")
        superuser = Lawyer.objects.create_superuser(username="perm_superuser", password="sample-pass-only")
        client = _login(superuser)

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(
                reverse("admin:automation_courtdocument_delete", args=[doc.pk]),
                {"post": "yes"},
                HTTP_HOST="localhost",
            )

        assert response.status_code == 302
        assert not CourtDocument.objects.filter(pk=doc.pk).exists()
        assert not file_path.exists()
