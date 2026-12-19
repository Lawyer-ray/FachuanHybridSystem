"""/contract-review/upload 体积上限回归：超 20MB 的 docx 必须在落盘前被拒。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.contract_review.models.review_task import ReviewTask

pytestmark = pytest.mark.django_db
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@pytest.fixture
def api_client(db: Any) -> Client:
    from ninja_jwt.tokens import RefreshToken

    from apps.testing.factories import LawyerFactory

    user = LawyerFactory(username="upload_size_tester")
    c = Client()
    c.defaults["HTTP_AUTHORIZATION"] = f"Bearer {RefreshToken.for_user(user).access_token}"
    return c


def test_upload_rejects_file_larger_than_limit(api_client: Client, monkeypatch: Any) -> None:
    from apps.contract_review.services.review import review_service

    # 替身存储：只记录落盘调用，避免修复前真把大文件写进 MEDIA_ROOT
    saved: list[str] = []
    storage = SimpleNamespace(save=lambda rel, _f: saved.append(rel) or rel)
    monkeypatch.setattr(review_service, "default_storage", storage)
    big = SimpleUploadedFile("big.docx", b"0" * (MAX_UPLOAD_BYTES + 1))
    before = ReviewTask.objects.count()

    r = api_client.post("/api/v1/contract-review/upload", {"file": big})

    assert r.status_code == 400
    body = r.json()
    assert body["code"] == "FILE_TOO_LARGE" and "文件过大" in body["message"]
    # 超限文件必须在落盘前拦下，也不能建任务
    assert saved == []
    assert ReviewTask.objects.count() == before
