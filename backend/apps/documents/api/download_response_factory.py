"""API endpoints."""

from __future__ import annotations

from django.http import HttpResponse

from apps.core.http.download import apply_private_file_headers
from apps.core.http.download import build_download_response as _core_build_download_response

__all__ = ["build_download_response"]


def build_download_response(*, content: bytes, filename: str, content_type: str) -> HttpResponse:
    """解耦（2026-10-19）：委托 ``core/http/download`` 的统一实现（本函数签名保持不变，调用方零改动）。

    安全审计 140-be-documents-1：documents 模块的 9 处下载端点都走本工厂，返回含当事人
    信息的 DOCX/ZIP，必须下发 ``Cache-Control: private, no-store`` 等私有文件响应头，
    避免被浏览器/企业代理缓存。
    """
    response = _core_build_download_response(content, filename, content_type)
    apply_private_file_headers(response)
    return response
