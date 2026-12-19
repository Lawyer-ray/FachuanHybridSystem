"""b-0063-f5 回归：临时文书按上传人归属隔离（`views_document_parse.py`）。

上传侧落 ``MEDIA_ROOT/case_documents/temp/<user_pk>/``，解析侧只接受本人目录下的
临时文件。不落库：宿主用桩替代 ``has_change_permission``，解析器用桩替代
``JudgmentPdfExtractor``，MEDIA_ROOT 用 ``tmp_path``。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from apps.cases.admin.mixins.views_document_parse import CaseAdminDocumentParseMixin

OWNER_PK = 4242
OTHER_PK = 5151


class _Host(CaseAdminDocumentParseMixin):
    """只放行模型级权限的宿主，不涉及行级案件 ACL。"""

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return True


class _FakeExtractor:
    calls: list[str] = []

    def extract(self, file_path: str) -> Any:
        type(self).calls.append(file_path)
        return SimpleNamespace(number="SYNTH-2026-001", document_name="文书", content="正文")


def _staff_user(user_pk: int) -> Any:
    return SimpleNamespace(pk=user_pk, id=user_pk, is_authenticated=True, is_staff=True)


def _write_temp_pdf(media_root: Path, owner_pk: int) -> str:
    (media_root / "case_documents/temp" / str(owner_pk)).mkdir(parents=True, exist_ok=True)
    (media_root / "case_documents/temp" / str(owner_pk) / "judgment.pdf").write_bytes(b"%PDF-1.4 synthetic")
    return f"case_documents/temp/{owner_pk}/judgment.pdf"


def _parse(media_root: Path, temp_file_path: str, user_pk: int) -> Any:
    request = RequestFactory().post(
        "/admin/cases/case/casenumber/9001/parse-document/",
        data=json.dumps({"temp_file_path": temp_file_path}),
        content_type="application/json",
    )
    request.user = _staff_user(user_pk)
    return _Host().parse_document_view(request, casenumber_id=9001)


@pytest.fixture()
def media_root(tmp_path: Path, settings: Any) -> Path:
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def fake_extractor(monkeypatch: pytest.MonkeyPatch) -> type[_FakeExtractor]:
    import apps.documents.services.extractors.judgment_pdf_extractor as extractor_mod

    _FakeExtractor.calls = []
    monkeypatch.setattr(extractor_mod, "JudgmentPdfExtractor", _FakeExtractor)
    return _FakeExtractor


def test_parse_document_view_rejects_other_users_temp_file(
    media_root: Path, fake_extractor: type[_FakeExtractor]
) -> None:
    rel_path = _write_temp_pdf(media_root, OTHER_PK)

    response = _parse(media_root, rel_path, OWNER_PK)

    assert response.status_code == 400
    assert json.loads(response.content)["success"] is False
    assert fake_extractor.calls == []


def test_parse_document_view_accepts_own_temp_file(media_root: Path, fake_extractor: type[_FakeExtractor]) -> None:
    rel_path = _write_temp_pdf(media_root, OWNER_PK)

    response = _parse(media_root, rel_path, OWNER_PK)

    assert response.status_code == 200
    assert json.loads(response.content)["success"] is True
    assert [Path(p).name for p in fake_extractor.calls] == ["judgment.pdf"]


def test_temp_uploads_are_stored_under_owner_dir(media_root: Path) -> None:
    """admin 与 REST 两个上传入口都按上传人分目录。"""
    from apps.cases.api import casenumber_api

    def upload() -> Any:
        return SimpleUploadedFile("judgment.pdf", b"%PDF-1.4 synthetic", content_type="application/pdf")

    admin_request = RequestFactory().post("/admin/cases/case/casenumber/upload-temp/", {"file": upload()})
    admin_request.user = _staff_user(OWNER_PK)
    admin_path = json.loads(_Host().upload_temp_document_view(admin_request).content)["temp_file_path"]

    api_request = SimpleNamespace(FILES={"file": upload()}, user=_staff_user(OWNER_PK), method="POST")
    api_path = asyncio.run(casenumber_api.upload_temp_document(api_request))["temp_file_path"]

    expected_prefix = f"case_documents/temp/{OWNER_PK}/"
    assert admin_path.startswith(expected_prefix)
    assert api_path.startswith(expected_prefix)
    assert (media_root / admin_path).exists() and (media_root / api_path).exists()
