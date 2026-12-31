"""POST /identity-doc/recognize 上传闸门回归测试（审计 b-0081-f1）：越限上传须在 file.read() 之前被拒。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from apps.core.exceptions import ValidationException

MAX_20MB = 20 * 1024 * 1024
_STUB_RESULT = {"success": False, "doc_type": "auto", "extracted_data": {}, "confidence": 0.0, "raw_text": ""}


def _upload(name: str, content_type: str, size: int) -> SimpleNamespace:
    """validate_upload 只读 name/size；read 用 Mock 记录是否被调用。"""
    return SimpleNamespace(name=name, content_type=content_type, size=size, read=Mock(return_value=b"payload"))


def _authorized_request() -> SimpleNamespace:
    """带 client.view_client 权限的请求用户替身（059-be-client-4：识别入口要求该权限）。"""
    user = SimpleNamespace(
        id=1,
        is_authenticated=True,
        is_admin=False,
        is_superuser=False,
        has_perm=lambda _perm: True,
    )
    return SimpleNamespace(auth=user, user=user)


def _run_view(monkeypatch: pytest.MonkeyPatch, uploaded: SimpleNamespace) -> None:
    """调用 @rate_limit_from_settings 包装前的视图体，OCR 服务替身返回固定失败结果。"""
    import apps.client.api.clientidentitydoc_api as api

    stub = SimpleNamespace(safe_extract=lambda *a, **kw: _STUB_RESULT)
    monkeypatch.setattr(api, "_get_identity_extraction_service", lambda: stub)
    view = getattr(api.recognize_identity_doc, "__wrapped__", api.recognize_identity_doc)
    asyncio.run(view(request=_authorized_request(), file=uploaded, doc_type="auto", model=None))


@pytest.mark.parametrize(
    ("name", "content_type", "size", "code"),
    [("big.png", "image/png", MAX_20MB + 1, "FILE_TOO_LARGE"), ("note.txt", "text/plain", 8, "INVALID_FILE_TYPE")],
)
def test_rejects_upload_before_read(monkeypatch, name, content_type, size, code) -> None:
    uploaded = _upload(name, content_type, size)
    with pytest.raises(ValidationException) as exc_info:
        _run_view(monkeypatch, uploaded)
    assert exc_info.value.code == code
    assert uploaded.read.called is False


def test_accepts_whitelisted_image_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    uploaded = _upload("id_card.jpg", "image/jpeg", 2048)
    _run_view(monkeypatch, uploaded)
    assert uploaded.read.called is True
