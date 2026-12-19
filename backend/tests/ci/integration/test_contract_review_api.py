"""Contract review API integration tests."""

from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.contract_review.models.review_task import ReviewTask

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_review_task(user, **kwargs):
    return ReviewTask.objects.create(
        user=user,
        original_file=kwargs.get("original_file", "/tmp/test.docx"),
        status=kwargs.get("status", ReviewTask._meta.get_field("status").default),
        contract_title=kwargs.get("contract_title", "测试合同"),
        party_a=kwargs.get("party_a", "甲方公司"),
        party_b=kwargs.get("party_b", "乙方公司"),
    )


def _mock_review_task(task_id, user_id, **attrs):
    """service 层返回的任务替身。user_id 必填：缺省时 200 只能靠 is_superuser 短路。"""
    return MagicMock(
        id=task_id, user_id=user_id, error_message=None, output_file="",
        status=attrs.get("status", "uploaded"), current_step=attrs.get("current_step", ""),
    )


def _jwt_client(user):
    """非超管用户客户端：走真实归属判定，不踩 is_superuser 短路。"""
    from django.test import Client
    from ninja_jwt.tokens import RefreshToken

    return Client(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")


_CONFIRM_BODY = json.dumps({"represented_party": "party_a"})


# ===================================================================
# Upload
# ===================================================================


@pytest.mark.django_db
@patch("apps.contract_review.api.review_api._get_review_service")
def test_upload_contract(mock_build, authenticated_client):
    mock_task = MagicMock()
    mock_task.id = uuid.uuid4()
    mock_task.status = "uploaded"
    mock_task.contract_title = "测试合同"
    mock_task.party_a = "甲方"
    mock_task.party_b = "乙方"
    mock_task.party_c = ""
    mock_task.party_d = ""

    mock_svc = MagicMock()
    mock_svc.upload_contract.return_value = mock_task
    mock_build.return_value = mock_svc

    f = SimpleUploadedFile(
        "contract.docx",
        b"fake docx content",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    resp = authenticated_client.post(
        "/api/v1/contract-review/upload",
        {"file": f, "model_name": ""},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_id"] == str(mock_task.id)
    assert data["status"] == "uploaded"


# ===================================================================
# Confirm party
# ===================================================================


@pytest.mark.django_db
@patch("apps.contract_review.api.review_api._get_review_service")
def test_confirm_party(mock_build, authenticated_client):
    from apps.organization.models import Lawyer

    user = Lawyer.objects.get(username="testuser")
    task = _make_review_task(user)

    mock_task = MagicMock()
    mock_task.id = task.id
    mock_task.user_id = user.id
    mock_task.status = "confirmed"
    mock_task.current_step = "contract_review"
    mock_task.error_message = None
    mock_task.output_filename = None

    mock_svc = MagicMock()
    mock_svc.get_task_status.return_value = mock_task
    mock_svc.confirm_party.return_value = mock_task
    mock_build.return_value = mock_svc

    resp = authenticated_client.post(
        f"/api/v1/contract-review/{task.id}/confirm-party",
        data=json.dumps(
            {
                "represented_party": "party_a",
                "reviewer_name": "法穿SI",
                "selected_steps": ["contract_review"],
                "party_a": "甲方修正",
                "party_b": "",
                "party_c": "",
                "party_d": "",
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "confirmed"


# ===================================================================
# Task status
# ===================================================================


@pytest.mark.django_db
@patch("apps.contract_review.api.review_api._get_review_service")
def test_get_task_status(mock_build, authenticated_client):
    from apps.organization.models import Lawyer

    user = Lawyer.objects.get(username="testuser")
    task = _make_review_task(user)

    mock_task = MagicMock()
    mock_task.id = task.id
    mock_task.user_id = user.id
    mock_task.status = "uploaded"
    mock_task.current_step = ""
    mock_task.error_message = None
    mock_task.output_file = ""

    mock_svc = MagicMock()
    mock_svc.get_task_status.return_value = mock_task
    mock_build.return_value = mock_svc

    resp = authenticated_client.get(f"/api/v1/contract-review/{task.id}/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_id"] == str(task.id)


@pytest.mark.django_db
@patch("apps.contract_review.api.review_api._get_review_service")
def test_confirm_party_allowed_for_non_superuser_owner(mock_build, lawyer):
    """非超管属主的 200 必须出自归属判定：mock 任务不设 user_id 时这里 403（原用例 200 靠超管短路）。"""
    assert lawyer.is_superuser is False
    task = _make_review_task(lawyer)
    mock_task = _mock_review_task(task.id, lawyer.id, status="confirmed", current_step="contract_review")
    mock_build.return_value = MagicMock(
        get_task_status=MagicMock(return_value=mock_task), confirm_party=MagicMock(return_value=mock_task)
    )
    url = f"/api/v1/contract-review/{task.id}/confirm-party"
    resp = _jwt_client(lawyer).post(url, data=_CONFIRM_BODY, content_type="application/json")
    assert resp.status_code == 200
    assert resp.json()["status"] == "confirmed"


@pytest.mark.django_db
@pytest.mark.parametrize(("method", "suffix", "body"), [("post", "confirm-party", _CONFIRM_BODY), ("get", "status", None)])
@patch("apps.contract_review.api.review_api._get_review_service")
def test_other_lawyer_access_denied(mock_build, method, suffix, body, lawyer):
    """别人的任务必须 403：不落写操作、不泄露任务字段（删掉 _check_task_access 调用即变红）。"""
    from apps.testing.factories import LawyerFactory
    task = _make_review_task(lawyer)
    mock_task = _mock_review_task(task.id, lawyer.id, status="completed", current_step="reviewing")
    mock_build.return_value = MagicMock(get_task_status=MagicMock(return_value=mock_task))
    extra = {"data": body, "content_type": "application/json"} if body else {}
    resp = getattr(_jwt_client(LawyerFactory()), method)(f"/api/v1/contract-review/{task.id}/{suffix}", **extra)
    assert resp.status_code == 403
    assert mock_task.status not in resp.content.decode("utf-8", "ignore")
    mock_build.return_value.confirm_party.assert_not_called()


# ===================================================================
# Models list
# ===================================================================


@pytest.mark.django_db
@patch("apps.contract_review.api.review_api._get_model_list_service")
def test_get_models(mock_build, authenticated_client):
    mock_result = MagicMock()
    mock_result.models = [{"id": "qwen3:0.6b", "name": "Qwen3"}]
    mock_result.is_fallback = False
    mock_result.error_message = None
    mock_svc = MagicMock()
    mock_svc.get_result.return_value = mock_result
    mock_build.return_value = mock_svc

    resp = authenticated_client.get("/api/v1/contract-review/models")
    assert resp.status_code == 200
    data = resp.json()
    assert "models" in data


# ===================================================================
# Format normalize
# ===================================================================


@pytest.mark.django_db
def test_normalize_format_task_not_found(authenticated_client):
    fake_id = uuid.uuid4()
    resp = authenticated_client.post(
        "/api/v1/contract-review/format/normalize",
        data=json.dumps({"task_id": str(fake_id)}),
        content_type="application/json",
    )
    # 任务不存在走全局异常 404（与同文件 download 端点语义对齐）
    assert resp.status_code == 404
    data = resp.json()
    assert "不存在" in data["message"]


@pytest.mark.django_db
def test_download_normalized_not_found(authenticated_client):
    fake_id = uuid.uuid4()
    resp = authenticated_client.get(f"/api/v1/contract-review/format/{fake_id}/download-normalized")
    assert resp.status_code == 404
    assert "不存在" in resp.json()["message"]
