"""Doc converter API integration tests."""

from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.doc_converter.models import DocConverterJob, DocConverterJobStatus


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_job(user, **kwargs):
    return DocConverterJob.objects.create(
        status=kwargs.get("status", DocConverterJobStatus.PENDING),
        total_files=kwargs.get("total_files", 1),
        created_by=user,
    )


def _post_save_to_dir(client, job_id, target_dir):
    return client.post(
        f"/api/v1/doc-converter/jobs/{job_id}/save-to-dir",
        data=json.dumps({"target_dir": target_dir}),
        content_type="application/json",
    )


# ===================================================================
# Create conversion job
# ===================================================================


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api._service")
def test_create_conversion_job(mock_service, authenticated_client):
    mock_job = MagicMock()
    mock_job.id = uuid.uuid4()
    mock_job.status = "pending"
    mock_job.total_files = 1
    mock_service.create_job.return_value = mock_job

    f = SimpleUploadedFile("test.doc", b"fake doc content", content_type="application/msword")
    resp = authenticated_client.post(
        "/api/v1/doc-converter/jobs",
        {"files": f},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["job_id"] == str(mock_job.id)
    assert data["status"] == "pending"


# ===================================================================
# Get job progress
# ===================================================================


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api._service")
def test_get_conversion_progress(mock_service, authenticated_client):
    job_id = uuid.uuid4()
    mock_job = MagicMock()
    mock_job.id = job_id
    mock_job.status = "converting"
    mock_job.total_files = 1
    mock_job.converted_files = 0
    mock_job.failed_files = 0
    mock_job.progress = 50
    mock_job.cancel_requested = False
    mock_job.error_message = ""
    mock_job.created_at = "2026-01-01T00:00:00Z"
    mock_job.updated_at = "2026-01-01T00:00:00Z"
    mock_job.started_at = None
    mock_job.finished_at = None
    mock_job.output_zip = ""

    mock_service.get_job_progress.return_value = (mock_job, [])
    mock_service.build_job_payload.return_value = {
        "id": job_id,
        "status": "converting",
        "total_files": 1,
        "converted_files": 0,
        "failed_files": 0,
        "progress": 50,
        "error_message": "",
        "download_url": "",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": None,
    }
    mock_service.build_item_payload.return_value = {}

    resp = authenticated_client.get(f"/api/v1/doc-converter/jobs/{job_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["job"]["status"] == "converting"


# ===================================================================
# Cancel job
# ===================================================================


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api._service")
def test_cancel_conversion_job(mock_service, authenticated_client):
    job_id = uuid.uuid4()
    mock_job = MagicMock()
    mock_job.status = "cancelled"
    mock_service.request_cancel.return_value = mock_job

    resp = authenticated_client.post(f"/api/v1/doc-converter/jobs/{job_id}/cancel")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "cancelled"


# ===================================================================
# Health check
# ===================================================================


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api.find_libreoffice")
def test_health_check(mock_find, authenticated_client):
    mock_find.return_value = "/usr/bin/libreoffice"

    resp = authenticated_client.get("/api/v1/doc-converter/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["libreoffice_available"] is True


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api.find_libreoffice")
def test_health_check_not_available(mock_find, authenticated_client):
    mock_find.return_value = None

    resp = authenticated_client.get("/api/v1/doc-converter/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["libreoffice_available"] is False


# ===================================================================
# Delete job
# ===================================================================


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api._service")
def test_delete_conversion_job(mock_service, authenticated_client):
    job_id = uuid.uuid4()

    resp = authenticated_client.delete(f"/api/v1/doc-converter/jobs/{job_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "deleted"

    # 属主校验不在 API 层，而是随 user 入参下传到 DocConverterService.delete_job
    # （内部 get_job(user=...) 按 created_by 过滤，越权按不存在处理）。断言调用与
    # user 入参，否则删掉 `user=` 后本用例依旧全绿（原 mock_service.get_job
    # .return_value 在 delete 路径上无调用点，是死设置）。
    mock_service.delete_job.assert_called_once()
    passed = mock_service.delete_job.call_args.kwargs
    assert passed["job_id"] == job_id
    assert "user" in passed, "delete 端点必须把当前登录用户下传，否则属主校验静默失效"
    owner = passed["user"]
    assert owner is not None and owner.is_authenticated
    assert owner.pk == int(authenticated_client.session["_auth_user_id"])


# ===================================================================
# Save to directory
# ===================================================================


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api._service")
def test_save_to_directory(mock_service, authenticated_client):
    job_id = uuid.uuid4()
    mock_service.save_job_to_directory.return_value = {
        "saved_files": ["file1.docx"],
        "total_saved": 1,
        "target_dir": "/tmp/output",
    }

    resp = authenticated_client.post(
        f"/api/v1/doc-converter/jobs/{job_id}/save-to-dir",
        data=json.dumps({"target_dir": "/tmp/output"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_saved"] == 1


@pytest.mark.django_db
@patch("apps.doc_converter.api.doc_converter_api._service")
def test_save_to_directory_checks_job_ownership_with_request_user(mock_service, lawyer):
    """属主闸门（安全审计 B-10）回归保护：端点必须把会话用户交给 get_job。"""
    job_id = uuid.uuid4()
    mock_service.save_job_to_directory.return_value = {"saved_files": [], "total_saved": 1, "target_dir": "/tmp/out"}
    client = Client()
    client.force_login(lawyer)

    resp = _post_save_to_dir(client, job_id, "/tmp/out")

    assert resp.status_code == 200
    mock_service.get_job.assert_called_once_with(job_id, user=lawyer)
    mock_service.save_job_to_directory.assert_called_once_with(job_id=job_id, target_dir="/tmp/out")


@pytest.mark.django_db
def test_save_to_directory_denies_other_users_job(lawyer, law_firm):
    """非属主保存他人任务：真实 service 按不存在处理（404），不落盘。"""
    from apps.organization.models import Lawyer

    owner = Lawyer.objects.create_user(username="doc-converter-owner", password="testpass123", law_firm=law_firm)
    job = _make_job(owner, status=DocConverterJobStatus.COMPLETED)
    client = Client()
    client.force_login(lawyer)

    resp = _post_save_to_dir(client, job.id, "/tmp/out")

    assert resp.status_code == 404
    assert resp.json()["code"] == "DOC_CONVERTER_JOB_NOT_FOUND"


@pytest.mark.django_db
def test_save_to_directory_rejects_unsafe_target_dir(authenticated_client, lawyer, settings, tmp_path):
    """target_dir 校验（安全审计 B-09）：穿越路径与非白名单目录均被拒，此前零覆盖。"""
    settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
    job = _make_job(lawyer, status=DocConverterJobStatus.COMPLETED)

    traversal = _post_save_to_dir(authenticated_client, job.id, "../escape")
    outside = _post_save_to_dir(authenticated_client, job.id, str(tmp_path / "other"))

    assert traversal.status_code == 400
    assert ".." in traversal.json()["errors"]["target_dir"]
    assert outside.status_code == 400
    assert outside.json()["message"] == "目标目录越界"
