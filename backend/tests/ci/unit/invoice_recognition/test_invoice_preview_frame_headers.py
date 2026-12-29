"""发票预览的同源 iframe 响应头（D-2）。

admin change_form 用同源 ``<iframe :src="previewUrl">`` 加载
``/api/v1/invoice-recognition/{task_id}/preview``。非 DEBUG 下全局
``X_FRAME_OPTIONS=DENY`` + API CSP ``frame-ancestors 'none'`` 会拦掉它；
预览视图复用 ``build_range_file_response``，安全内联类型（PDF/图片）现在应
下发 ``SAMEORIGIN`` / ``frame-ancestors 'self'``，白名单外（强制附件）保持 DENY。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.test import RequestFactory

from apps.invoice_recognition.api.invoice_recognition_api import preview_invoice


def _target(tmp_path: Path, name: str, content_type: str, *, inline: bool) -> Any:
    stored = tmp_path / name
    stored.write_bytes(b"%PDF-1.4" if name.endswith(".pdf") else b"<html></html>")
    return SimpleNamespace(path=stored, filename=name, content_type=content_type, inline=inline)


def _call_preview(target: Any) -> Any:
    request = RequestFactory().get("/api/v1/invoice-recognition/1/preview")
    request.user = SimpleNamespace(is_authenticated=True)
    with patch(
        "apps.invoice_recognition.api.invoice_recognition_api._get_download_service",
        return_value=SimpleNamespace(build_preview=lambda *a, **k: target),
    ):
        return preview_invoice(request, task_id=1, invoice_id=1)


def test_pdf_preview_allows_same_origin_iframe(tmp_path: Path) -> None:
    response = _call_preview(_target(tmp_path, "doc.pdf", "application/pdf", inline=True))
    assert response.status_code == 200
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response["Content-Security-Policy"]


def test_image_preview_allows_same_origin_iframe(tmp_path: Path) -> None:
    response = _call_preview(_target(tmp_path, "doc.png", "image/png", inline=True))
    assert response.status_code == 200
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response["Content-Security-Policy"]


def test_dangerous_preview_stays_deny_attachment(tmp_path: Path) -> None:
    response = _call_preview(_target(tmp_path, "evil.html", "application/octet-stream", inline=False))
    assert response.status_code == 200
    assert response["Content-Disposition"].startswith("attachment")
    assert response["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
