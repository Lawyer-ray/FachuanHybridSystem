"""Targeted tests for CourtDocumentAdminService covering batch operations, stats, cleanup."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.automation.models import CourtDocument, DocumentDownloadStatus, ScraperTask, ScraperTaskType
from apps.automation.services.admin.court_document_admin_service import CourtDocumentAdminService
from apps.core.exceptions import BusinessException, ValidationException

# ── Fixtures ───────────────────────────────────────────────────────


@pytest.fixture
def service():
    return CourtDocumentAdminService()


@pytest.fixture
def scraper_task(db):
    return ScraperTask.objects.create(
        task_type=ScraperTaskType.COURT_DOCUMENT,
        url="https://example.com",
    )


@pytest.fixture
def pending_doc(scraper_task):
    return CourtDocument.objects.create(
        scraper_task=scraper_task,
        c_sdbh="SD001",
        c_stbh="ST001",
        wjlj="https://example.com/doc1.pdf",
        c_wsbh="WS001",
        c_wsmc="测试文书1",
        c_fybh="FY001",
        c_fymc="测试法院",
        c_wjgs="pdf",
        dt_cjsj=timezone.now(),
        download_status=DocumentDownloadStatus.PENDING,
    )


@pytest.fixture
def failed_doc(scraper_task):
    return CourtDocument.objects.create(
        scraper_task=scraper_task,
        c_sdbh="SD002",
        c_stbh="ST002",
        wjlj="https://example.com/doc2.pdf",
        c_wsbh="WS002",
        c_wsmc="测试文书2",
        c_fybh="FY001",
        c_fymc="测试法院",
        c_wjgs="pdf",
        dt_cjsj=timezone.now(),
        download_status=DocumentDownloadStatus.FAILED,
        error_message="下载失败",
    )


@pytest.fixture
def success_doc(scraper_task, tmp_path):
    file_path = tmp_path / "doc3.pdf"
    file_path.write_bytes(b"test content")
    return CourtDocument.objects.create(
        scraper_task=scraper_task,
        c_sdbh="SD003",
        c_stbh="ST003",
        wjlj="https://example.com/doc3.pdf",
        c_wsbh="WS003",
        c_wsmc="测试文书3",
        c_fybh="FY002",
        c_fymc="另一个法院",
        c_wjgs="pdf",
        dt_cjsj=timezone.now(),
        download_status=DocumentDownloadStatus.SUCCESS,
        local_file_path=str(file_path),
        file_size=12,
    )


# ── batch_download_documents ──────────────────────────────────────


@pytest.mark.django_db
class TestBatchDownloadDocuments:
    def test_empty_ids_raises(self, service):
        with pytest.raises(ValidationException, match="没有选中任何文书"):
            service.batch_download_documents([])

    def test_not_implemented_raises_and_keeps_pending_status(self, service, pending_doc):
        with pytest.raises(ValidationException, match="批量下载暂未接入"):
            service.batch_download_documents([pending_doc.id])
        pending_doc.refresh_from_db()
        assert pending_doc.download_status == DocumentDownloadStatus.PENDING

    def test_not_implemented_raises_and_keeps_failed_status(self, service, failed_doc):
        with pytest.raises(ValidationException, match="批量下载暂未接入"):
            service.batch_download_documents([failed_doc.id])
        failed_doc.refresh_from_db()
        assert failed_doc.download_status == DocumentDownloadStatus.FAILED

    def test_nonexistent_ids_raise(self, service):
        with pytest.raises(ValidationException, match="批量下载暂未接入"):
            service.batch_download_documents([999999])


# ── batch_delete_documents ────────────────────────────────────────


@pytest.mark.django_db
class TestBatchDeleteDocuments:
    def test_empty_ids_raises(self, service):
        with pytest.raises(ValidationException, match="没有选中任何文书"):
            service.batch_delete_documents([])

    def test_nonexistent_raises(self, service):
        with pytest.raises((ValidationException, BusinessException)):
            service.batch_delete_documents([999999])

    def test_nonexistent_id_keeps_no_documents_found_code(self, service):
        """不存在的 id 必须原样透传 ValidationException(NO_DOCUMENTS_FOUND)，不得被宽 except 改写成 BATCH_DELETE_FAILED。"""
        with pytest.raises(ValidationException) as exc_info:
            service.batch_delete_documents([999999])
        assert exc_info.value.code == "NO_DOCUMENTS_FOUND"

    def test_deletes_records(self, service, pending_doc, failed_doc):
        result = service.batch_delete_documents([pending_doc.id, failed_doc.id])
        assert result["deleted_records"] == 2
        assert result["deleted_files"] == 0
        assert CourtDocument.objects.count() == 0

    def test_deletes_with_files(self, service, success_doc, tmp_path):
        file_path = Path(success_doc.local_file_path)
        assert file_path.exists()
        result = service.batch_delete_documents([success_doc.id], delete_files=True)
        assert result["deleted_records"] == 1
        assert result["deleted_files"] == 1
        assert not file_path.exists()

    def test_delete_files_handles_missing(self, service, pending_doc):
        pending_doc.local_file_path = "/nonexistent/path/file.pdf"
        pending_doc.save()
        result = service.batch_delete_documents([pending_doc.id], delete_files=True)
        assert result["deleted_records"] == 1
        assert result["deleted_files"] == 0


# ── get_document_statistics ───────────────────────────────────────


@pytest.mark.django_db
class TestGetDocumentStatistics:
    def test_empty_queryset(self, service):
        result = service.get_document_statistics()
        assert result["total_documents"] == 0
        assert isinstance(result["status_stats"], dict)
        assert isinstance(result["court_stats"], list)
        assert isinstance(result["format_stats"], list)
        assert isinstance(result["date_stats"], list)

    def test_with_documents(self, service, pending_doc, failed_doc, success_doc):
        result = service.get_document_statistics()
        assert result["total_documents"] == 3
        assert result["status_stats"][DocumentDownloadStatus.PENDING]["count"] == 1
        assert result["status_stats"][DocumentDownloadStatus.SUCCESS]["count"] == 1
        assert result["status_stats"][DocumentDownloadStatus.FAILED]["count"] == 1

    def test_with_custom_queryset(self, service, pending_doc, failed_doc, success_doc):
        qs = CourtDocument.objects.filter(download_status=DocumentDownloadStatus.PENDING)
        result = service.get_document_statistics(queryset=qs)
        assert result["total_documents"] == 1

    def test_court_stats_present(self, service, pending_doc, success_doc):
        result = service.get_document_statistics()
        assert len(result["court_stats"]) > 0

    def test_format_stats_present(self, service, pending_doc):
        result = service.get_document_statistics()
        assert len(result["format_stats"]) > 0

    def test_date_stats_length(self, service, pending_doc):
        result = service.get_document_statistics()
        assert len(result["date_stats"]) == 30

    def test_date_stats_axis_anchored_to_local_date_in_early_morning_window(self, service, pending_doc, monkeypatch):
        """本地 00:00-08:00 窗口内，日期轴末位必须是本地当天，且桶内计数不丢（UTC 日与本地日相差一天）。"""
        app_tz = ZoneInfo("Asia/Shanghai")
        # created_at = 本地 2026-12-20 01:00（= UTC 2026-12-19 17:00）
        CourtDocument.objects.filter(pk=pending_doc.pk).update(created_at=datetime(2026, 12, 20, 1, 0, tzinfo=app_tz))
        # now = 本地 2026-12-20 03:00（= UTC 2026-12-19 19:00）
        fixed_now = datetime(2026, 12, 20, 3, 0, tzinfo=app_tz).astimezone(UTC)
        monkeypatch.setattr(timezone, "now", lambda: fixed_now)

        result = service.get_document_statistics()

        date_stats = result["date_stats"]
        assert date_stats[-1]["date"] == "12-20"
        assert date_stats[-1]["total"] == 1
        assert sum(item["total"] for item in date_stats) == result["total_documents"]

    def test_file_size_stats(self, service, success_doc):
        result = service.get_document_statistics()
        assert result["file_size_stats"]["count"] == 1
        assert result["file_size_stats"]["total_size"] == 12


# ── retry_failed_downloads ────────────────────────────────────────


@pytest.mark.django_db
class TestRetryFailedDownloads:
    def test_no_failed_returns_zero(self, service, pending_doc):
        result = service.retry_failed_downloads()
        assert result["retried_count"] == 0

    def test_retries_all_failed(self, service, failed_doc):
        result = service.retry_failed_downloads()
        assert result["retried_count"] == 1
        failed_doc.refresh_from_db()
        assert failed_doc.download_status == DocumentDownloadStatus.PENDING
        assert failed_doc.error_message == ""

    def test_retries_specific_ids(self, service, failed_doc, scraper_task):
        another_failed = CourtDocument.objects.create(
            scraper_task=scraper_task,
            c_sdbh="SD010",
            c_stbh="ST010",
            wjlj="https://example.com/doc10.pdf",
            c_wsbh="WS010",
            c_wsmc="测试文书10",
            c_fybh="FY001",
            c_fymc="测试法院",
            c_wjgs="pdf",
            dt_cjsj=timezone.now(),
            download_status=DocumentDownloadStatus.FAILED,
        )
        result = service.retry_failed_downloads(document_ids=[failed_doc.id])
        assert result["retried_count"] == 1
        another_failed.refresh_from_db()
        assert another_failed.download_status == DocumentDownloadStatus.FAILED


# ── get_download_progress ─────────────────────────────────────────


@pytest.mark.django_db
class TestGetDownloadProgress:
    def test_empty(self, service):
        result = service.get_download_progress()
        assert result["total"] == 0
        assert result["progress_percentage"] == 0

    def test_with_documents(self, service, pending_doc, failed_doc, success_doc):
        result = service.get_download_progress()
        assert result["total"] == 3
        assert result["pending"] == 1
        assert result["success"] == 1
        assert result["failed"] == 1
        assert result["downloading"] == 0

    def test_with_task_filter(self, service, pending_doc, success_doc, scraper_task):
        other_task = ScraperTask.objects.create(
            task_type=ScraperTaskType.COURT_DOCUMENT, url="https://example.com/other"
        )
        CourtDocument.objects.create(
            scraper_task=other_task,
            c_sdbh="SD999",
            c_stbh="ST999",
            wjlj="https://example.com/doc999.pdf",
            c_wsbh="WS999",
            c_wsmc="其他文书",
            c_fybh="FY001",
            c_fymc="测试法院",
            c_wjgs="pdf",
            dt_cjsj=timezone.now(),
        )
        result = service.get_download_progress(task_id=scraper_task.id)
        assert result["total"] == 2
        assert result["task_id"] == scraper_task.id


# ── cleanup_orphaned_files ────────────────────────────────────────


def _age_file(path: Path) -> None:
    """把文件 mtime 拨到 3 天前，避免 min_age_hours=24 把它当成「刚写入」跳过。"""
    old_mtime = timezone.now().timestamp() - 3 * 24 * 3600
    os.utime(path, (old_mtime, old_mtime))


@pytest.mark.django_db
class TestCleanupOrphanedFiles:
    def test_no_directory(self, service, settings):
        settings.MEDIA_ROOT = "/nonexistent_root"
        result = service.cleanup_orphaned_files()
        assert result["orphaned_files"] == 0
        assert result["message"] == "文档目录不存在"

    def test_no_orphans(self, service, success_doc, tmp_path, settings):
        media = tmp_path / "media"
        court_dir = media / "court_documents"
        court_dir.mkdir(parents=True)
        doc_file = court_dir / "doc3.pdf"
        doc_file.write_bytes(b"test")
        _age_file(doc_file)
        success_doc.local_file_path = "court_documents/doc3.pdf"
        success_doc.save()
        settings.MEDIA_ROOT = str(media)
        result = service.cleanup_orphaned_files(dry_run=False)
        assert result["orphaned_files"] == 0
        assert doc_file.exists()

    def test_with_orphan_file(self, service, tmp_path, settings):
        media = tmp_path / "media"
        court_dir = media / "court_documents"
        court_dir.mkdir(parents=True)
        orphan = court_dir / "orphan.pdf"
        orphan.write_bytes(b"orphan content")
        _age_file(orphan)
        settings.MEDIA_ROOT = str(media)

        # 审计 P05-01：默认 dry_run，只返回清单，不落删除
        dry_result = service.cleanup_orphaned_files()
        assert dry_result["orphaned_files"] == 1
        assert dry_result["deleted_files"] == 0
        assert orphan.exists()

        # 显式 dry_run=False 才真的删
        result = service.cleanup_orphaned_files(dry_run=False)
        assert result["deleted_files"] == 1
        assert not orphan.exists()
