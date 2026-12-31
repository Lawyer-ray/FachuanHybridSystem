"""第二波安全审计（151/152-be-image_rotation）回归：导出路径归属、随机文件名、信号清理边界。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest


class TestJobExportStoragePaths:
    def test_job_export_rel_path_contains_job_id(self) -> None:
        from apps.image_rotation.services.storage import job_export_rel_path

        rel = job_export_rel_path("11111111-1111-1111-1111-111111111111", "x.pdf")
        assert rel == "image_rotation/jobs/11111111-1111-1111-1111-111111111111/exports/x.pdf"

    def test_pdf_filename_has_random_suffix(self) -> None:
        """152-be-image_rotation-1：PDF 文件名不能只有秒级时间戳（可按时间枚举）。"""
        from apps.image_rotation.services.storage import build_pdf_filename

        name = build_pdf_filename()
        assert re.fullmatch(r"rotated_pages_\d{8}_\d{6}_[0-9a-f]{8}\.pdf", name), name

    def test_pdf_filenames_do_not_collide_in_same_second(self) -> None:
        from apps.image_rotation.services.storage import build_pdf_filename

        names = {build_pdf_filename() for _ in range(50)}
        assert len(names) == 50


class TestGeneratePdfZipsIntoJobDir:
    def test_generate_pdf_with_job_id_uses_job_exports_dir(self, tmp_path: Any) -> None:
        from django.test import override_settings

        from apps.image_rotation.services.export import pdf_exporter

        job_id = "22222222-2222-2222-2222-222222222222"
        with (
            override_settings(MEDIA_ROOT=str(tmp_path)),
            pytest.MonkeyPatch.context() as mp,
        ):
            mp.setattr(pdf_exporter, "_create_pdf_from_images", lambda images: b"%PDF-fake")
            url = pdf_exporter.generate_pdf(processed_images=[(b"x", 0)], job_id=job_id)
        assert url is not None
        assert f"/media/image_rotation/jobs/{job_id}/exports/" in url
        assert url.endswith(".pdf")
        rel = url.removeprefix("/media/")
        assert (tmp_path / rel).is_file()

    def test_generate_zip_with_job_id_uses_job_exports_dir(self, tmp_path: Any) -> None:
        from django.test import override_settings

        from apps.image_rotation.services.export import zip_exporter

        job_id = "33333333-3333-3333-3333-333333333333"
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            url = zip_exporter.generate_zip(processed_images=[("a.jpg", b"data", "jpeg")], job_id=job_id)
        assert f"/media/image_rotation/jobs/{job_id}/exports/" in url
        rel = url.removeprefix("/media/")
        assert (tmp_path / rel).is_file()


class TestJobDeleteCleanupBoundary:
    """152-be-image_rotation-2：删除任务只清理本任务目录内文件，不得 unlink 他人导出。"""

    def test_cleanup_does_not_unlink_other_job_export(self, tmp_path: Any) -> None:
        from django.test import override_settings

        from apps.image_rotation import signals
        from apps.image_rotation.models import ImageRotationJob

        other = tmp_path / "image_rotation" / "jobs" / "other-job" / "exports" / "victim.pdf"
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_bytes(b"victim")
        flat = tmp_path / "image_rotation" / "rotated_pages_20260101_000000.pdf"
        flat.parent.mkdir(parents=True, exist_ok=True)
        flat.write_bytes(b"flat")

        job = ImageRotationJob(id="44444444-4444-4444-4444-444444444444")
        job.export_pdf_url = "/media/image_rotation/jobs/other-job/exports/victim.pdf"
        job.export_zip_url = "/media/image_rotation/rotated_pages_20260101_000000.pdf"

        with override_settings(MEDIA_ROOT=str(tmp_path)):
            # 直接调用 on_commit 回调逻辑：临时替换 transaction.on_commit 立即执行
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(signals.transaction, "on_commit", lambda fn: fn())
                signals._cleanup_job_files(ImageRotationJob, job)

        assert other.exists(), "不得删除其他任务的导出文件"
        assert flat.exists(), "不得按 flat URL 字符串直接 unlink 文件"

    def test_cleanup_removes_own_job_dir(self, tmp_path: Any) -> None:
        from django.test import override_settings

        from apps.image_rotation import signals
        from apps.image_rotation.models import ImageRotationJob

        job_id = "55555555-5555-5555-5555-555555555555"
        own_export = tmp_path / "image_rotation" / "jobs" / job_id / "exports" / "a.pdf"
        own_export.parent.mkdir(parents=True, exist_ok=True)
        own_export.write_bytes(b"own")

        job = ImageRotationJob(id=job_id)
        job.export_pdf_url = f"/media/image_rotation/jobs/{job_id}/exports/a.pdf"
        job.export_zip_url = ""

        with override_settings(MEDIA_ROOT=str(tmp_path)):
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(signals.transaction, "on_commit", lambda fn: fn())
                signals._cleanup_job_files(ImageRotationJob, job)

        assert not (tmp_path / "image_rotation" / "jobs" / job_id).exists()


@pytest.mark.django_db
class TestFlatExportMediaAclTightened:
    """152-be-image_rotation-1：flat 导出不能再凭 export_*_url 反查归属放行（仅管理员）。"""

    def _decision(self, user: Any, rel: str) -> Any:
        from django.test import RequestFactory

        from apiSystem.media_acl import authorize_media_access

        request = RequestFactory().get(f"/media/{rel}")
        request.user = user
        return authorize_media_access(
            request=request,
            user=user,
            rel_path=rel,
            abs_path=Path("/tmp") / rel,
        )

    def test_flat_export_owner_denied(self) -> None:
        from apps.image_rotation.models import ImageRotationJob
        from apps.organization.models import LawFirm, Lawyer

        firm = LawFirm.objects.create(name="ACL-imgrot-律所-1")
        owner = Lawyer.objects.create_user(username="acl_imgrot_owner", password=None, law_firm=firm)
        rel = "image_rotation/rotated_pages_20260101_000000.pdf"
        ImageRotationJob.objects.create(created_by=owner, export_pdf_url=f"/media/{rel}")

        decision = self._decision(owner, rel)
        assert decision.allowed is False
        assert decision.reason == "image_rotation_legacy_denied"

    def test_flat_export_admin_allowed(self) -> None:
        from apps.image_rotation.models import ImageRotationJob
        from apps.organization.models import LawFirm, Lawyer

        firm = LawFirm.objects.create(name="ACL-imgrot-律所-2")
        admin = Lawyer.objects.create_user(username="acl_imgrot_admin", password=None, law_firm=firm)
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        rel = "image_rotation/rotated_pages_20260101_000001.pdf"
        ImageRotationJob.objects.create(created_by=admin, export_pdf_url=f"/media/{rel}")

        decision = self._decision(admin, rel)
        assert decision.allowed is True

    def test_job_scoped_export_owner_allowed_other_denied(self) -> None:
        from apps.image_rotation.models import ImageRotationJob
        from apps.organization.models import LawFirm, Lawyer

        firm = LawFirm.objects.create(name="ACL-imgrot-律所-3")
        owner = Lawyer.objects.create_user(username="acl_imgrot_o2", password=None, law_firm=firm)
        stranger = Lawyer.objects.create_user(username="acl_imgrot_s2", password=None, law_firm=firm)
        job = ImageRotationJob.objects.create(created_by=owner)
        rel = f"image_rotation/jobs/{job.id}/exports/x.pdf"

        assert self._decision(owner, rel).allowed is True
        assert self._decision(stranger, rel).allowed is False
